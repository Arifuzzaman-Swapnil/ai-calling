"""
Four-state dependency probes for the operator health dashboard (Phase 3, P3-04).

Why a new module rather than extending `/api/health/dependencies`: that endpoint's response
shape is a stable probe contract (see its docstring), and — more importantly — the storage
probe here performs a REAL WRITE. Anything could be polling `/dependencies` on a short
interval; it must not start creating objects.

The state model is the point of the task:

  healthy      probe ran and succeeded within budget
  degraded     reachable but impaired (relay answers but its SHA differs; beat heartbeat
               stale but not dead; a connected Google account carries last_error)
  unavailable  probe ran and failed
  unknown      NOT CONFIGURED, or deliberately not probed

`unknown` is the load-bearing one. `_check_redis` in api/views.py returns *healthy* for
*absent* ("not configured (in-memory fallback)"), which is fine for a readiness boolean and
actively misleading on a dashboard. Nothing unprobed may ever render green.

SAFETY: `detail` is ALWAYS an exception class name or a fixed phrase — never `str(exc)`,
never a bucket name, endpoint, hostname or connection string. `api/tests/test_health.py`
asserts this with a secret-leak test.
"""
import logging
import time
from dataclasses import dataclass, field

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

HEALTHY = "healthy"
DEGRADED = "degraded"
UNAVAILABLE = "unavailable"
UNKNOWN = "unknown"

# Why a component is `unknown`, so the UI can say "Not configured" instead of the alarming
# bare word "Unknown".
REASON_NOT_CONFIGURED = "not_configured"
REASON_NOT_IMPLEMENTED = "not_implemented"
REASON_TIMEOUT = "timeout"
REASON_DISABLED = "disabled"


@dataclass
class ProbeResult:
    component: str
    state: str = UNKNOWN
    detail: str = ""
    latency_ms: int | None = None
    checked_at: str = ""
    meta: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "component": self.component,
            "state": self.state,
            "detail": self.detail,
            "latency_ms": self.latency_ms,
            "checked_at": self.checked_at or timezone.now().isoformat(),
            "meta": self.meta,
        }


def _safe_detail(exc: BaseException) -> str:
    """The ONE funnel every probe uses for failure text. Class name only — matches the
    existing convention at api/views.py:145,160,204 and cannot leak a secret."""
    return type(exc).__name__


def _timed(fn):
    """Run fn(), returning (value, exc, latency_ms). Never raises."""
    started = time.monotonic()
    try:
        return fn(), None, int((time.monotonic() - started) * 1000)
    except Exception as exc:  # noqa: BLE001 — every probe failure is a state, not a crash
        return None, exc, int((time.monotonic() - started) * 1000)


# ───────────────────────── individual probes ─────────────────────────

def probe_django_api() -> ProbeResult:
    """Always healthy — if this code is running, the API answers. Carries release identity."""
    return ProbeResult(
        component="django_api", state=HEALTHY, detail="ok",
        meta={
            "service": getattr(settings, "SERVICE_NAME", "django"),
            "environment": getattr(settings, "ENVIRONMENT", ""),
            "git_sha": getattr(settings, "RELEASE", ""),
            "build_time": getattr(settings, "BUILD_TIME", ""),
            # Distinct from git_sha and build_time (S11) — P3-04 asks for four separate
            # facts, and three of them used to be the same string.
            "release_version": getattr(settings, "RELEASE_VERSION", ""),
            "started_at": getattr(settings, "STARTED_AT", ""),
        },
    )


def probe_postgres() -> ProbeResult:
    from api.views import _check_db

    (result, exc, ms) = _timed(_check_db)
    if exc is not None:
        return ProbeResult("postgres", UNAVAILABLE, _safe_detail(exc), ms)
    ok, detail = result
    return ProbeResult("postgres", HEALTHY if ok else UNAVAILABLE, detail, ms)


def probe_redis() -> ProbeResult:
    if not getattr(settings, "REDIS_URL", ""):
        # NOT healthy — not configured. This is exactly the case /health/ready reports as
        # healthy, and the distinction is why the four-state model exists.
        return ProbeResult("redis", UNKNOWN, "not configured",
                           meta={"reason": REASON_NOT_CONFIGURED})
    from api.views import _check_redis

    (result, exc, ms) = _timed(_check_redis)
    if exc is not None:
        return ProbeResult("redis", UNAVAILABLE, _safe_detail(exc), ms)
    ok, detail = result
    return ProbeResult("redis", HEALTHY if ok else UNAVAILABLE, detail, ms)


