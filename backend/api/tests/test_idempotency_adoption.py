"""
Phase 3, P3-01 — completing shared-idempotency adoption.

Covers the two operations that were never migrated onto the ledger (`calendar:create`,
`usage:record`), the consolidation of the three former Calendar create paths onto
`google_calendar.ensure_event`, and the acceptance criterion that every protected operation
type is visible in the audit trail.
"""
from datetime import timedelta
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from api.tests.factories import make_appointment, make_lead, make_tenant
from crm.models import IdempotencyRecord, IdempotencyStatus
from crm.services import google_calendar
from tenants import flags
from tenants.models import UsageRecord


def _linked(account, appointment, event_id="gev-1", meet="https://meet.example/x"):
    """Stand-in for the real Google insert: writes the ids the way the real one does."""
    appointment.google_event_id = event_id
    appointment.meet_link = meet
    appointment.save(update_fields=["google_event_id", "meet_link"])
    return meet


class CalendarEnsureEventTests(TestCase):
    def setUp(self):
        flags.clear_cache()
        self.addCleanup(flags.clear_cache)
        self.tenant = make_tenant("cal-idem")
        self.lead = make_lead(self.tenant, 1)
        self.appt = make_appointment(self.tenant, self.lead)

    def _ensure(self, **over):
        cfg = {"account_for_tenant": mock.DEFAULT, "_insert_meet_event": mock.DEFAULT}
        cfg.update(over)
        return cfg

    def test_first_call_creates_the_event_and_writes_a_ledger_row(self):
        with mock.patch.object(google_calendar, "account_for_tenant", return_value=object()), \
             mock.patch.object(google_calendar, "_insert_meet_event", side_effect=_linked) as ins:
            res = google_calendar.ensure_event(self.appt)

        self.assertTrue(res["created"])
        self.assertEqual(res["google_event_id"], "gev-1")
        ins.assert_called_once()

        rec = IdempotencyRecord.objects.get(operation="calendar:create")
        self.assertEqual(rec.status, IdempotencyStatus.SUCCEEDED)
        self.assertEqual(rec.idempotency_key, f"t{self.tenant.id}:a{self.appt.pk}")
        self.assertEqual(rec.result_type, "appointment")
        self.assertEqual(rec.result_id, str(self.appt.pk))
        # The Google event id lives in the payload, not result_id (max_length=40).
        self.assertEqual(rec.response_payload["google_event_id"], "gev-1")

    def test_duplicate_replays_without_calling_google_again(self):
        with mock.patch.object(google_calendar, "account_for_tenant", return_value=object()), \
             mock.patch.object(google_calendar, "_insert_meet_event", side_effect=_linked) as ins:
            google_calendar.ensure_event(self.appt)
            # A fresh instance, as a redelivered task would have.
            again = type(self.appt).objects.get(pk=self.appt.pk)
            again.google_event_id = ""          # simulate a stale in-memory copy
            res = google_calendar.ensure_event(again)

        self.assertTrue(res["replayed"])
        self.assertFalse(res["created"])
        self.assertEqual(ins.call_count, 1)
        # The replay branch must hand back the meet link so a duplicate confirmation
        # message still renders one.
        self.assertEqual(res["meet_link"], "https://meet.example/x")

    def test_in_progress_duplicate_does_not_execute(self):
        IdempotencyRecord.objects.create(
            tenant=self.tenant, operation="calendar:create",
            idempotency_key=f"t{self.tenant.id}:a{self.appt.pk}",
            status=IdempotencyStatus.PROCESSING,
            locked_until=timezone.now() + timedelta(seconds=120),
            expires_at=timezone.now() + timedelta(days=7),
        )
        with mock.patch.object(google_calendar, "account_for_tenant", return_value=object()), \
             mock.patch.object(google_calendar, "_insert_meet_event", side_effect=_linked) as ins:
            res = google_calendar.ensure_event(self.appt)

        self.assertEqual(res["skipped"], "in_progress")
        ins.assert_not_called()

    def test_identity_conflict_never_creates(self):
        IdempotencyRecord.objects.create(
            tenant=self.tenant, operation="calendar:create",
            idempotency_key=f"t{self.tenant.id}:a{self.appt.pk}",
            request_hash="a-different-identity", status=IdempotencyStatus.SUCCEEDED,
            expires_at=timezone.now() + timedelta(days=7),
        )
        with mock.patch.object(google_calendar, "account_for_tenant", return_value=object()), \
             mock.patch.object(google_calendar, "_insert_meet_event", side_effect=_linked) as ins:
            res = google_calendar.ensure_event(self.appt)

        self.assertTrue(res["conflict"])
        ins.assert_not_called()

    def test_ambiguous_failure_leaves_the_record_processing(self):
        """A network/5xx failure may have reached Google — marking it retryable could
        produce a second Calendar event. It must stay PROCESSING for the reconcile sweep."""
        with mock.patch.object(google_calendar, "account_for_tenant", return_value=object()), \
             mock.patch.object(google_calendar, "_insert_meet_event",
                               side_effect=TimeoutError("connection reset")):
            res = google_calendar.ensure_event(self.appt)

        self.assertFalse(res["created"])
        rec = IdempotencyRecord.objects.get(operation="calendar:create")
        self.assertEqual(rec.status, IdempotencyStatus.PROCESSING)

    def test_clean_failure_is_marked_retryable(self):
        with mock.patch.object(google_calendar, "account_for_tenant", return_value=object()), \
             mock.patch.object(google_calendar, "_insert_meet_event",
                               side_effect=google_calendar.GoogleNotConfigured("no creds")):
            google_calendar.ensure_event(self.appt)

        rec = IdempotencyRecord.objects.get(operation="calendar:create")
        self.assertEqual(rec.status, IdempotencyStatus.FAILED_RETRYABLE)

    def test_pre_checks_write_no_ledger_row(self):
        """Skips must be cheap — no ledger row for work we were never going to do."""
        # Distinct start times: uniq_booked_slot_per_tenant_event forbids two appointments
        # sharing (tenant, event_type, start_time).
        base = timezone.now() + timedelta(days=3)
        already = make_appointment(self.tenant, self.lead, start_time=base,
                                   google_event_id="gev-existing")
        self.assertEqual(google_calendar.ensure_event(already)["skipped"], "already_linked")

        test_appt = make_appointment(self.tenant, self.lead,
                                     start_time=base + timedelta(hours=1), is_test=True)
        self.assertEqual(google_calendar.ensure_event(test_appt)["skipped"], "test_appointment")

        with mock.patch.object(google_calendar, "account_for_tenant", return_value=None):
            self.assertEqual(google_calendar.ensure_event(self.appt)["skipped"], "no_google_account")

        self.assertFalse(IdempotencyRecord.objects.filter(operation="calendar:create").exists())


