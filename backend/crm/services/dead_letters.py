"""
Dead-letter replay / discard / review (Phase 3, P3-05).

Extracted from `manage.py replay_dead_letters` so the management command and the REST API
share ONE implementation — which also means the CLI finally writes audit rows. Before this,
`crm/admin.py` described replay as "authorized, logged" while no audit write existed
anywhere in the codebase.

## The replay idempotency guarantee

Replay claims the row with a CONDITIONAL UPDATE *before* dispatching:

    DeadLetter.objects.filter(pk=..., status=PENDING).update(status=REPLAYED, ...)

Exactly one caller can win that transition, so a double-clicked button — or two operators
acting at once — dispatches the task exactly once. A read-then-write would not do this.

Deliberately NOT on the IdempotencyRecord ledger: the conditional UPDATE is a strictly
stronger guard — one atomic row transition, with no lease that can expire and let a second
caller re-enter. The ledger exists to give operations that lack such a transition one; this
one already has it.
"""
import importlib
import logging
from dataclasses import dataclass

from django.db.models import F
from django.utils import timezone

logger = logging.getLogger(__name__)

# A bulk request larger than this is almost certainly a mistake, and the typed confirmation
# stops being meaningful when the operator cannot see what they are acting on.
MAX_BULK = 200


@dataclass
class Outcome:
    dead_letter_id: int
    ok: bool
    action: str                # replay | discard | review
    detail: str = ""           # SAFE: a fixed phrase, never exception text
    task_id: str = ""
    status: str = ""

    def as_dict(self) -> dict:
        return {
            "dead_letter_id": self.dead_letter_id, "ok": self.ok, "action": self.action,
            "detail": self.detail, "task_id": self.task_id, "status": self.status,
        }


def resolve_task(task_name: str):
    """Look up a Celery task by name, importing its defining module if the registry has not
    been populated yet. Lifted verbatim from the management command."""
    from config.celery import app as celery_app

    task = celery_app.tasks.get(task_name)
    if task is None and "." in task_name:
        try:
            importlib.import_module(task_name.rsplit(".", 1)[0])
        except ImportError:
            pass
        task = celery_app.tasks.get(task_name)
    return task


def _audit(action: str, dl, *, request=None, actor=None, source="api", **extra):
    from tenants import audit

    audit.log(
        f"deadletter.{action}", request=request, actor=actor, tenant=dl.tenant,
        target_type="dead_letter", target_id=dl.id,
        task_name=dl.task_name, correlation_id=dl.correlation_id,
        error_code=dl.error_code, source=source, **extra,
    )


def replay(dead_letter, *, request=None, actor=None, source="api") -> Outcome:
    """Re-dispatch a dead-lettered task. At most one caller wins the claim."""
    from crm.models import DeadLetter

    dl = dead_letter
    if dl.status == DeadLetter.Status.DISCARDED:
        return Outcome(dl.id, False, "replay", "already discarded", status=dl.status)

    # Emergency stop must not be defeated by a replay: replaying a queued call or SMS while
    # the platform is stopped is exactly the traffic the stop exists to prevent.
    from tenants import flags

    if flags.is_enabled(flags.EMERGENCY_STOP, default=False):
        return Outcome(dl.id, False, "replay", "emergency stop is engaged", status=dl.status)

    now = timezone.now()
    claimed = DeadLetter.objects.filter(pk=dl.pk, status=DeadLetter.Status.PENDING).update(
        status=DeadLetter.Status.REPLAYED, replayed_at=now, replayed_by=actor,
        replay_count=F("replay_count") + 1,
    )
    if not claimed:
        dl.refresh_from_db()
        return Outcome(dl.id, False, "replay", "not pending", status=dl.status)

    task = resolve_task(dl.task_name)
    if task is None:
        # Nothing was dispatched — put it back so an operator can retry after a deploy.
        DeadLetter.objects.filter(pk=dl.pk).update(
            status=DeadLetter.Status.PENDING, replayed_at=None, replayed_by=None,
            replay_count=F("replay_count") - 1,
        )
        return Outcome(dl.id, False, "replay", "unknown task", status="pending")

    dl.refresh_from_db()
    try:
        # Deterministic task id: broker-level visibility of which replay produced which run,
        # the same trick used elsewhere in the codebase.
        async_result = task.apply_async(
            args=dl.args, kwargs=dl.kwargs,
            task_id=f"dlreplay:{dl.pk}:{dl.replay_count}",
        )
    except Exception:
        logger.exception("dead-letter replay dispatch failed for %s", dl.pk)
        DeadLetter.objects.filter(pk=dl.pk).update(
            status=DeadLetter.Status.PENDING, replayed_at=None, replayed_by=None,
            replay_count=F("replay_count") - 1,
        )
        return Outcome(dl.id, False, "replay", "dispatch failed", status="pending")

    task_id = getattr(async_result, "id", "") or ""
    DeadLetter.objects.filter(pk=dl.pk).update(replay_task_id=task_id)
    _audit("replay", dl, request=request, actor=actor, source=source,
           replay_count=dl.replay_count)
    return Outcome(dl.id, True, "replay", "", task_id=task_id,
                   status=DeadLetter.Status.REPLAYED)


def discard(dead_letter, *, request=None, actor=None, note="", source="api") -> Outcome:
    from crm.models import DeadLetter

    dl = dead_letter
    if dl.status == DeadLetter.Status.DISCARDED:
        return Outcome(dl.id, False, "discard", "already discarded", status=dl.status)

    DeadLetter.objects.filter(pk=dl.pk).update(
        status=DeadLetter.Status.DISCARDED, reviewed_at=timezone.now(),
        reviewed_by=actor, review_note=(note or "")[:300],
    )
    _audit("discard", dl, request=request, actor=actor, source=source, note=note)
    return Outcome(dl.id, True, "discard", status=DeadLetter.Status.DISCARDED)


def review(dead_letter, *, request=None, actor=None, note="", source="api") -> Outcome:
    """Record that a human looked at this and what they concluded — without changing its
    status. The 'triaged but not yet actioned' state operators actually need."""
    from crm.models import DeadLetter

    dl = dead_letter
    DeadLetter.objects.filter(pk=dl.pk).update(
        reviewed_at=timezone.now(), reviewed_by=actor, review_note=(note or "")[:300],
    )
    _audit("review", dl, request=request, actor=actor, source=source, note=note)
    return Outcome(dl.id, True, "review", status=dl.status)


_ACTIONS = {"replay": replay, "discard": discard, "review": review}


def bulk(action: str, dead_letters, *, request=None, actor=None, note="",
         source="api") -> list[Outcome]:
    """Apply an action to many rows, PARTIAL-FAILURE style: one bad row does not roll back
    the rest. The caller reports per-item results — all-or-nothing semantics would mean a
    single unknown task blocks an operator from replaying 40 healthy ones."""
    fn = _ACTIONS.get(action)
    if fn is None:
        raise ValueError(f"unknown action {action!r}")
    out = []
    for dl in dead_letters:
        try:
            out.append(fn(dl, request=request, actor=actor, source=source)
                       if action == "replay"
                       else fn(dl, request=request, actor=actor, note=note, source=source))
        except Exception:
            logger.exception("bulk %s failed for dead letter %s", action, dl.pk)
            out.append(Outcome(dl.pk, False, action, "internal error", status=dl.status))
    return out
