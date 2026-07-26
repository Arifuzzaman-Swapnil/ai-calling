"""
Phase 3 remediation S3–S7 — five disclosure/bypass defects an independent audit found in
surfaces that had already been signed off as complete.

The common shape is worth naming, because it is what made them survive the first review:
in every case a *nearby* control was correct, and that correctness was read as coverage.
`health_workers` withheld worker hostnames from anonymous callers but handed them the broker
password on the error path. The dead-letter view called `redact()` on its payload, but
`redact()` had no rule for a token in a URL path. The export docstring promised that every
free-text cell was redacted, and the activity branch redacted nothing. The SMS test-send
checked the suppression list but not the kill switch.

Each test below fails against the pre-fix code.
"""
from unittest import mock

from django.test import TestCase
from django.urls import reverse

from api.tests.factories import auth_client, make_lead, make_staff, make_tenant, make_user
from crm.utils.log_redaction import redact, redact_structure
from tenants import flags

# What a Redis/Celery broker failure actually stringifies to.
BROKER_ERROR = ("Error 111 connecting to redis-broker.internal:6379 using password "
                "sk-live-SUPERSECRET-VALUE. Connection refused.")


class HealthWorkersDisclosureTests(TestCase):
    """S3 — an anonymous readiness probe must not return the broker credentials."""

    def setUp(self):
        self.url = reverse("health-workers")

    def _force_broker_failure(self):
        return mock.patch("config.celery.app.control.inspect",
                          side_effect=ConnectionError(BROKER_ERROR))

    def test_anonymous_caller_gets_no_credentials(self):
        with self.settings(CELERY_ENABLED=True), self._force_broker_failure():
            resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 503)
        body = resp.content.decode()
        self.assertNotIn("SUPERSECRET", body)
        self.assertNotIn("redis-broker.internal", body)
        self.assertNotIn("6379", body)
        self.assertEqual(resp.json()["error"], "ConnectionError")

    def test_staff_still_get_the_actionable_detail(self):
        """Withholding it from everyone would make the probe useless for the person
        actually diagnosing the outage."""
        client = auth_client(make_staff("health-staff"))
        with self.settings(CELERY_ENABLED=True), self._force_broker_failure():
            resp = client.get(self.url)
        self.assertIn("redis-broker.internal", resp.json()["error"])

    def test_a_non_staff_authenticated_user_is_treated_as_anonymous(self):
        client = auth_client(make_user("health-pleb"))
        with self.settings(CELERY_ENABLED=True), self._force_broker_failure():
            resp = client.get(self.url)
        self.assertNotIn("SUPERSECRET", resp.content.decode())


class MessagingKillSwitchCoverageTests(TestCase):
    """S4 — the template test-send reached Twilio without consulting any kill switch."""

    def setUp(self):
        flags.clear_cache()
        self.addCleanup(flags.clear_cache)
        self.owner = make_user("tpl-owner")
        self.tenant = make_tenant("tpl", owner=self.owner)
        self.client_ = auth_client(self.owner)
        self.url = reverse("template-test-send")

    def _send(self):
        return self.client_.post(
            self.url, {"to_number": "+12125550123", "rendered_body": "hello"}, format="json")

    def test_messaging_kill_stops_the_test_send(self):
        flags.set_flag("messaging", False, note="incident")
        flags.clear_cache()
        with mock.patch("twilio.rest.Client") as client:
            resp = self._send()
        self.assertEqual(resp.status_code, 409)
        client.assert_not_called()

    def test_sms_kill_stops_the_test_send(self):
        flags.set_flag("sms", False, note="carrier incident")
        flags.clear_cache()
        with mock.patch("twilio.rest.Client") as client:
            resp = self._send()
        self.assertEqual(resp.status_code, 409)
        client.assert_not_called()

    def test_emergency_stop_stops_the_test_send(self):
        """The platform stop must mean stop. This was the most serious half of S4: an
        operator hitting the big red switch had no reason to think this route stayed live."""
        flags.set_flag(flags.EMERGENCY_STOP, True, note="drill")
        flags.clear_cache()
        with mock.patch("twilio.rest.Client") as client:
            resp = self._send()
        self.assertEqual(resp.status_code, 409)
        client.assert_not_called()


class UrlTokenRedactionTests(TestCase):
    """S5 — a capability token in a URL PATH, which the key=value rule cannot see."""

    def test_manage_url_token_is_masked(self):
        raw = "https://app.example.com/manage/9f3c1a77secrettoken"
        out = redact(raw)
        self.assertNotIn("9f3c1a77secrettoken", out)
        self.assertIn("/manage/***", out)

    def test_other_capability_paths_are_masked(self):
        for seg in ("reschedule", "unsubscribe", "confirm", "verify"):
            with self.subTest(seg=seg):
                out = redact(f"https://app.example.com/{seg}/AbCd1234EfGh5678")
                self.assertNotIn("AbCd1234EfGh5678", out)

    def test_a_bare_token_kv_is_masked(self):
        """The old rule matched auth_token/access_token but not a plain `token=`."""
        self.assertNotIn("hunter2secret", redact("token=hunter2secret"))
        self.assertNotIn("abc123def456", redact("client_secret: abc123def456"))

    def test_an_ordinary_url_is_left_readable(self):
        """Over-redaction costs an operator the ability to read their own logs."""
        url = "https://app.example.com/leads/42"
        self.assertEqual(redact(url), url)

    def test_redact_structure_walks_nested_json_and_keeps_shape(self):
        payload = {"ctx": {"manage_url": "https://x.test/manage/TOKENTOKENTOKEN",
                           "api_key": "sk-supersecret"},
                   "items": [{"email": "lead@example.com"}]}
        out = redact_structure(payload)
        self.assertIsInstance(out, dict)
        self.assertIsInstance(out["items"], list)
        flat = str(out)
        self.assertNotIn("TOKENTOKENTOKEN", flat)
        self.assertNotIn("sk-supersecret", flat)
        self.assertNotIn("lead@example.com", flat)
        self.assertIn("ctx", out)  # keys untouched


