"""
Function-endpoint hardening tests (Phase 1G).

1. fn_appointment_booking is replay-safe: Retell retries a timed-out custom function
   (and an LLM can call its confirmation step twice), and each replay used to re-fire
   the confirmation SMS + email. A replay must return the original result and dispatch
   nothing new — while a retry after a FAILED send must still go through (the same
   exclude(status="failed") semantics as send_sms_task's own dedup window).

2. _resolve_lead(create=True) is fail-closed on tenant: a mid-call lead create that
   cannot resolve a deterministic tenant (tenant_id stamped in the call metadata, or a
   TenantPhoneNumber match on the call's numbers) must refuse via the callers' existing
   controlled recovery path — never write a tenant=NULL orphan invisible to every
   tenant-scoped view, consent gate, and workflow.

Run with:  python manage.py test api.tests.test_fn_hardening
"""
from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from api.tests.test_isolation import _make_tenant
from crm.models import Appointment, CallLog, EventType, Lead, Message
from tenants.models import TenantPhoneNumber

# Same override pattern as test_function_endpoints: the spread keeps the other RETELL
# keys api.auth reads, and Django's test runner forces DEBUG=False so an unset token
# would fail closed.
_FN_TOKEN = "test-fn-token"
_RETELL_OVERRIDE = {**settings.RETELL, "FUNCTION_TOKEN": _FN_TOKEN}


@override_settings(RETELL=_RETELL_OVERRIDE)
class FnAppointmentBookingReplayTests(TestCase):
    """A replayed confirmation call must not double-send SMS/email (Phase 1G)."""

    def setUp(self):
        self.tenant, self.user = _make_tenant("fnidem")
        self.lead = Lead.objects.create(
            tenant=self.tenant, phone="+12025550171", first_name="Idem",
            email="idem@example.com",
            voice_consent=True, sms_consent=True, email_consent=True,
        )
        self.appt = Appointment.objects.create(
            tenant=self.tenant, lead=self.lead,
            start_time=timezone.now() + timedelta(days=3),
            event_type=EventType.GENERAL, timezone="America/New_York",
        )
        self.client = APIClient()

    def _post(self):
        return self.client.post(
            reverse("fn-appointment-booking"),
            {"args": {"phone": self.lead.phone}},
            format="json", HTTP_AUTHORIZATION=f"Bearer {_FN_TOKEN}",
        )

    @staticmethod
    def _sent_sms(lead, *, kind, body, appointment=None):
        """Successful-carrier stand-in: records the Message row exactly like
        crm.services.twilio_sms.send_sms does on success, minus the network call."""
        return Message.objects.create(
            tenant=lead.tenant, lead=lead, appointment=appointment,
            channel=Message.Channel.SMS, kind=kind, destination=lead.phone,
            body=body, status="sent",
        )

    def _confirmations(self, channel):
        return Message.objects.filter(
            appointment=self.appt, kind=Message.Kind.CONFIRMATION, channel=channel,
        ).exclude(status="failed")

    def test_replay_sends_nothing_new_and_returns_original_result(self):
        with patch("crm.tasks.send_sms", side_effect=self._sent_sms), \
             self.captureOnCommitCallbacks(execute=True):
            first = self._post()
        self.assertEqual(first.status_code, 200)
        self.assertEqual(self._confirmations(Message.Channel.SMS).count(), 1)
        self.assertEqual(self._confirmations(Message.Channel.EMAIL).count(), 1)

        # Replay. _SMS_DEDUP_WINDOW_MINUTES is forced to 0 so send_sms_task's own
        # 10-minute window cannot mask a missing endpoint-level guard — an LLM's
        # duplicate confirmation call can arrive later than any task-level window.
        import crm.tasks as tasks_mod

        with patch("crm.tasks.send_sms", side_effect=self._sent_sms), \
             patch.object(tasks_mod, "_SMS_DEDUP_WINDOW_MINUTES", 0), \
             self.captureOnCommitCallbacks(execute=True):
            replay = self._post()
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json(), first.json())  # the original result, verbatim
        self.assertEqual(self._confirmations(Message.Channel.SMS).count(), 1)
        self.assertEqual(self._confirmations(Message.Channel.EMAIL).count(), 1)
        # No extra rows of any status either — the dispatch was skipped, not re-failed.
        self.assertEqual(Message.objects.filter(appointment=self.appt).count(), 2)

    def test_retry_after_failed_send_still_goes_through(self):
        """A confirmation whose sends ALL failed must not satisfy the replay guard —
        retry-after-failure keeps working (same semantics as send_sms_task's dedup)."""
        # No SMS provider is configured in tests, so the real transport records a
        # failed Message; strip the email so that leg is consent-skipped entirely.
        self.lead.email = ""
        self.lead.save(update_fields=["email"])
        with self.captureOnCommitCallbacks(execute=True):
            first = self._post()
        self.assertEqual(first.status_code, 200)
        self.assertEqual(
            Message.objects.filter(appointment=self.appt, status="failed").count(), 1)
        self.assertFalse(self._confirmations(Message.Channel.SMS).exists())

        # Carrier healthy again → the retry dispatches and the SMS goes out.
        with patch("crm.tasks.send_sms", side_effect=self._sent_sms), \
             self.captureOnCommitCallbacks(execute=True):
            retry = self._post()
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(self._confirmations(Message.Channel.SMS).count(), 1)

    def test_replay_still_marks_lead_booked(self):
        """The idempotent status write is preserved on both the first call and replays."""
        with patch("crm.tasks.send_sms", side_effect=self._sent_sms), \
             self.captureOnCommitCallbacks(execute=True):
            self._post()
            self._post()
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, "booked")

    def test_no_appointment_still_responds_controlled(self):
        """Behavior preserved: a confirmation call with no appointment on file is a
        harmless 200, and creates no messages."""
        self.appt.delete()
        with self.captureOnCommitCallbacks(execute=True):
            resp = self._post()
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Message.objects.exists())