def probe_celery_worker() -> ProbeResult:
    if not getattr(settings, "CELERY_ENABLED", False):
        return ProbeResult("celery_worker", UNKNOWN, "eager mode",
                           meta={"reason": REASON_DISABLED})

    def _ping():
        from config.celery import app as celery_app

        return celery_app.control.inspect(timeout=2.0).ping() or {}

    (pong, exc, ms) = _timed(_ping)
    if exc is not None:
        return ProbeResult("celery_worker", UNAVAILABLE, _safe_detail(exc), ms)
    count = len(pong or {})
    # Worker HOSTNAMES are operational intel (Phase 2, 2K) — count only, never names.
    return ProbeResult(
        "celery_worker", HEALTHY if count else UNAVAILABLE,
        "ok" if count else "no workers responding", ms, meta={"worker_count": count},
    )


BEAT_HEARTBEAT_KEY = "health:beat_heartbeat"
BEAT_FRESH_SECONDS = 180
BEAT_STALE_SECONDS = 600


def probe_celery_beat() -> ProbeResult:
    """Beat has no `inspect().ping()` equivalent — the worker inspect API reports workers,
    not the scheduler. The only honest proof Beat is alive is a periodic task that actually
    fired, so `crm.tasks.beat_heartbeat_task` stamps the shared cache every 60s."""
    if not getattr(settings, "CELERY_ENABLED", False):
        return ProbeResult("celery_beat", UNKNOWN, "eager mode",
                           meta={"reason": REASON_DISABLED})
    try:
        from django.core.cache import caches
        from django.utils.dateparse import parse_datetime

        raw = caches["shared"].get(BEAT_HEARTBEAT_KEY)
    except Exception as exc:
        return ProbeResult("celery_beat", UNKNOWN, _safe_detail(exc),
                           meta={"reason": REASON_NOT_CONFIGURED})

    if not raw:
        return ProbeResult("celery_beat", UNKNOWN, "no heartbeat seen yet",
                           meta={"reason": REASON_NOT_CONFIGURED})
    stamped = parse_datetime(raw) if isinstance(raw, str) else None
    if stamped is None:
        return ProbeResult("celery_beat", UNKNOWN, "unreadable heartbeat",
                           meta={"reason": REASON_NOT_IMPLEMENTED})
    age = int((timezone.now() - stamped).total_seconds())
    if age <= BEAT_FRESH_SECONDS:
        state, detail = HEALTHY, "ok"
    elif age <= BEAT_STALE_SECONDS:
        state, detail = DEGRADED, "heartbeat is stale"
    else:
        state, detail = UNAVAILABLE, "heartbeat has stopped"
    return ProbeResult("celery_beat", state, detail, meta={"age_seconds": age})


def probe_relay() -> ProbeResult:
    """The FastAPI voice relay. A SHA mismatch against our own release is `degraded`, not
    healthy: Django and the relay share the TwiML/tool contract, so a version skew is a real
    (and famously confusing) production fault. The deploy smoke asserts the same equality."""
    base = (getattr(settings, "VOICE", {}) or {}).get("PUBLIC_BASE", "") or ""
    if not base:
        return ProbeResult("relay", UNKNOWN, "not configured",
                           meta={"reason": REASON_NOT_CONFIGURED})

    def _fetch():
        import requests

        health = requests.get(f"{base.rstrip('/')}/voice/health", timeout=3)
        health.raise_for_status()
        try:
            meta = requests.get(f"{base.rstrip('/')}/voice/meta", timeout=3).json()
        except Exception:
            meta = {}
        return meta

    (meta, exc, ms) = _timed(_fetch)
    if exc is not None:
        return ProbeResult("relay", UNAVAILABLE, _safe_detail(exc), ms)

    relay_sha = (meta or {}).get("git_sha", "")
    ours = getattr(settings, "RELEASE", "")
    info = {"relay_git_sha": relay_sha, "api_git_sha": ours}
    if relay_sha and ours and relay_sha != ours:
        return ProbeResult("relay", DEGRADED, "version skew", ms, meta=info)
    return ProbeResult("relay", HEALTHY, "ok", ms, meta=info)