class CsvInjectionTests(TestCase):
    """S6 — an export is opened in Excel by the operator who requested it."""

    def test_formula_cells_are_neutralised(self):
        from api.csv_utils import sanitize_cell

        for payload in ("=cmd|'/c calc'!A1", "+1+1", "@SUM(A1)", "=HYPERLINK(\"http://x\")",
                        "\t=1+1", "\r=1+1"):
            with self.subTest(payload=payload):
                self.assertTrue(sanitize_cell(payload).startswith("'"))

    def test_ordinary_values_are_untouched(self):
        from api.csv_utils import sanitize_cell

        for payload in ("hello", "lead@example.com", "+12125550123", "2026-07-27T00:00:00"):
            with self.subTest(payload=payload):
                self.assertEqual(sanitize_cell(payload), payload)

    def test_negative_numbers_are_not_mangled(self):
        from api.csv_utils import sanitize_cell

        self.assertEqual(sanitize_cell("-5"), "-5")
        self.assertEqual(sanitize_cell("-1.25"), "-1.25")

    def test_the_streamed_export_applies_it(self):
        """The point of putting it in csv_response is that no call site can forget."""
        from api.csv_utils import csv_response

        resp = csv_response("x.csv", ["a"], iter([["=cmd|'/c calc'!A1"]]))
        body = b"".join(resp.streaming_content).decode()
        data_row = body.split("\r\n")[1]
        # The payload must still be READABLE — the fix is to stop the spreadsheet
        # evaluating it, not to destroy the evidence an operator is exporting.
        self.assertIn("cmd|'/c calc'!A1", data_row)
        self.assertFalse(data_row.lstrip('"').startswith("="),
                         f"cell still opens with '=': {data_row!r}")


class ActivityExportRedactionTests(TestCase):
    """S7 — the export docstring promised redaction the activity branch never applied."""

    def setUp(self):
        self.staff = make_staff("exp-staff")
        self.client_ = auth_client(self.staff)
        self.tenant = make_tenant("exp")

    def _make_audit_row(self):
        from tenants.models import AuditLog

        return AuditLog.objects.create(
            tenant=self.tenant, actor=self.staff, action="lead.update",
            target_type="lead +12125550123", target_id="lead@example.com",
            metadata={"api_key": "sk-supersecret",
                      "manage_url": "https://x.test/manage/TOKENTOKENTOKEN"})

    def test_activity_csv_redacts_subject_data(self):
        self._make_audit_row()
        resp = self.client_.get(reverse("logs-export"), {"table": "activity", "scope": "all"})
        body = b"".join(resp.streaming_content).decode()
        self.assertNotIn("lead@example.com", body)
        self.assertNotIn("2125550123", body)

    def test_activity_csv_keeps_the_actor_readable(self):
        """Deliberate asymmetry — an audit export that hides who acted is not an audit."""
        self._make_audit_row()
        resp = self.client_.get(reverse("logs-export"), {"table": "activity", "scope": "all"})
        body = b"".join(resp.streaming_content).decode()
        self.assertIn(self.staff.email, body)

    def test_activity_json_redacts_metadata(self):
        self._make_audit_row()
        resp = self.client_.get(reverse("logs-activity"), {"scope": "all"})
        body = resp.content.decode()
        self.assertNotIn("sk-supersecret", body)
        self.assertNotIn("TOKENTOKENTOKEN", body)

    def test_activity_json_metadata_is_still_an_object(self):
        """Stringifying would have been the lazy fix and would break the UI's JSON view."""
        self._make_audit_row()
        resp = self.client_.get(reverse("logs-activity"), {"scope": "all"})
        # The request itself writes a `platform.cross_tenant_view` row, so select ours
        # rather than trusting ordering.
        row = next(r for r in resp.json()["results"] if r["action"] == "lead.update")
        self.assertIsInstance(row["metadata"], dict)
        self.assertIn("api_key", row["metadata"])       # key preserved
        self.assertEqual(row["metadata"]["api_key"], "***")  # value gone


class TracebackRedactionTests(TestCase):
    """S7 — the logging filter only rewrote record.msg, so tracebacks were stored raw."""

    def test_a_stored_traceback_is_redacted(self):
        import logging

        from tenants.models import SystemLog

        logger = logging.getLogger("api.tests.traceback-redaction")
        try:
            raise ConnectionError(BROKER_ERROR)
        except ConnectionError:
            logger.exception("worker connect failed")

        row = SystemLog.objects.filter(logger_name="api.tests.traceback-redaction").first()
        self.assertIsNotNone(row, "the DB log handler did not store the row")
        self.assertNotIn("SUPERSECRET", row.traceback or "")