class CalendarKillSwitchTests(TestCase):
    """The `calendar_writes` emergency stop must hold on ALL THREE former create paths.

    Before P3-01 only crm/tasks.notify_booking_task checked the flag; the two reconcilers
    did not, so flipping the stop still let them push events within 15 minutes. These two
    reconciler assertions FAIL against the pre-P3-01 code.
    """

    def setUp(self):
        flags.clear_cache()
        self.addCleanup(flags.clear_cache)
        self.tenant = make_tenant("cal-kill")
        self.lead = make_lead(self.tenant, 1)
        flags.set_flag("calendar_writes", False)
        flags.clear_cache()

    def _appt(self):
        return make_appointment(self.tenant, self.lead,
                                start_time=timezone.now() + timedelta(days=2),
                                status="booked")

    def test_flag_off_blocks_ensure_event_directly(self):
        with mock.patch.object(google_calendar, "account_for_tenant", return_value=object()), \
             mock.patch.object(google_calendar, "_insert_meet_event", side_effect=_linked) as ins:
            res = google_calendar.ensure_event(self._appt())
        self.assertEqual(res["skipped"], "flag_disabled")
        ins.assert_not_called()
        self.assertFalse(IdempotencyRecord.objects.filter(operation="calendar:create").exists())

    def test_flag_off_blocks_the_reconciliation_backfill(self):
        from crm.services import reconciliation

        self._appt()
        with mock.patch.object(google_calendar, "account_for_tenant", return_value=object()), \
             mock.patch.object(google_calendar, "_insert_meet_event", side_effect=_linked) as ins:
            created = reconciliation.backfill_calendar_events()
        self.assertEqual(created, 0)
        ins.assert_not_called()

    def test_flag_off_blocks_the_scheduler_reconcile(self):
        from crm.services import scheduler

        appt = self._appt()
        # The scheduler sweep only considers appointments past a settle delay.
        type(appt).objects.filter(pk=appt.pk).update(
            created_at=timezone.now() - timedelta(hours=2))
        with mock.patch.object(google_calendar, "account_for_tenant", return_value=object()), \
             mock.patch.object(google_calendar, "_insert_meet_event", side_effect=_linked) as ins:
            fixed = scheduler._reconcile_calendar(timezone.now())
        self.assertEqual(fixed, 0)
        ins.assert_not_called()


class UsageLedgerTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("usage-idem")

    def test_keyed_write_is_ledgered(self):
        from tenants import usage

        usage.record(self.tenant, "call", 1, external_ref="call:42")
        rec = IdempotencyRecord.objects.get(operation="usage:record")
        self.assertEqual(rec.idempotency_key, f"t{self.tenant.id}:call:call:42")
        self.assertEqual(rec.result_type, "usage_record")
        self.assertEqual(UsageRecord.objects.filter(kind="call").count(), 1)

    def test_refless_write_is_not_ledgered(self):
        """Accumulating kinds have no natural key — a ledger row per turn would be noise."""
        from tenants import usage

        usage.record(self.tenant, "llm_tokens", 900)
        usage.record(self.tenant, "llm_tokens", 400)
        self.assertFalse(IdempotencyRecord.objects.filter(operation="usage:record").exists())
        self.assertEqual(UsageRecord.objects.filter(kind="llm_tokens").count(), 2)

    def test_duplicate_keyed_write_meters_once(self):
        from tenants import usage

        usage.record(self.tenant, "call_minutes", 3.5, external_ref="call_minutes:7")
        usage.record(self.tenant, "call_minutes", 3.5, external_ref="call_minutes:7")
        self.assertEqual(UsageRecord.objects.filter(kind="call_minutes").count(), 1)

    def test_same_ref_different_quantity_logs_a_conflict_and_does_not_double_count(self):
        from tenants import usage

        usage.record(self.tenant, "call_minutes", 3.5, external_ref="call_minutes:7")
        with self.assertLogs("tenants.usage", level="ERROR") as cm:
            usage.record(self.tenant, "call_minutes", 9.9, external_ref="call_minutes:7")
        self.assertTrue(any("conflict" in line for line in cm.output))
        self.assertEqual(UsageRecord.objects.filter(kind="call_minutes").count(), 1)
        self.assertEqual(UsageRecord.objects.get(kind="call_minutes").quantity, 3.5)

    def test_metering_never_raises(self):
        """Best-effort by contract — a broken ledger must not break a call."""
        from crm.services import idempotency
        from tenants import usage

        with mock.patch.object(idempotency, "acquire", side_effect=RuntimeError("db down")):
            usage.record(self.tenant, "call", 1, external_ref="call:99")  # must not raise

    def test_failed_write_releases_the_claim_instead_of_stranding_it(self):
        """A failed UsageRecord write must not leave the claim PROCESSING.

        Without the release, every duplicate inside the 30s lease sees in_progress and meters
        nothing, and the row only clears when the hourly abandon sweep gets to it.
        """
        from tenants import usage

        with mock.patch.object(UsageRecord.objects, "get_or_create",
                               side_effect=RuntimeError("write failed")):
            with self.assertLogs("tenants.usage", level="ERROR"):
                usage.record(self.tenant, "call", 1, external_ref="call:77")  # must not raise

        rec = IdempotencyRecord.objects.get(operation="usage:record")
        self.assertEqual(rec.status, IdempotencyStatus.FAILED_RETRYABLE)
        self.assertEqual(rec.error_code, "USAGE_WRITE_FAILED")
        self.assertIsNone(rec.locked_until)
        self.assertEqual(UsageRecord.objects.count(), 0)

        # FAILED_RETRYABLE permits controlled re-entry: the retry meters for real.
        usage.record(self.tenant, "call", 1, external_ref="call:77")
        rec.refresh_from_db()
        self.assertEqual(rec.status, IdempotencyStatus.SUCCEEDED)
        self.assertEqual(UsageRecord.objects.filter(external_ref="call:77").count(), 1)