def probe_object_storage() -> ProbeResult:
    """Round-trips a tiny object: save → read back → byte-compare → delete.

    The delete runs in a `finally` so a failed comparison still cleans up; an orphaned probe
    object would otherwise accumulate one per poll forever.
    """
    from django.core.files.base import ContentFile
    from django.core.files.storage import default_storage

    bucket = getattr(settings, "RECORDINGS_S3_BUCKET", "")
    meta = {
        "backend": "s3" if bucket else "filesystem",
        # The bucket NAME is operational context an operator needs (staging vs production is
        # the difference between a drill and deleting real recordings). It is not a secret;
        # the credentials are, and those never appear here.
        "bucket": bucket or "",
        "retention_days": getattr(settings, "RECORDING_RETENTION_DAYS", None),
        "signed_urls": bool(getattr(settings, "RECORDINGS_S3_SIGNED_URLS", False)),
    }
    name = None
    started = time.monotonic()
    try:
        payload = b"healthcheck"
        name = default_storage.save("healthcheck/probe.txt", ContentFile(payload))
        with default_storage.open(name, "rb") as fh:
            got = fh.read()
        ms = int((time.monotonic() - started) * 1000)
        if got != payload:
            return ProbeResult("object_storage", UNAVAILABLE, "read-back mismatch", ms, meta=meta)
        return ProbeResult("object_storage", HEALTHY, "ok", ms, meta=meta)
    except Exception as exc:
        ms = int((time.monotonic() - started) * 1000)
        return ProbeResult("object_storage", UNAVAILABLE, _safe_detail(exc), ms, meta=meta)
    finally:
        if name:
            try:
                default_storage.delete(name)
            except Exception:
                logger.warning("health: could not delete storage probe object")


# Providers that are configured PER TENANT. Retell is platform-level only (settings.RETELL),
# so it has no per-tenant count and correctly reports none.
_PER_TENANT_PROVIDERS = ("twilio", "telnyx")


def _tenant_provider_counts(provider: str) -> dict:
    """How many tenants have this provider configured. Counts only — never credentials.

    Phase 3 remediation S10. This used to run `.filter(twilio_configured=True)`, but that
    name is a @property, not a field: every call raised FieldError straight into a bare
    `except`, so `meta.tenants_configured` silently never appeared on any telephony row —
    and an always-absent count is indistinguishable from a count of zero.

    Evaluated in PYTHON rather than rewritten as a SQL predicate over the underlying
    columns, because those columns are `EncryptedTextField`. Fernet ciphertext is
    non-deterministic, so `.exclude(twilio_account_sid="")` compares against a freshly
    encrypted empty string and cannot match — a WHERE clause over encrypted credentials is
    not merely awkward here, it is incorrect. The cost is loading TenantConfig rows, which
    is bounded by tenant count and sits behind the 15-second health cache.
    """
    if provider not in _PER_TENANT_PROVIDERS:
        return {}
    try:
        from tenants.models import TenantConfig

        attr = f"{provider}_configured"
        n = sum(1 for cfg in TenantConfig.objects.all().iterator()
                if getattr(cfg, attr, False))
        return {"tenants_configured": n}
    except Exception:
        # Decryption can fail wholesale on a misconfigured key. Report no count rather than
        # taking the whole health page down over a drill-down detail.
        logger.exception("health: tenant provider count failed for %s", provider)
        return {}


def probe_telephony(provider: str) -> ProbeResult:
    """Platform-level configuration presence, with per-tenant counts in `meta`.

    Deliberately NOT a per-tenant health matrix: carrier credentials are per tenant here, but
    an incident dashboard answers "is the platform broken", and a 40-row tenant matrix buries
    that. The counts give support the drill-down signal without the noise.
    """
    component = f"telephony_{provider}"
    conf = getattr(settings, provider.upper(), {}) or {}
    platform_configured = any(bool(v) for v in conf.values()) if isinstance(conf, dict) else bool(conf)
    counts = _tenant_provider_counts(provider)
    tenants = counts.get("tenants_configured", 0)

    if not platform_configured and not tenants:
        return ProbeResult(component, UNKNOWN, "not configured",
                           meta={"reason": REASON_NOT_CONFIGURED, **counts})
    return ProbeResult(component, HEALTHY, "configured", meta=counts)


