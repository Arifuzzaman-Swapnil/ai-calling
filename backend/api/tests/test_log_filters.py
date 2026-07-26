"""
Phase 3, P3-06 — log filters, the call lifecycle timeline and CSV export.

The assertion that matters most is the scope-safety one: every new filter is applied AFTER
_scope(), so a tenant user filtering by another tenant's ids must get zero rows rather than
a leak. A filter that could widen a scope would be a tenant-isolation break.
"""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from api.tests.factories import auth_client, make_lead, make_staff, make_tenant, make_user
from crm.models import CallLog
from tenants.models import AuditLog, SystemLog


class LogFilterTests(TestCase):
    def setUp(self):
        self.t1 = make_tenant("logs-a")
        self.t2 = make_tenant("logs-b")
        self.user1 = self.t1.owner
        self.client1 = auth_client(self.user1)

        self.lead1 = make_lead(self.t1, 1)
        self.lead2 = make_lead(self.t2, 1)

        SystemLog.objects.create(tenant=self.t1, level="ERROR", logger_name="api.views",
                                 message="boom", correlation_id="cid-1",
                                 error_category="TEMPORARY_EXTERNAL_FAILURE", traceback="T")
        SystemLog.objects.create(tenant=self.t1, level="WARNING", logger_name="voice.relay",
                                 message="slow", correlation_id="cid-2")
        SystemLog.objects.create(tenant=self.t2, level="ERROR", logger_name="api.views",
                                 message="other tenant", correlation_id="cid-1")

    def test_correlation_id_is_exposed_and_filterable(self):
        url = reverse("logs-system")
        data = self.client1.get(url).json()
        self.assertIn("correlation_id", data["results"][0])
        self.assertEqual(self.client1.get(url, {"correlation_id": "cid-1"}).json()["count"], 1)

    def test_error_category_filter(self):
        data = self.client1.get(reverse("logs-system"),
                                {"error_category": "TEMPORARY_EXTERNAL_FAILURE"}).json()
        self.assertEqual(data["count"], 1)

    def test_source_alias_maps_logger_prefixes(self):
        url = reverse("logs-system")
        self.assertEqual(self.client1.get(url, {"source": "relay"}).json()["count"], 1)
        self.assertEqual(self.client1.get(url, {"source": "api"}).json()["count"], 1)

    def test_has_traceback_filter(self):
        url = reverse("logs-system")
        self.assertEqual(self.client1.get(url, {"has_traceback": "1"}).json()["count"], 1)
        self.assertEqual(self.client1.get(url, {"has_traceback": "0"}).json()["count"], 1)

    def test_date_range_filter(self):
        url = reverse("logs-system")
        tomorrow = (timezone.now() + timedelta(days=1)).date().isoformat()
        self.assertEqual(self.client1.get(url, {"from": tomorrow}).json()["count"], 0)
        yesterday = (timezone.now() - timedelta(days=1)).date().isoformat()
        self.assertEqual(self.client1.get(url, {"from": yesterday}).json()["count"], 2)

    def test_a_malformed_date_is_ignored_not_a_500(self):
        resp = self.client1.get(reverse("logs-system"), {"from": "yesterday-ish"})
        self.assertEqual(resp.status_code, 200)

    def test_filters_can_only_narrow_never_widen_scope(self):
        """The tenant-isolation assertion: filtering by ANOTHER tenant's correlation id
        returns nothing, rather than reaching across the scope boundary."""
        data = self.client1.get(reverse("logs-system"), {"correlation_id": "cid-1"}).json()
        self.assertEqual(data["count"], 1)
        self.assertNotIn("other tenant", str(data["results"]))

    def test_call_filters_cannot_reach_another_tenants_lead(self):
        CallLog.objects.create(tenant=self.t2, lead=self.lead2, provider="twilio",
                               status="ended", direction="outbound")
        data = self.client1.get(reverse("logs-calls"), {"lead_id": str(self.lead2.id)}).json()
        self.assertEqual(data["count"], 0)

    def test_call_filters_narrow(self):
        CallLog.objects.create(tenant=self.t1, lead=self.lead1, provider="twilio",
                               status="ended", direction="outbound", correlation_id="c-1")
        CallLog.objects.create(tenant=self.t1, lead=self.lead1, provider="telnyx",
                               status="failed", direction="inbound")
        url = reverse("logs-calls")
        self.assertEqual(self.client1.get(url, {"provider": "twilio"}).json()["count"], 1)
        self.assertEqual(self.client1.get(url, {"direction": "inbound"}).json()["count"], 1)
        self.assertEqual(self.client1.get(url, {"correlation_id": "c-1"}).json()["count"], 1)
        self.assertEqual(self.client1.get(url, {"lead_id": str(self.lead1.id)}).json()["count"], 2)

    def test_bad_numeric_filter_yields_nothing_rather_than_erroring(self):
        resp = self.client1.get(reverse("logs-calls"), {"lead_id": "not-a-number"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["count"], 0)

    def test_activity_action_prefix_filter_serves_webhook_type(self):
        AuditLog.objects.create(tenant=self.t1, action="webhook.twilio.received")
        AuditLog.objects.create(tenant=self.t1, action="lead.dnc")
        data = self.client1.get(reverse("logs-activity"), {"action": "webhook."}).json()
        self.assertEqual(data["count"], 1)

    def test_activity_exposes_correlation_id(self):
        AuditLog.objects.create(tenant=self.t1, action="call.started", correlation_id="cid-9")
        data = self.client1.get(reverse("logs-activity"), {"correlation_id": "cid-9"}).json()
        self.assertEqual(data["count"], 1)


class AuditCorrelationTests(TestCase):
    def test_audit_log_stamps_the_ambient_correlation_id(self):
        from tenants import audit
        from utils.correlation import set_correlation_id

        tenant = make_tenant("audit-cid")
        set_correlation_id("cid-ambient")
        try:
            audit.log("thing.done", tenant=tenant)
        finally:
            set_correlation_id("")
        self.assertEqual(AuditLog.objects.get(action="thing.done").correlation_id, "cid-ambient")


class CallTimelineTests(TestCase):
    def setUp(self):
        self.t1 = make_tenant("tl-a")
        self.t2 = make_tenant("tl-b")
        self.lead = make_lead(self.t1, 1)
        self.call = CallLog.objects.create(
            tenant=self.t1, lead=self.lead, provider="twilio", status="ended",
            direction="outbound", disposition="booked_appointment", duration_seconds=95,
            correlation_id="cid-tl", recording_status="verified",
            retell_call_id="twilio:CA123",
        )
        SystemLog.objects.create(tenant=self.t1, level="ERROR", logger_name="voice.relay",
                                 message="relay hiccup", correlation_id="cid-tl",
                                 traceback="SECRET-TRACE")
        AuditLog.objects.create(tenant=self.t1, action="appointment.book",
                                correlation_id="cid-tl")

    def _url(self, pk=None):
        return reverse("logs-call-timeline", args=[pk or self.call.id])

    def test_assembles_events_across_sources(self):
        data = auth_client(self.t1.owner).get(self._url()).json()
        sources = {e["source"] for e in data["events"]}
        self.assertIn("call", sources)
        self.assertIn("system_log", sources)
        self.assertIn("audit", sources)
        self.assertIn("recording", sources)
        self.assertEqual(data["correlation_id"], "cid-tl")

    def test_events_are_oldest_first_and_deterministic(self):
        data = auth_client(self.t1.owner).get(self._url()).json()
        ats = [e["at"] for e in data["events"]]
        self.assertEqual(ats, sorted(ats))

    def test_a_tenant_user_never_sees_a_traceback(self):
        body = auth_client(self.t1.owner).get(self._url()).content.decode()
        self.assertNotIn("SECRET-TRACE", body)

    def test_staff_sees_the_traceback(self):
        body = auth_client(make_staff("tl-staff")).get(
            self._url(), {"scope": "all"}).content.decode()
        self.assertIn("SECRET-TRACE", body)

    def test_dead_letters_are_staff_only_but_failure_is_still_signalled(self):
        from crm.models import DeadLetter

        DeadLetter.objects.create(tenant=self.t1, task_name="crm.tasks.send_sms_task",
                                  error_code="ConnectionError", correlation_id="cid-tl")
        tenant_body = auth_client(self.t1.owner).get(self._url()).content.decode()
        self.assertIn("A background task failed", tenant_body)
        self.assertNotIn("send_sms_task", tenant_body)   # task name withheld

        staff_body = auth_client(make_staff("tl-staff2")).get(
            self._url(), {"scope": "all"}).content.decode()
        self.assertIn("send_sms_task", staff_body)

    def test_cross_tenant_is_404_not_403(self):
        """A 403 would confirm the call exists, which is itself a disclosure."""
        other = auth_client(self.t2.owner)
        self.assertEqual(other.get(self._url()).status_code, 404)

    def test_missing_call_is_404(self):
        self.assertEqual(auth_client(self.t1.owner).get(self._url(999999)).status_code, 404)


class EntityFilterTests(TestCase):
    """Phase 3 remediation S13 — P3-06 names lead and call as filters.

    On AuditLog neither is a column: both are encoded as (target_type, target_id). The
    dashboard had no control for either, and the API had no param, so "filter by lead" was
    unreachable however you approached it.
    """

    def setUp(self):
        self.staff = make_staff("entity-staff")
        self.client_ = auth_client(self.staff)
        self.tenant = make_tenant("entity")
        self.lead = make_lead(self.tenant, 1)
        self.other_lead = make_lead(self.tenant, 2)
        self.call = make_call(self.tenant, self.lead)
        self.other_call = make_call(self.tenant, self.other_lead)

        from tenants.models import AuditLog

        AuditLog.objects.create(tenant=self.tenant, actor=self.staff, action="lead.update",
                                target_type="lead", target_id=str(self.lead.id))
        AuditLog.objects.create(tenant=self.tenant, actor=self.staff, action="lead.update",
                                target_type="lead", target_id=str(self.other_lead.id))
        AuditLog.objects.create(tenant=self.tenant, actor=self.staff, action="call.start",
                                target_type="call", target_id=str(self.call.id))

    def _activity(self, **params):
        params.setdefault("scope", "all")
        return self.client_.get(reverse("logs-activity"), params).json()

    def _calls(self, **params):
        params.setdefault("scope", "all")
        return self.client_.get(reverse("logs-calls"), params).json()

    def test_activity_filters_by_lead(self):
        data = self._activity(lead_id=self.lead.id)
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["results"][0]["target_id"], str(self.lead.id))

    def test_activity_filters_by_call(self):
        data = self._activity(call_id=self.call.id)
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["results"][0]["action"], "call.start")

    def test_a_lead_id_does_not_match_a_call_row_with_the_same_number(self):
        """The target_type half matters — ids collide across tables constantly."""
        rows = self._activity(lead_id=self.call.id)["results"]
        self.assertTrue(all(r["target_type"] == "lead" for r in rows))

    def test_calls_filter_by_call_id(self):
        data = self._calls(call_id=self.call.id)
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["results"][0]["id"], self.call.id)

    def test_calls_filter_by_lead_id(self):
        data = self._calls(lead_id=self.lead.id)
        self.assertEqual(data["count"], 1)

    def test_activity_filters_by_actor(self):
        self.assertGreater(self._activity(actor=self.staff.email)["count"], 0)
        self.assertEqual(self._activity(actor="nobody@example.test")["count"], 0)

    def test_a_non_numeric_id_returns_nothing_rather_than_everything(self):
        """Fail closed: a malformed filter must not silently widen the result set."""
        self.assertEqual(self._activity(lead_id="abc")["count"], 0)
        self.assertEqual(self._calls(call_id="abc")["count"], 0)

    def test_entity_filters_still_respect_tenant_scoping(self):
        """Filters run after _scope(), so they can only narrow — never cross tenants."""
        other = make_tenant("entity-other")
        other_lead = make_lead(other, 1)
        client = auth_client(other.owner)
        self.assertEqual(
            client.get(reverse("logs-calls"), {"lead_id": self.lead.id}).json()["count"], 0)
        self.assertEqual(
            client.get(reverse("logs-calls"), {"lead_id": other_lead.id}).json()["count"], 0)


class LogExportTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("exp")
        self.client_ = auth_client(self.tenant.owner)
        SystemLog.objects.create(
            tenant=self.tenant, level="ERROR", logger_name="api.views",
            message="failed calling +15550101234 for ada@example.test",
            traceback="Traceback: SECRET", correlation_id="cid-x")

    def _body(self, resp):
        return b"".join(resp.streaming_content).decode()

    def test_export_is_csv_with_the_expected_header(self):
        resp = self.client_.get(reverse("logs-export"), {"table": "system"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "text/csv")
        self.assertIn("attachment;", resp["Content-Disposition"])
        self.assertIn("correlation_id", self._body(resp).splitlines()[0])

    def test_export_redacts_pii(self):
        body = self._body(self.client_.get(reverse("logs-export"), {"table": "system"}))
        self.assertNotIn("+15550101234", body)
        self.assertNotIn("ada@example.test", body)

    def test_export_never_includes_a_traceback_column_even_for_staff(self):
        """A file leaves the audited perimeter; a traceback on screen does not."""
        staff_client = auth_client(make_staff("exp-staff"))
        body = self._body(staff_client.get(reverse("logs-export"),
                                           {"table": "system", "scope": "all"}))
        self.assertNotIn("traceback", body.splitlines()[0].lower())
        self.assertNotIn("SECRET", body)

    def test_export_writes_an_audit_row(self):
        self.client_.get(reverse("logs-export"), {"table": "system"})
        self.assertTrue(AuditLog.objects.filter(action="platform.log_export").exists())

    def test_export_respects_filters(self):
        SystemLog.objects.create(tenant=self.tenant, level="INFO", logger_name="x",
                                 message="quiet")
        body = self._body(self.client_.get(reverse("logs-export"),
                                           {"table": "system", "level": "INFO"}))
        self.assertIn("quiet", body)
        self.assertNotIn("api.views", body)

    def test_unknown_table_is_rejected(self):
        self.assertEqual(
            self.client_.get(reverse("logs-export"), {"table": "secrets"}).status_code, 400)

    def test_all_three_tables_export(self):
        for table in ("system", "activity", "calls"):
            resp = self.client_.get(reverse("logs-export"), {"table": table})
            self.assertEqual(resp.status_code, 200, table)

    def test_truncation_is_signalled_by_header_not_by_a_sentinel_row(self):
        """A trailing marker row would corrupt the file for every parser downstream."""
        from api import log_views

        original = log_views.LOG_EXPORT_MAX_ROWS
        log_views.LOG_EXPORT_MAX_ROWS = 0
        try:
            resp = self.client_.get(reverse("logs-export"), {"table": "system"})
            body = self._body(resp)
        finally:
            log_views.LOG_EXPORT_MAX_ROWS = original
        self.assertEqual(resp["X-Export-Truncated"], "1")
        self.assertEqual(len(body.strip().splitlines()), 1)   # header only, no marker row


class NonStaffCannotSeeOtherTenantsTests(TestCase):
    def test_scope_all_is_ignored_for_a_non_staff_user(self):
        t1, t2 = make_tenant("sc-a"), make_tenant("sc-b")
        SystemLog.objects.create(tenant=t2, level="ERROR", logger_name="x", message="theirs")
        data = auth_client(t1.owner).get(reverse("logs-system"), {"scope": "all"}).json()
        self.assertEqual(data["count"], 0)

    def test_a_user_with_no_tenant_sees_nothing(self):
        SystemLog.objects.create(tenant=make_tenant("sc-c"), level="ERROR",
                                 logger_name="x", message="theirs")
        data = auth_client(make_user("orphan")).get(reverse("logs-system")).json()
        self.assertEqual(data["count"], 0)
