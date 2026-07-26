"""
Phase 3, P3-04 — operator health dashboard.

The two assertions that matter most:
  * `unknown` never renders as healthy (an unprobed component must not read as fine), and
  * no probe can leak a secret or a traceback into the response.
"""
import tempfile
from unittest import mock

from django.core.cache import caches
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from api import health_probes
from api.health_probes import DEGRADED, HEALTHY, UNAVAILABLE, UNKNOWN, ProbeResult
from api.tests.factories import auth_client, make_staff, make_user


def _p(component, state, **kw):
    return ProbeResult(component=component, state=state, **kw)


def _stub_configs(rows):
    """Stand in for TenantConfig rows whose `*_configured` properties decrypt credentials."""
    return mock.patch("tenants.models.TenantConfig.objects.all",
                      return_value=mock.Mock(iterator=lambda: iter(rows)))


class ProbeCoverageTests(TestCase):
    """Phase 3 remediation S10/S11 — three ways the dashboard was quietly wrong."""

    def test_a_crashing_probe_keeps_its_own_component_name(self):
        """It used to be reported as the literal string "unknown_probe", which the UI has no
        row for — so the component VANISHED from the page rather than showing unavailable,
        while the rollup (which only inspects named components) could still read Healthy.
        A four-state model whose failure mode is invisibility is not a four-state model."""
        boom = mock.Mock(side_effect=RuntimeError("probe exploded"))
        with mock.patch.object(health_probes, "probe_redis", boom):
            results = health_probes.run_all()

        by_name = {r.component: r for r in results}
        self.assertIn("redis", by_name)
        self.assertEqual(by_name["redis"].state, UNAVAILABLE)
        self.assertNotIn("unknown_probe", by_name)
        # And the detail stays safe — the type name, never the message.
        self.assertEqual(by_name["redis"].detail, "RuntimeError")

    def test_retell_is_probed(self):
        """Retell is a supported provider (settings.RETELL, VOICE_PROVIDER=retell) and had
        no probe at all, so a platform running on it reported no carrier status."""
        names = {r.component for r in health_probes.run_all()}
        self.assertIn("telephony_retell", names)

    def test_every_named_p3_04_component_is_present(self):
        names = {r.component for r in health_probes.run_all()}
        for expected in ("django_api", "postgres", "redis", "celery_worker", "celery_beat",
                         "relay", "object_storage", "telephony_twilio", "telephony_telnyx",
                         "telephony_retell", "openai", "google_calendar"):
            self.assertIn(expected, names)

    def test_tenant_provider_counts_actually_return_a_number(self):
        """The old query filtered on `twilio_configured`, which is a @property not a field.
        Every call raised FieldError into a bare `except`, so this key never appeared — and
        an always-absent count is indistinguishable from a count of zero.

        The credential columns are EncryptedTextField, so this cannot be re-expressed as a
        SQL predicate either: Fernet is non-deterministic, and `.exclude(field="")` compares
        against a freshly-encrypted empty string that never equals the stored ciphertext.
        The count is therefore evaluated in Python via the property — which is what these
        stubs stand in for, so the test does not depend on a local FIELD_ENCRYPTION_KEY
        (the dev .env ships that blank, which is the cause of the suite's 9 known failures).
        """
        configured = mock.Mock(twilio_configured=True)
        unconfigured = mock.Mock(twilio_configured=False)
        with _stub_configs([configured, unconfigured, configured]):
            result = health_probes.probe_telephony("twilio")

        self.assertIn("tenants_configured", result.meta)
        self.assertEqual(result.meta["tenants_configured"], 2)

    def test_a_partially_configured_tenant_is_not_counted(self):
        """Mirrors the property: every credential must be present."""
        with _stub_configs([mock.Mock(twilio_configured=False)]):
            self.assertEqual(
                health_probes.probe_telephony("twilio").meta.get("tenants_configured"), 0)

    def test_a_decryption_failure_degrades_the_count_not_the_page(self):
        """A blank/rotated key must not take the whole health dashboard down over a
        drill-down detail."""
        with mock.patch("tenants.models.TenantConfig.objects") as objs:
            objs.all.side_effect = RuntimeError("FIELD_ENCRYPTION_KEY is not configured")
            result = health_probes.probe_telephony("twilio")
        self.assertNotIn("tenants_configured", result.meta)

    def test_retell_reports_no_per_tenant_count(self):
        """Retell is platform-level only — a count of 0 would imply nobody uses it."""
        self.assertNotIn("tenants_configured", health_probes.probe_telephony("retell").meta)

    def test_release_identity_reports_four_distinct_facts(self):
        """P3-04 asks for build SHA, environment, deployment time and release version.
        Three of them used to be the same string."""
        meta = health_probes.probe_django_api().meta
        for key in ("git_sha", "environment", "build_time", "release_version", "started_at"):
            self.assertIn(key, meta)
        self.assertTrue(meta["started_at"], "no process start time reported")

    @override_settings(RELEASE_VERSION="v1.4.2", RELEASE="abc123")
    def test_release_version_is_the_tag_when_one_exists(self):
        self.assertEqual(health_probes.probe_django_api().meta["release_version"], "v1.4.2")