def probe_openai() -> ProbeResult:
    key = ""
    try:
        from tenants.models import PlatformSetting

        key = PlatformSetting.load().openai_api_key or ""
    except Exception:
        key = ""
    key = key or (getattr(settings, "VOICE", {}) or {}).get("OPENAI_API_KEY", "") or ""
    if not key:
        return ProbeResult("openai", UNKNOWN, "no API key configured",
                           meta={"reason": REASON_NOT_CONFIGURED})
    if not getattr(settings, "HEALTH_LIVE_PROBES", False):
        return ProbeResult("openai", HEALTHY, "configured (not live-probed)",
                           meta={"live_probe": False})

    def _models():
        import requests

        r = requests.get("https://api.openai.com/v1/models",
                         headers={"Authorization": f"Bearer {key}"}, timeout=5)
        r.raise_for_status()
        return True

    (_, exc, ms) = _timed(_models)
    if exc is not None:
        return ProbeResult("openai", UNAVAILABLE, _safe_detail(exc), ms, meta={"live_probe": True})
    return ProbeResult("openai", HEALTHY, "ok", ms, meta={"live_probe": True})


def probe_google_calendar() -> ProbeResult:
    """DB-only: how many tenants have connected an account, and are any erroring. No API
    call — a per-tenant OAuth refresh on every dashboard poll would be abusive."""
    try:
        from crm.models import GoogleAccount

        total = GoogleAccount.objects.count()
        erroring = GoogleAccount.objects.exclude(last_error="").count() \
            if _has_field(GoogleAccount, "last_error") else 0
    except Exception as exc:
        return ProbeResult("google_calendar", UNKNOWN, _safe_detail(exc),
                           meta={"reason": REASON_NOT_IMPLEMENTED})

    if not total:
        return ProbeResult("google_calendar", UNKNOWN, "no connected accounts",
                           meta={"reason": REASON_NOT_CONFIGURED, "connected": 0})
    meta = {"connected": total, "erroring": erroring}
    if erroring:
        return ProbeResult("google_calendar", DEGRADED,
                           "some accounts report an error", meta=meta)
    return ProbeResult("google_calendar", HEALTHY, "ok", meta=meta)


def _has_field(model, name: str) -> bool:
    return any(f.name == name for f in model._meta.get_fields())


# ───────────────────────── assembly ─────────────────────────

# Components whose absence/failure means the PLATFORM is impaired. Optional components that
# are merely unconfigured (no Google account, no OpenAI key) must not drag the rollup down.
def _required_components() -> set[str]:
    required = {"postgres", "object_storage"}
    if getattr(settings, "REDIS_URL", ""):
        required.add("redis")
    if getattr(settings, "CELERY_ENABLED", False):
        required.update({"celery_worker", "celery_beat"})
    return required


def run_all() -> list[ProbeResult]:
    """Every probe, each independently guarded — one exploding probe must not blank the page.

    Each entry is (component, callable). Phase 3 remediation S10: a crashing probe used to be
    reported under the literal component name "unknown_probe", which the dashboard does not
    have a row for — so the component silently DISAPPEARED from the page instead of showing
    as unavailable, and because the rollup only inspects named required components, the
    overall verdict could still read Healthy. Naming the component up front means a probe
    that explodes lands in its own row, which is the whole point of a four-state model.
    """
    probes = [
        ("django_api", probe_django_api),
        ("postgres", probe_postgres),
        ("redis", probe_redis),
        ("celery_worker", probe_celery_worker),
        ("celery_beat", probe_celery_beat),
        ("relay", probe_relay),
        ("object_storage", probe_object_storage),
        ("telephony_twilio", lambda: probe_telephony("twilio")),
        ("telephony_telnyx", lambda: probe_telephony("telnyx")),
        ("telephony_retell", lambda: probe_telephony("retell")),
        ("openai", probe_openai),
        ("google_calendar", probe_google_calendar),
    ]
    out = []
    for component, p in probes:
        try:
            out.append(p())
        except Exception as exc:  # noqa: BLE001
            logger.exception("health probe crashed: %s", component)
            out.append(ProbeResult(component, UNAVAILABLE, _safe_detail(exc)))
    return out


def rollup(results: list[ProbeResult]) -> str:
    required = _required_components()
    states = {r.component: r.state for r in results}
    if any(states.get(c) == UNAVAILABLE for c in required):
        return UNAVAILABLE
    if any(r.state == DEGRADED for r in results):
        return DEGRADED
    if any(states.get(c) == UNKNOWN for c in required):
        return DEGRADED
    return HEALTHY
