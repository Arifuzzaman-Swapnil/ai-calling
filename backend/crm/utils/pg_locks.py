"""
PostgreSQL transaction-scoped advisory locks (Phase 2, Workstream 2B).

A `pg_advisory_xact_lock` is held for the duration of the current transaction and released
automatically at COMMIT/ROLLBACK. We use it to serialize operations whose correctness a plain
`select_for_update` can't guarantee — namely inserts guarded by a "does a conflicting row
exist?" re-check, where the answer is "no rows yet", so there is nothing for select_for_update
to lock and two concurrent connections both pass the check and both insert.

No-op on SQLite (dev/tests run sequentially on one connection, so the race doesn't arise).
Every caller MUST be inside `transaction.atomic()`.
"""
import hashlib

from django.db import connection


def _key(*parts) -> int:
    """Derive a stable signed 64-bit lock key from arbitrary parts."""
    raw = ":".join(str(p) for p in parts).encode()
    return int.from_bytes(hashlib.blake2b(raw, digest_size=8).digest(), "big", signed=True)


def advisory_xact_lock(*parts) -> None:
    """Acquire a transaction advisory lock keyed on `parts`. Postgres only; no-op elsewhere."""
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", [_key(*parts)])
