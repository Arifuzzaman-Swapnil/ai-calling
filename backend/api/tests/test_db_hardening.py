"""
Phase 2 (2B) unit tests: the Postgres connection-hardening helper + usage-event idempotency.
Both run on SQLite (no live Postgres needed) — the helper is a pure function and the usage
idempotency is enforced by the conditional unique constraint (a partial index SQLite supports).
"""
from django.test import TestCase

from config.db import apply_postgres_hardening


class _Env:
    """Minimal stand-in for the django-environ Env callable: env(key, default=, cast=)."""

    def __init__(self, values=None):
        self.values = values or {}

    def __call__(self, key, default=None, cast=None):
        v = self.values.get(key, default)
        if cast is not None and v is not None and not isinstance(v, cast):
            return cast(v)
        return v


def _pg(**opts):
    return {"default": {"ENGINE": "django.db.backends.postgresql", "NAME": "x", **opts}}


class PostgresHardeningTests(TestCase):
    def test_noop_in_debug(self):
        dbs = _pg()
        apply_postgres_hardening(dbs, _Env(), debug=True)
        self.assertNotIn("OPTIONS", dbs["default"])
        self.assertNotIn("CONN_HEALTH_CHECKS", dbs["default"])

    def test_noop_for_sqlite(self):
        dbs = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
        apply_postgres_hardening(dbs, _Env(), debug=False)
        self.assertNotIn("OPTIONS", dbs["default"])

    def test_hardens_postgres_in_production(self):
        dbs = _pg()
        apply_postgres_hardening(dbs, _Env(), debug=False)
        d = dbs["default"]
        self.assertEqual(d["OPTIONS"]["sslmode"], "require")
        self.assertEqual(d["OPTIONS"]["connect_timeout"], 10)
        self.assertTrue(d["CONN_HEALTH_CHECKS"])
        self.assertEqual(d["CONN_MAX_AGE"], 60)
        # Timeouts are opt-in: unset by default → no server-side `options` string.
        self.assertNotIn("options", d["OPTIONS"])

    def test_does_not_clobber_dsn_sslmode(self):
        dbs = _pg(OPTIONS={"sslmode": "verify-full"})
        apply_postgres_hardening(dbs, _Env(), debug=False)
        self.assertEqual(dbs["default"]["OPTIONS"]["sslmode"], "verify-full")

    def test_optin_statement_and_lock_timeouts(self):
        dbs = _pg()
        apply_postgres_hardening(
            dbs, _Env({"DB_STATEMENT_TIMEOUT": "30s", "DB_LOCK_TIMEOUT": "10s"}), debug=False
        )
        opts = dbs["default"]["OPTIONS"]["options"]
        self.assertIn("statement_timeout=30s", opts)
        self.assertIn("lock_timeout=10s", opts)


def _tenant(slug):
    from django.contrib.auth.models import User

    from tenants.models import Tenant

    user = User.objects.create_user(username=f"u_{slug}", email=f"{slug}@t.com", password="x")
    return Tenant.objects.create(owner=user, name=slug, slug=slug, status=Tenant.Status.TRIAL)


class UsageIdempotencyTests(TestCase):
    def setUp(self):
        self.tenant = _tenant("usage")

    def _count(self, kind="call"):
        from tenants.models import UsageRecord

        return UsageRecord.objects.filter(tenant=self.tenant, kind=kind).count()

    def test_same_external_ref_records_once(self):
        from tenants import usage

        usage.record(self.tenant, "call", 1, external_ref="call:42")
        usage.record(self.tenant, "call", 1, external_ref="call:42")  # retry → no-op
        self.assertEqual(self._count(), 1)

    def test_different_external_ref_records_twice(self):
        from tenants import usage

        usage.record(self.tenant, "call", 1, external_ref="call:1")
        usage.record(self.tenant, "call", 1, external_ref="call:2")
        self.assertEqual(self._count(), 2)

    def test_no_external_ref_is_additive(self):
        from tenants import usage

        usage.record(self.tenant, "llm_tokens", 100)
        usage.record(self.tenant, "llm_tokens", 250)
        self.assertEqual(self._count("llm_tokens"), 2)
