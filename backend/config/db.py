"""
PostgreSQL connection hardening (Phase 2, Workstream 2B).

Kept out of config/settings.py as a small, unit-testable helper. Applied at the settings tail
and only in staging/production (DEBUG=False) against a PostgreSQL engine — local SQLite dev and
the offline CI suite (DJANGO_DEBUG=True) are untouched, so no SSL is required against the CI DB.

Statement/lock timeouts are deliberately OPT-IN (default unset). A blanket statement_timeout
would abort legitimate long operations (RAG ingest, Google Sheet sync, schema migrations), so
operators enable them per their query profile via DB_STATEMENT_TIMEOUT / DB_LOCK_TIMEOUT, and
migrations run with them unset (documented in the deploy runbook — 2M).
"""
from __future__ import annotations


def apply_postgres_hardening(databases: dict, env, debug: bool) -> dict:
    """Merge production Postgres connection hardening into databases['default'] in place.

    No-op unless `not debug` AND the default engine is PostgreSQL. Returns `databases`.
    """
    default = databases.get("default", {})
    engine = default.get("ENGINE", "")
    if debug or not engine.endswith("postgresql"):
        return databases

    options = dict(default.get("OPTIONS", {}))
    # setdefault: never clobber a value a DATABASE_URL already parsed into OPTIONS.
    options.setdefault("sslmode", env("DB_SSLMODE", default="require"))
    options.setdefault("connect_timeout", env("DB_CONNECT_TIMEOUT", default=10, cast=int))

    # Opt-in server-side timeouts (default unset → not imposed).
    server_opts = []
    stmt = env("DB_STATEMENT_TIMEOUT", default="")
    lock = env("DB_LOCK_TIMEOUT", default="")
    if stmt:
        server_opts.append(f"-c statement_timeout={stmt}")
    if lock:
        server_opts.append(f"-c lock_timeout={lock}")
    if server_opts:
        existing = options.get("options", "")
        options["options"] = (f"{existing} " + " ".join(server_opts)).strip()

    default["OPTIONS"] = options
    # Persistent connections must be paired with health checks (Django 4.1+) so a
    # recycled/failed-over connection is validated instead of surfacing as an error.
    default.setdefault("CONN_MAX_AGE", env("DB_CONN_MAX_AGE", default=60, cast=int))
    default["CONN_HEALTH_CHECKS"] = True
    databases["default"] = default
    return databases
