"""
Feature-flag / kill-switch resolver (Phase 2, Workstream 2G).

ONE evaluation function, `is_enabled(key, tenant=None, user=None)`, enforced SERVER-SIDE at
the existing chokepoints (consent gates, dial dispatch, function-token gate, scheduler jobs,
recording ingest/download, sample TwiML, KB ingestion). The frontend can never bypass a flag
— it only ever sees the effect.

Resolution precedence (per the Phase 2 spec):

    platform emergency stop  ("emergency_stop" global row, enabled=True → everything OFF)
    → environment            (rows whose environment matches settings.ENVIRONMENT beat "" rows)
    → provider               (a "provider:<name>" key is just a global-scope key)
    → tenant                 (tenant-scoped row beats global)
    → user                   (user-scoped row beats tenant — rare)
    → rollout                (enabled row with rollout_percent gates by stable hash bucket)
    → normal business rules  (no row → default True; compliance gates still apply after)

Flags are DEFAULT-ON with no rows — the system behaves exactly as before until an operator
flips something. A flags-table outage fails to the default (logged): a monitoring DB blip must
not kill calling; the compliance gates (consent/DNC/quota) remain the always-on inner layer.

Propagation: rows are read through a short in-process TTL cache (FLAG_CACHE_SECONDS) so a flip
reaches every process within seconds, without a per-request query storm.

Known keys (Phase 2 initial set): outbound_calls, inbound_calls, messaging, calendar_writes,
recording_ingestion, recording_downloads, kb_ingestion, provider:twilio, provider:telnyx,
provider:retell (legacy), sample_twiml, function_endpoints, auto_retries, auto_reminders,
scheduler_fallback, emergency_stop.
"""
import hashlib
import logging
import time

from django.conf import settings

logger = logging.getLogger(__name__)

EMERGENCY_STOP = "emergency_stop"
FLAG_CACHE_SECONDS = 5

_cache: dict[tuple, tuple[float, bool]] = {}


def clear_cache() -> None:
    _cache.clear()


def _bucket(key: str, tenant_id, user_id) -> int:
    raw = f"{key}:{tenant_id or 0}:{user_id or 0}".encode()
    return int.from_bytes(hashlib.blake2b(raw, digest_size=2).digest(), "big") % 100


def _pick(rows, tenant_id, user_id):
    """Most-specific matching row: user > tenant > global; env-specific beats env-blank."""
    env = getattr(settings, "ENVIRONMENT", "local")
    best, best_rank = None, -1
    for row in rows:
        if row.environment and row.environment != env:
            continue
        if row.user_id and row.user_id != user_id:
            continue
        if row.tenant_id and row.tenant_id != tenant_id:
            continue
        rank = (4 if row.user_id else 2 if row.tenant_id else 0) + (1 if row.environment else 0)
        if rank > best_rank:
            best, best_rank = row, rank
    return best


def is_enabled(key: str, tenant=None, user=None, default: bool = True) -> bool:
    """Resolve `key` for (tenant, user). See module docstring for precedence."""
    tenant_id = getattr(tenant, "id", tenant) if tenant is not None else None
    user_id = getattr(user, "id", user) if user is not None else None
    cache_key = (key, tenant_id, user_id)
    now = time.monotonic()
    hit = _cache.get(cache_key)
    if hit and hit[0] > now:
        return hit[1]

    try:
        from tenants.models import FeatureFlag

        # 1. Platform emergency stop gates EVERY key except itself.
        if key != EMERGENCY_STOP:
            stop_rows = list(FeatureFlag.objects.filter(key=EMERGENCY_STOP, tenant__isnull=True,
                                                        user__isnull=True))
            stop = _pick(stop_rows, None, None)
            if stop is not None and stop.enabled:
                _cache[cache_key] = (now + FLAG_CACHE_SECONDS, False)
                return False

        rows = list(FeatureFlag.objects.filter(key=key))
        row = _pick(rows, tenant_id, user_id)
        if row is None:
            value = default
        elif not row.enabled:
            value = False
        elif row.rollout_percent is not None:
            value = _bucket(key, tenant_id, user_id) < row.rollout_percent
        else:
            value = True
    except Exception:
        logger.exception("feature flag resolution failed for %s — using default", key)
        value = default

    _cache[cache_key] = (now + FLAG_CACHE_SECONDS, value)
    return value


def set_flag(key: str, enabled: bool, *, tenant=None, user=None, environment: str = "",
             rollout_percent=None, note: str = "", request=None):
    """Audited upsert used by the staff API/admin (Phase 2, 2G). Every flip lands in the
    AuditLog so emergency actions are traceable and recoverable."""
    from tenants import audit
    from tenants.models import FeatureFlag

    row, created = FeatureFlag.objects.update_or_create(
        key=key, tenant=tenant, user=user, environment=environment,
        defaults={"enabled": enabled, "rollout_percent": rollout_percent, "note": note},
    )
    clear_cache()
    audit.log("flag.set", request=request, tenant=tenant,
              target_type="feature_flag", target_id=row.id,
              key=key, enabled=enabled, environment=environment,
              rollout_percent=rollout_percent, created=created, note=note)
    return row
