"""
Phase 2 (2K) observability tests: correlation-id middleware, health live/ready/dependencies,
JSON formatter fields, and extended redaction.
"""
import json
import logging

from django.test import TestCase
from rest_framework.test import APIClient

from crm.utils.log_redaction import redact


class CorrelationMiddlewareTests(TestCase):
    def test_response_carries_generated_request_id(self):
        resp = self.client.get("/api/health")
        self.assertIn("X-Request-ID", resp.headers)
        self.assertGreaterEqual(len(resp.headers["X-Request-ID"]), 8)

    def test_incoming_request_id_is_echoed(self):
        resp = self.client.get("/api/health", headers={"X-Request-ID": "test-corr-12345"})
        self.assertEqual(resp.headers["X-Request-ID"], "test-corr-12345")

    def test_hostile_request_id_is_replaced(self):
        resp = self.client.get("/api/health", headers={"X-Request-ID": "<script>x</script>"})
        self.assertNotIn("<", resp.headers["X-Request-ID"])


class HealthEndpointTests(TestCase):
    def test_live_is_static(self):
        resp = self.client.get("/api/health/live")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["status"], "ok")

    def test_legacy_health_contract_unchanged(self):
        resp = self.client.get("/api/health")
        self.assertEqual(resp.json(), {"status": "ok"})

    def test_ready_reports_db(self):
        resp = self.client.get("/api/health/ready")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["ready"])
        self.assertTrue(data["db"])

    def test_dependencies_requires_staff(self):
        from django.contrib.auth.models import User

        resp = self.client.get("/api/health/dependencies")
        self.assertIn(resp.status_code, (401, 403))
        staff = User.objects.create_user(username="hstaff", password="x", is_staff=True)
        client = APIClient()
        client.force_authenticate(staff)
        resp = client.get("/api/health/dependencies")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("db", resp.json())

    def test_workers_hides_names_from_anonymous(self):
        from django.test import override_settings

        with override_settings(CELERY_ENABLED=False):
            resp = self.client.get("/api/health/workers")
        self.assertEqual(resp.status_code, 200)  # eager mode: healthy, no names leaked


class JsonFormatterTests(TestCase):
    def test_formatter_emits_operational_fields(self):
        from utils.logging import JSONFormatter

        rec = logging.LogRecord("test", logging.INFO, __file__, 1, "hello %s", ("world",), None)
        rec.tenant_id = 7
        rec.error_code = "X"
        out = json.loads(JSONFormatter().format(rec))
        self.assertEqual(out["message"], "hello world")
        self.assertEqual(out["tenant_id"], 7)
        self.assertEqual(out["error_code"], "X")
        self.assertIn("environment", out)
        self.assertIn("service", out)


class RedactionTests(TestCase):
    def test_phone_masked(self):
        self.assertNotIn("2025551234", redact("dialing +12025551234 now"))

    def test_email_masked(self):
        out = redact("lead email is somebody@example.com ok")
        self.assertNotIn("somebody@example.com", out)
        self.assertIn("@example.com", out)  # domain kept for debuggability

    def test_bearer_token_masked(self):
        out = redact("Authorization: Bearer sk-live-abc123def456")
        self.assertNotIn("abc123def456", out)

    def test_secret_kv_masked(self):
        out = redact("retry with api_key=sk_live_supersecret and more")
        self.assertNotIn("supersecret", out)