class HealthOverviewAuthTests(TestCase):
    def setUp(self):
        self.url = reverse("health-overview")
        caches["shared"].clear()

    def test_anonymous_is_rejected(self):
        self.assertIn(self.client.get(self.url).status_code, (401, 403))

    def test_non_staff_is_forbidden(self):
        self.assertEqual(auth_client(make_user("h-pleb")).get(self.url).status_code, 403)

    def test_staff_is_allowed(self):
        self.assertEqual(auth_client(make_staff("h-staff")).get(self.url).status_code, 200)


class HealthOverviewShapeTests(TestCase):
    def setUp(self):
        self.url = reverse("health-overview")
        self.client_ = auth_client(make_staff("h-shape"))
        caches["shared"].clear()
        self.addCleanup(caches["shared"].clear)

    def test_returns_200_even_when_everything_is_down(self):
        """A 503 would collapse the four-state model into 'couldn’t load' in the client."""
        with mock.patch.object(health_probes, "run_all",
                               return_value=[_p("postgres", UNAVAILABLE, detail="OperationalError")]):
            resp = self.client_.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["overall"], UNAVAILABLE)

    def test_rollup_degrades_on_a_degraded_component(self):
        with mock.patch.object(health_probes, "run_all", return_value=[
            _p("postgres", HEALTHY), _p("object_storage", HEALTHY),
            _p("relay", DEGRADED, detail="version skew"),
        ]):
            self.assertEqual(self.client_.get(self.url).json()["overall"], DEGRADED)

    def test_rollup_ignores_optional_components_that_are_merely_unconfigured(self):
        """No Google account and no OpenAI key must not drag the platform to degraded."""
        with mock.patch.object(health_probes, "run_all", return_value=[
            _p("postgres", HEALTHY), _p("object_storage", HEALTHY),
            _p("google_calendar", UNKNOWN), _p("openai", UNKNOWN),
        ]):
            self.assertEqual(self.client_.get(self.url).json()["overall"], HEALTHY)

    def test_a_required_component_that_is_unknown_degrades(self):
        with override_settings(REDIS_URL="redis://localhost:6379/0"):
            with mock.patch.object(health_probes, "run_all", return_value=[
                _p("postgres", HEALTHY), _p("object_storage", HEALTHY), _p("redis", UNKNOWN),
            ]):
                self.assertEqual(self.client_.get(self.url).json()["overall"], DEGRADED)

    def test_every_component_carries_the_four_state_contract(self):
        data = self.client_.get(self.url).json()
        self.assertIn("components", data)
        for c in data["components"]:
            self.assertIn(c["state"], {HEALTHY, DEGRADED, UNAVAILABLE, UNKNOWN})
            self.assertIn("component", c)
            self.assertIn("checked_at", c)

    def test_caching_and_the_fresh_bypass(self):
        with mock.patch.object(health_probes, "run_all",
                               return_value=[_p("postgres", HEALTHY)]) as run:
            self.assertFalse(self.client_.get(self.url).json()["cached"])
            self.assertTrue(self.client_.get(self.url).json()["cached"])
            self.assertEqual(run.call_count, 1)
            self.client_.get(self.url, {"fresh": "1"})
            self.assertEqual(run.call_count, 2)

    def test_repeated_fresh_requests_are_rate_limited(self):
        """An operator holding down 'Re-run checks' must not trigger a probe storm."""
        with mock.patch.object(health_probes, "run_all",
                               return_value=[_p("postgres", HEALTHY)]) as run:
            self.client_.get(self.url, {"fresh": "1"})
            self.client_.get(self.url, {"fresh": "1"})
            self.client_.get(self.url, {"fresh": "1"})
            self.assertEqual(run.call_count, 1)


class HealthSecretLeakTests(TestCase):
    """No probe may put an exception message, a secret or a traceback into the response."""

    SECRET = "sk-live-SUPERSECRET-abc123"

    def setUp(self):
        self.url = reverse("health-overview")
        self.client_ = auth_client(make_staff("h-leak"))
        caches["shared"].clear()
        self.addCleanup(caches["shared"].clear)

    def test_probe_exceptions_never_leak_their_message(self):
        boom = RuntimeError(f"connection failed using {self.SECRET} at db.internal:5432")
        targets = ["probe_postgres", "probe_redis", "probe_celery_worker", "probe_celery_beat",
                   "probe_relay", "probe_object_storage", "probe_openai",
                   "probe_google_calendar"]
        with mock.patch.multiple(
            health_probes, **{name: mock.DEFAULT for name in targets}
        ) as mocks:
            for m in mocks.values():
                m.side_effect = boom
            body = self.client_.get(self.url).content.decode()

        self.assertNotIn(self.SECRET, body)
        self.assertNotIn("db.internal", body)
        self.assertNotIn("Traceback", body)
        # It should still be a well-formed report, not an error page.
        self.assertIn("components", body)

    def test_safe_detail_is_the_class_name_only(self):
        detail = health_probes._safe_detail(ValueError(self.SECRET))
        self.assertEqual(detail, "ValueError")
        self.assertNotIn(self.SECRET, detail)