@override_settings(RETELL=_RETELL_OVERRIDE)
class ResolveLeadFailClosedTenantTests(TestCase):
    """_resolve_lead(create=True) must never write a tenant=NULL lead (Phase 1G)."""

    def setUp(self):
        self.tenant, self.user = _make_tenant("fnfc")
        self.client = APIClient()

    def _post(self, route, body):
        return self.client.post(reverse(route), body, format="json",
                                HTTP_AUTHORIZATION=f"Bearer {_FN_TOKEN}")

    def test_book_appointment_without_tenant_refuses_not_orphan(self):
        before = Lead.objects.count()
        resp = self._post("fn-book-appointment", {
            "args": {"phone": "+12025550188", "name": "Or Phan",
                     "date": "2030-01-15", "time": "10:00"},
        })
        # Controlled in-call recovery (agent-speakable), not a 5xx and not an orphan.
        self.assertEqual(resp.status_code, 200)
        self.assertIn("response", resp.json())
        self.assertEqual(Lead.objects.count(), before)
        self.assertFalse(Lead.objects.filter(tenant__isnull=True).exists())
        self.assertFalse(Appointment.objects.exists())

    def test_send_notification_without_tenant_creates_nothing(self):
        before_leads = Lead.objects.count()
        before_calls = CallLog.objects.count()
        resp = self._post("fn-send-notification", {
            "args": {"phone": "+12025550189", "chat": "transcript text"},
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Lead.objects.count(), before_leads)
        self.assertEqual(CallLog.objects.count(), before_calls)
        self.assertFalse(Lead.objects.filter(tenant__isnull=True).exists())

    def test_metadata_tenant_id_resolves_and_stamps_tenant(self):
        """The tenant_id our own dialer stamps into call metadata is the authoritative
        source — creation proceeds and the lead lands in that tenant."""
        resp = self._post("fn-send-notification", {
            "call": {"metadata": {"tenant_id": str(self.tenant.id)}},
            "args": {"phone": "+12025550190", "name": "Meta Data", "chat": "hello"},
        })
        self.assertEqual(resp.status_code, 200)
        lead = Lead.objects.get(phone="+12025550190")
        self.assertEqual(lead.tenant_id, self.tenant.id)
        self.assertEqual(CallLog.objects.get(lead=lead).tenant_id, self.tenant.id)

    def test_mid_call_created_lead_does_not_self_grant_voice_consent(self):
        """Phase 3 (defect V3). This assertion was previously inverted — it asserted
        `voice_consent is True` with the comment "live-on-a-call consent preserved", which
        pinned the bug in place.

        Being live on an inbound call is NOT consent to be dialled later. voice_consent is
        the exact gate can_call() reads and the retry sweep dials on, so self-granting it
        authorized a lead the agent invented mid-call for future outbound marketing. The
        sibling path (voice/tools.py get_lead) was already fixed this way.
        """
        resp = self._post("fn-send-notification", {
            "call": {"metadata": {"tenant_id": str(self.tenant.id)}},
            "args": {"phone": "+12025550193", "name": "No Consent", "chat": "hello"},
        })
        self.assertEqual(resp.status_code, 200)
        lead = Lead.objects.get(phone="+12025550193")
        self.assertFalse(lead.voice_consent)

        # …and the outbound gate actually refuses it, which is the behaviour that matters.
        from crm.utils.consent import can_call

        allowed, reason = can_call(lead)
        self.assertFalse(allowed)
        self.assertIn("consent", reason)

    def test_mid_call_create_writes_a_consent_audit_row(self):
        """"We never had consent" must be provable, not inferred from a blank column."""
        from crm.models import Consent

        self._post("fn-send-notification", {
            "call": {"metadata": {"tenant_id": str(self.tenant.id)}},
            "args": {"phone": "+12025550194", "chat": "hello"},
        })
        lead = Lead.objects.get(phone="+12025550194")
        row = Consent.objects.get(lead=lead, channel=Consent.Channel.VOICE)
        self.assertEqual(row.source, "mid-call-create")

    def test_inbound_to_number_resolves_tenant_via_phone_number_table(self):
        TenantPhoneNumber.objects.create(tenant=self.tenant, e164="+12025550100")
        resp = self._post("fn-send-notification", {
            "call": {"to_number": "+12025550100", "from_number": "+12025550191"},
            "args": {"phone": "+12025550191", "chat": "inbound hi"},
        })
        self.assertEqual(resp.status_code, 200)
        lead = Lead.objects.get(phone="+12025550191")
        self.assertEqual(lead.tenant_id, self.tenant.id)

    def test_outbound_from_number_resolves_tenant(self):
        TenantPhoneNumber.objects.create(tenant=self.tenant, e164="+12025550101")
        resp = self._post("fn-send-notification", {
            "call": {"to_number": "+12025550192", "from_number": "+12025550101"},
            "args": {"phone": "+12025550192", "chat": "outbound hi"},
        })
        self.assertEqual(resp.status_code, 200)
        lead = Lead.objects.get(phone="+12025550192")
        self.assertEqual(lead.tenant_id, self.tenant.id)

    def test_garbage_tenant_id_does_not_500_and_refuses(self):
        """tenant_id is LLM-adjacent input — "abc" must degrade to refusal, not raise."""
        before = Lead.objects.count()
        resp = self._post("fn-send-notification", {
            "call": {"metadata": {"tenant_id": "abc"}},
            "args": {"phone": "+12025550193", "chat": "x"},
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Lead.objects.count(), before)

    def test_existing_lead_by_phone_still_resolves_without_tenant_metadata(self):
        """The fail-closed gate applies to CREATION and to lead_id — phone lookups of
        existing leads are unchanged, so live calls to known leads keep working. The
        number comes from the carrier, unlike the LLM-supplied lead_id."""
        lead = Lead.objects.create(tenant=self.tenant, phone="+12025550194",
                                   first_name="Exists", voice_consent=True)
        resp = self._post("fn-send-notification", {
            "args": {"phone": "+12025550194", "chat": "note"},
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Lead.objects.filter(phone="+12025550194").count(), 1)
        self.assertTrue(CallLog.objects.filter(lead=lead).exists())

    def test_lead_id_is_ignored_when_no_tenant_can_be_resolved(self):
        """S0-1: an unscoped id= lookup let a call with thin metadata reach any tenant's
        lead. Without a resolvable tenant the id must be ignored entirely — falling through
        to the phone path rather than resolving a stranger's row."""
        other, _ = _make_tenant("fnother")
        victim = Lead.objects.create(tenant=other, phone="+12025550197", first_name="Victim")
        resp = self._post("fn-send-notification", {
            "args": {"lead_id": victim.id, "chat": "note"},
        })
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(CallLog.objects.filter(lead=victim).exists())

    def test_mid_call_create_refuses_suppressed_number(self):
        """A purged/DNC number must not return as a clean lead just by calling in."""
        from crm.models import SuppressedNumber
        from crm.utils.dedupe import phone_hash

        SuppressedNumber.objects.create(
            tenant=self.tenant, phone_hash=phone_hash("+12025550196"), reason="purged",
        )
        before = Lead.objects.count()
        resp = self._post("fn-send-notification", {
            "call": {"metadata": {"tenant_id": str(self.tenant.id)}},
            "args": {"phone": "+12025550196", "chat": "hi again"},
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Lead.objects.count(), before)


@override_settings(RETELL=_RETELL_OVERRIDE)
class FnLogCallbackTenantScopingTests(TestCase):
    """S0-1: fn_log_callback was the one handler doing a raw, unscoped id= lookup and
    then WRITING to the row it found — a cross-tenant write reachable from a live call,
    since the LLM supplies lead_id."""

    def setUp(self):
        self.tenant_a, _ = _make_tenant("fncb-a")
        self.tenant_b, _ = _make_tenant("fncb-b")
        self.victim = Lead.objects.create(
            tenant=self.tenant_b, phone="+12025550210", first_name="Victim",
            status="new", next_action="",
        )
        self.client = APIClient()

    def _post(self, body):
        return self.client.post(reverse("fn-log-callback"), body, format="json",
                                HTTP_AUTHORIZATION=f"Bearer {_FN_TOKEN}")

    def test_cannot_touch_another_tenants_lead(self):
        resp = self._post({
            "call": {"metadata": {"tenant_id": str(self.tenant_a.id)}},
            "args": {"lead_id": self.victim.id, "callback_datetime": "2030-01-15T10:00:00",
                     "reason": "pwned"},
        })
        self.assertEqual(resp.status_code, 200)
        self.victim.refresh_from_db()
        self.assertEqual(self.victim.status, "new")
        self.assertEqual(self.victim.next_action, "")
        self.assertIsNone(self.victim.callback_datetime)

    def test_own_tenant_lead_is_updated(self):
        mine = Lead.objects.create(tenant=self.tenant_a, phone="+12025550211", status="new")
        resp = self._post({
            "call": {"metadata": {"tenant_id": str(self.tenant_a.id)}},
            "args": {"lead_id": mine.id, "callback_datetime": "2030-01-15T10:00:00",
                     "reason": "busy now"},
        })
        self.assertEqual(resp.status_code, 200)
        mine.refresh_from_db()
        self.assertEqual(mine.status, "callback")
        self.assertIn("busy now", mine.next_action)
        self.assertIsNotNone(mine.callback_datetime)

    def test_unparseable_datetime_does_not_500(self):
        """callback_datetime is LLM-supplied free text; it used to be assigned straight
        to the DateTimeField, raising mid-call."""
        mine = Lead.objects.create(tenant=self.tenant_a, phone="+12025550212", status="new")
        resp = self._post({
            "call": {"metadata": {"tenant_id": str(self.tenant_a.id)}},
            "args": {"lead_id": mine.id, "callback_datetime": "next tuesday-ish",
                     "reason": "vague"},
        })
        self.assertEqual(resp.status_code, 200)
        mine.refresh_from_db()
        self.assertEqual(mine.status, "callback")      # the rest of the update still lands
        self.assertIsNone(mine.callback_datetime)      # the unusable value is dropped

    def test_writes_audit_row(self):
        from tenants.models import AuditLog

        mine = Lead.objects.create(tenant=self.tenant_a, phone="+12025550213", status="new")
        self._post({
            "call": {"metadata": {"tenant_id": str(self.tenant_a.id)}},
            "args": {"lead_id": mine.id, "callback_datetime": "2030-01-15T10:00:00"},
        })
        self.assertTrue(AuditLog.objects.filter(
            action="lead.callback_logged", target_id=str(mine.id)).exists())