class LedgerViewerApiTests(TestCase):
    """The staff surface behind /ops/idempotency."""

    def setUp(self):
        from django.urls import reverse

        from api.tests.factories import auth_client, make_staff

        self.url = reverse("admin-idempotency")
        self.tenant = make_tenant("ledger-api")
        self.client_ = auth_client(make_staff("ledger-staff"))
        from crm.services import idempotency

        self.acq = idempotency.acquire("calendar:create", "t1:a1", tenant=self.tenant)
        idempotency.mark_succeeded(self.acq.record,
                                   payload={"google_event_id": "gev-1", "meet_link": "https://m/x"},
                                   result_type="appointment", result_id=1)
        idempotency.acquire("usage:record", "t1:call:call:1", tenant=self.tenant)

    def test_list_returns_rows_and_the_canonical_operation_list(self):
        data = self.client_.get(self.url).json()
        self.assertEqual(data["count"], 2)
        # Pinned to the same canonical set the ledger itself is asserted against, rather than
        # a bare count — that way a new protected operation cannot be added to one list and
        # forgotten in the other.
        self.assertEqual(set(data["protected_operations"]), ProtectedOperationsTests.EXPECTED)
        self.assertIn("calendar:create", data["facets"]["operations"])

    def test_list_withholds_the_stored_payload(self):
        """A meet link / booking detail must not ride along in a list response."""
        body = self.client_.get(self.url).content.decode()
        self.assertNotIn("gev-1", body)
        self.assertNotIn("response_payload", body)

    def test_detail_returns_the_stored_payload(self):
        from django.urls import reverse

        url = reverse("admin-idempotency-detail", args=[self.acq.record.id])
        data = self.client_.get(url).json()
        self.assertEqual(data["response_payload"]["google_event_id"], "gev-1")

    def test_filters_narrow(self):
        self.assertEqual(self.client_.get(self.url, {"operation": "usage:record"}).json()["count"], 1)
        self.assertEqual(self.client_.get(self.url, {"status": "SUCCEEDED"}).json()["count"], 1)
        self.assertEqual(self.client_.get(self.url, {"key": "call:1"}).json()["count"], 1)

    def test_bad_date_is_ignored_not_a_500(self):
        self.assertEqual(self.client_.get(self.url, {"from": "nonsense"}).status_code, 200)

    def test_non_staff_is_forbidden(self):
        from api.tests.factories import auth_client, make_user

        self.assertEqual(auth_client(make_user("led-pleb")).get(self.url).status_code, 403)


class ProtectedOperationsTests(TestCase):
    """The P3-01 acceptance criterion, expressed literally.

    P3-01 specified six; P4-08 added `extract:call` for seven. The count is deliberately not
    in the name — the point of the test is that the ledger's canonical list and the
    operations that actually reach it never drift apart, so adding a protected operation is
    meant to fail here until every list is updated (this set, `admin_views` and the frontend
    OP_LABEL, whose own suite guards it).
    """

    EXPECTED = {"call:start", "webhook:retell", "fn:book",
                "recording:store", "calendar:create", "usage:record", "extract:call"}

    def test_every_protected_operation_type_reaches_the_ledger(self):
        from crm.services import idempotency

        tenant = make_tenant("six-ops")
        lead = make_lead(tenant, 1)
        appt = make_appointment(tenant, lead)

        # The four that already used the ledger, driven through the service directly —
        # their call sites are covered by their own suites.
        for op, key in (("call:start", f"t{tenant.id}:l{lead.id}:a0"),
                        ("webhook:retell", "call-abc:call_analyzed"),
                        ("fn:book", f"t{tenant.id}:l{lead.id}:general:2026-01-01T10:00"),
                        ("recording:store", "cl1")):
            idempotency.acquire(op, key, tenant=tenant)

        # The two this slice added, through their real entry points.
        with mock.patch.object(google_calendar, "account_for_tenant", return_value=object()), \
             mock.patch.object(google_calendar, "_insert_meet_event", side_effect=_linked):
            google_calendar.ensure_event(appt)

        from tenants import usage

        usage.record(tenant, "call", 1, external_ref=f"call:{lead.id}")

        # P4-08's `extract:call`, through its real task. The transcript is under the 80-char
        # floor so _call_llm returns {} without an API key — the ledger claim still has to
        # happen, which is the whole point: the claim precedes the work, not the result.
        from crm.models import CallLog
        from intelligence.tasks import extract_call_intelligence_task

        call = CallLog.objects.create(tenant=tenant, lead=lead, transcript="hi")
        extract_call_intelligence_task(call.id)

        self.assertEqual(
            set(IdempotencyRecord.objects.values_list("operation", flat=True)),
            self.EXPECTED,
        )
