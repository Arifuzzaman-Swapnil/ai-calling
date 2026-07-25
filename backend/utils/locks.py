"""
Distributed locks for overlapping background jobs (Phase 2, Workstream 2C).

Redis-backed when REDIS_URL is configured (SET NX EX with a random owner token; release only
deletes the key if the token still matches, so a crashed holder's lock simply expires at TTL
and a slow holder can never release a successor's lock). Without Redis (local dev, offline CI)
it degrades to a process-local lock registry — correct for the single-process dev topology
where the relay thread is the only scheduler.

Usage:
    with distributed_lock("scheduler:retries", ttl=120) as acquired:
        if not acquired:
            return  # another worker is running this job — skip, don't wait
        ...
"""
import contextlib
import logging
import threading
import uuid

from django.conf import settings

logger = logging.getLogger(__name__)

_local_locks: dict[str, threading.Lock] = {}
_local_registry_lock = threading.Lock()

# Atomic compare-and-delete: release only if we still own the lock.
_RELEASE_LUA = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
"""


def _redis_client():
    url = getattr(settings, "REDIS_URL", "") or ""
    if not url:
        return None
    try:
        import redis

        return redis.Redis.from_url(url, socket_timeout=3, socket_connect_timeout=3)
    except Exception:
        logger.exception("distributed_lock: could not build Redis client — using local lock")
        return None


@contextlib.contextmanager
def distributed_lock(name: str, ttl: int = 120):
    """Yield True if this process now holds `name`, False if another holder has it.

    Non-blocking by design: overlapping scheduler ticks should SKIP, not queue up. TTL is the
    crash-expiry bound — pick it above the job's worst-case runtime so a live holder is never
    expired mid-run, and low enough that a crashed holder doesn't freeze the job for long.
    """
    key = f"lock:{name}"
    client = _redis_client()

    if client is None:
        # Process-local fallback (dev/CI without Redis).
        with _local_registry_lock:
            lock = _local_locks.setdefault(key, threading.Lock())
        acquired = lock.acquire(blocking=False)
        try:
            yield acquired
        finally:
            if acquired:
                lock.release()
        return

    token = uuid.uuid4().hex
    acquired = False
    try:
        acquired = bool(client.set(key, token, nx=True, ex=ttl))
    except Exception:
        # Redis down: fail OPEN for these maintenance jobs — each job is idempotent (window
        # dedup / claims / existence guards), and skipping every sweep during a Redis outage
        # would silently stop retries and reminders entirely.
        logger.exception("distributed_lock: Redis unavailable for %s — proceeding unlocked", name)
        acquired = True
        client = None
    try:
        yield acquired
    finally:
        if acquired and client is not None:
            try:
                client.eval(_RELEASE_LUA, 1, key, token)
            except Exception:
                logger.warning("distributed_lock: release failed for %s (expires via TTL)", name)