class ProbeBehaviourTests(TestCase):
    def test_redis_unconfigured_is_unknown_not_healthy(self):
        """/health/ready reports this as healthy (fine for a boolean, misleading on a
        dashboard). The four-state model exists to draw exactly this distinction."""
        with override_settings(REDIS_URL=""):
            r = health_probes.probe_redis()
        self.assertEqual(r.state, UNKNOWN)
        self.assertEqual(r.meta.get("reason"), health_probes.REASON_NOT_CONFIGURED)

    def test_storage_probe_round_trips_and_cleans_up(self):
        from django.core.files.storage import default_storage

        with tempfile.TemporaryDirectory() as tmp:
            with override_settings(MEDIA_ROOT=tmp):
                r = health_probes.probe_object_storage()
                self.assertEqual(r.state, HEALTHY)
                self.assertFalse(default_storage.exists("healthcheck/probe.txt"))

    def test_storage_probe_cleans_up_even_when_the_read_fails(self):
        """A failed comparison must not leave one orphaned probe object per poll."""
        from django.core.files.storage import default_storage

        with tempfile.TemporaryDirectory() as tmp:
            with override_settings(MEDIA_ROOT=tmp):
                with mock.patch.object(default_storage, "open",
                                       side_effect=OSError("disk gone")):
                    r = health_probes.probe_object_storage()
                self.assertEqual(r.state, UNAVAILABLE)
                self.assertEqual(r.detail, "OSError")
                self.assertFalse(default_storage.exists("healthcheck/probe.txt"))

    def test_relay_version_skew_is_degraded_not_healthy(self):
        with override_settings(VOICE={"PUBLIC_BASE": "https://relay.test"}, RELEASE="aaa111"):
            with mock.patch("requests.get") as get:
                get.return_value.raise_for_status = lambda: None
                get.return_value.json = lambda: {"git_sha": "bbb222"}
                r = health_probes.probe_relay()
        self.assertEqual(r.state, DEGRADED)
        self.assertEqual(r.detail, "version skew")

    def test_relay_matching_sha_is_healthy(self):
        with override_settings(VOICE={"PUBLIC_BASE": "https://relay.test"}, RELEASE="aaa111"):
            with mock.patch("requests.get") as get:
                get.return_value.raise_for_status = lambda: None
                get.return_value.json = lambda: {"git_sha": "aaa111"}
                r = health_probes.probe_relay()
        self.assertEqual(r.state, HEALTHY)

    def test_relay_unconfigured_is_unknown(self):
        with override_settings(VOICE={"PUBLIC_BASE": ""}):
            self.assertEqual(health_probes.probe_relay().state, UNKNOWN)

    def test_beat_heartbeat_states(self):
        from datetime import timedelta

        key = health_probes.BEAT_HEARTBEAT_KEY
        with override_settings(CELERY_ENABLED=True):
            caches["shared"].delete(key)
            self.assertEqual(health_probes.probe_celery_beat().state, UNKNOWN)

            caches["shared"].set(key, timezone.now().isoformat(), 900)
            self.assertEqual(health_probes.probe_celery_beat().state, HEALTHY)

            caches["shared"].set(
                key, (timezone.now() - timedelta(seconds=300)).isoformat(), 900)
            self.assertEqual(health_probes.probe_celery_beat().state, DEGRADED)

            caches["shared"].set(
                key, (timezone.now() - timedelta(seconds=1200)).isoformat(), 900)
            self.assertEqual(health_probes.probe_celery_beat().state, UNAVAILABLE)
        caches["shared"].delete(key)

    def test_beat_heartbeat_task_writes_the_marker(self):
        from crm.tasks import beat_heartbeat_task

        caches["shared"].delete(health_probes.BEAT_HEARTBEAT_KEY)
        beat_heartbeat_task()
        self.assertTrue(caches["shared"].get(health_probes.BEAT_HEARTBEAT_KEY))
        caches["shared"].delete(health_probes.BEAT_HEARTBEAT_KEY)

    def test_celery_worker_never_returns_hostnames(self):
        with override_settings(CELERY_ENABLED=True):
            with mock.patch("config.celery.app") as app:
                app.control.inspect.return_value.ping.return_value = {
                    "worker@secret-host-1": {"ok": "pong"},
                }
                r = health_probes.probe_celery_worker()
        self.assertEqual(r.state, HEALTHY)
        self.assertEqual(r.meta, {"worker_count": 1})
        self.assertNotIn("secret-host-1", str(r.as_dict()))


class ExistingHealthEndpointsUnchangedTests(TestCase):
    """The four pre-existing probes are a stable contract — P3-04 must not alter them."""

    def test_ready_shape(self):
        data = self.client.get(reverse("health-ready")).json()
        self.assertEqual(set(data.keys()), {"ready", "db", "redis"})

    def test_live_shape(self):
        self.assertEqual(self.client.get(reverse("health-live")).json(), {"status": "ok"})

    def test_meta_shape(self):
        data = self.client.get(reverse("meta")).json()
        self.assertEqual(set(data.keys()), {"service", "environment", "git_sha", "build_time"})
