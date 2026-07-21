"""
In-app Logs viewer (api/log_views.py) + the DBLogHandler writer, wired in Tier-4. The parked
reader/writer both referenced a `tenants.models.SystemLog` that didn't exist. These pin the
handler → table write and the three read endpoints (system / activity / calls), including
tenant scoping and the staff-only traceback gate.

Run with:  python manage.py test api.tests.test_logs
"""
import logging

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from api.tests.test_isolation import _auth_client, _make_lead, _make_tenant
from crm.models import CallLog
from tenants.log_handler import DBLogHandler
from tenants.models import SystemLog


def _record(name="myapp", level=logging.ERROR, msg="boom %s", args=("y",), func="fn"):
    rec = logging.LogRecord(name=name, level=level, pathname="mymod.py", lineno=42,
                            msg=msg, args=args, exc_info=None, func=func)
    return rec


class DBLogHandlerTests(TestCase):
    def test_warning_plus_record_is_persisted(self):
        DBLogHandler().emit(_record())
        row = SystemLog.objects.get(message="boom y")
        self.assertEqual(row.level, "ERROR")
        self.assertEqual(row.logger_name, "myapp")
        self.assertEqual(row.line, 42)
        self.assertEqual(row.func, "fn")

    def test_db_logger_records_are_skipped(self):
        DBLogHandler().emit(_record(name="django.db.backends", msg="SELECT 1", args=()))
        self.assertFalse(SystemLog.objects.filter(logger_name="django.db.backends").exists())


class SystemLogsViewTests(TestCase):
    def setUp(self):
        self.tenant, self.owner = _make_tenant("logs_a")
        self.other, _ = _make_tenant("logs_b")
        self.client = _auth_client(self.owner)
        SystemLog.objects.create(tenant=self.tenant, level="ERROR", logger_name="app",
                                 message="mine failed", traceback="SECRET TRACE")
        SystemLog.objects.create(tenant=self.other, level="ERROR", logger_name="app",
                                 message="theirs failed")

    def test_tenant_sees_only_own_and_traceback_is_staff_gated(self):
        resp = self.client.get("/api/logs/system")
        self.assertEqual(resp.status_code, 200)
        msgs = [r["message"] for r in resp.data["results"]]
        self.assertEqual(msgs, ["mine failed"])              # scoped to own tenant
        row = resp.data["results"][0]
        self.assertEqual(row["traceback"], "")               # non-staff: redacted
        self.assertTrue(row["has_traceback"])                # but flagged present

    def test_staff_can_see_all_with_scope_all_and_raw_traceback(self):
        staff = User.objects.create_user("staff@x.com", password="x", is_staff=True)
        resp = _auth_client(staff).get("/api/logs/system?scope=all")
        msgs = {r["message"] for r in resp.data["results"]}
        self.assertEqual(msgs, {"mine failed", "theirs failed"})
        mine = next(r for r in resp.data["results"] if r["message"] == "mine failed")
        self.assertEqual(mine["traceback"], "SECRET TRACE")  # staff sees raw

    def test_level_filter(self):
        SystemLog.objects.create(tenant=self.tenant, level="WARNING", message="just a warning")
        resp = self.client.get("/api/logs/system?level=warning")
        self.assertEqual([r["message"] for r in resp.data["results"]], ["just a warning"])

    def test_requires_auth(self):
        self.assertIn(APIClient().get("/api/logs/system").status_code, (401, 403))


class ActivityAndCallLogsViewTests(TestCase):
    def setUp(self):
        self.tenant, self.owner = _make_tenant("logs_ac")
        self.client = _auth_client(self.owner)

    def test_call_logs_scoped(self):
        lead = _make_lead(self.tenant, 950)
        CallLog.objects.create(tenant=self.tenant, lead=lead, call_type="qualify",
                               status="ended", summary="did a thing")
        resp = self.client.get("/api/logs/calls")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data["results"]), 1)
        self.assertEqual(resp.data["results"][0]["summary"], "did a thing")

    def test_activity_logs_render(self):
        from tenants import audit

        audit.log("test.action", tenant=self.tenant, target_type="lead", target_id=1)
        resp = self.client.get("/api/logs/activity")
        self.assertEqual(resp.status_code, 200)
        actions = [r["action"] for r in resp.data["results"]]
        self.assertIn("test.action", actions)
