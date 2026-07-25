"""
Regression scenario suite (Part P2.6) — one named test per automatable demonstration
scenario from the stakeholder acceptance document ("Required demonstration before
approval"), so doc compliance is provable in a single `manage.py test
api.tests.test_regression_scenarios` run.

Scenarios needing a live carrier or a live LLM (real-phone certification calls, live
barge-in audio) are out of scope here and tracked separately; everything below is
deterministic — no network, no OpenAI.

Deep coverage of each mechanism lives in test_pipeline.py / test_isolation.py; these
tests intentionally re-exercise the END-TO-END path the demo describes, not the unit.
"""
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from crm.models import Appointment, Lead
from crm.services import booking, scheduling
from crm.services.scheduling import EventType
from tenants.models import Tenant


def _tenant(slug):
    from django.contrib.auth.models import User

    user = User.objects.create_user(username=f"u_{slug}@t.com", email=f"{slug}@t.com",
                                    password="x")
    return Tenant.objects.create(owner=user, name=slug, slug=slug,
                                 status=Tenant.Status.TRIAL)


def _lead(tenant, n, phone=None):
    return Lead.objects.create(tenant=tenant, phone=phone or f"+1202555{n:04d}",
                               voice_consent=True, timezone="America/New_York")


def _session(tenant, lead, **over):
    from voice.state import Session

    base = dict(call_sid=f"scn-{lead.id}", lead_id=lead.id, tenant_id=tenant.id,
                phone=lead.phone, provider="telnyx", is_test=True)
    base.update(over)
    return Session(**base)


def _next_slot(tenant, **prefs):
    now = timezone.now()
    slots = scheduling.get_slots(EventType.GENERAL, "America/New_York", now,
                                 now + timedelta(days=14), limit=1, tenant=tenant, **prefs)
    assert slots, "expected an open slot"
    return slots[0]


class Scenario01DhakaCallerDualZoneTests(TestCase):
    """Demo #1: a Dhaka caller's chosen time is confirmed with the Eastern (business)
    equivalent spoken alongside their local time before booking."""

    def test_spoken_slot_carries_both_zones(self):
        from voice.tools import _check_availability, _update_scheduling_preferences

        tenant = _tenant("scn1")
        lead = _lead(tenant, 1)
        session = _session(tenant, lead)
        _update_scheduling_preferences(session, caller_timezone="Asia/Dhaka")

        slot = _next_slot(tenant)
        result = _check_availability(session, date=slot.strftime("%Y-%m-%d"),
                                     time=slot.strftime("%I:%M %p"))
        self.assertEqual(result.status, "success")
        self.assertIn("Eastern Time", result.user_message)          # business zone, by name
        self.assertIn("caller's local time", result.user_message)   # Dhaka equivalent


class Scenario02ExcludeThenRestoreMondayTests(TestCase):
    """Demo #2: 'not Monday' removes Mondays from every offer; changing their mind
    restores them — within the same call."""

    def test_exclusion_applies_then_clears(self):
        from voice.tools import (_clear_scheduling_preference, _preference_kwargs,
                                 _update_scheduling_preferences)

        tenant = _tenant("scn2")
        lead = _lead(tenant, 2)
        session = _session(tenant, lead)

        _update_scheduling_preferences(session, exclude_weekday="Monday")
        now = timezone.now()
        slots = scheduling.get_slots(EventType.GENERAL, "America/New_York", now,
                                     now + timedelta(days=21), limit=10, tenant=tenant,
                                     **_preference_kwargs(session))
        for s in slots:
            self.assertNotEqual(
                s.astimezone(scheduling._resolve_tz("America/New_York")).weekday(), 0)

        _clear_scheduling_preference(session, field="excluded_weekdays")
        # limit must be high enough to return every slot in the 21-day window, otherwise a run
        # that starts late in the week fills the cap on Tue-Fri and never reaches a Monday — a
        # date-relative flake. 21 days always contains 3 Mondays, so an ample cap makes this
        # deterministic regardless of what weekday the test happens to run on.
        slots = scheduling.get_slots(EventType.GENERAL, "America/New_York", now,
                                     now + timedelta(days=21), limit=1000, tenant=tenant,
                                     **_preference_kwargs(session))
        weekdays = {s.astimezone(scheduling._resolve_tz("America/New_York")).weekday()
                    for s in slots}
        self.assertIn(0, weekdays)  # Mondays offered again


class Scenario03NextFridayExactDateTests(TestCase):
    """Demo #3: 'next Friday' is never guessed — the injected calendar defines it as the
    SECOND matching row, and the prompt mandates an exact-date read-back."""

    def test_calendar_defines_next_weekday_and_mandates_readback(self):
        from voice.agent import _date_context

        block = _date_context(None, None)
        self.assertIn("SECOND matching row", block)
        self.assertIn("repeat the full date back", block.lower())
        # And a garbage/hallucinated date is rejected before any booking work:
        from crm.services.datetime_resolver import validate_date_string

        ok, reason = validate_date_string("not-a-real-date", tenant=None)
        self.assertFalse(ok)


class Scenario04TwoCallersOneSlotTests(TestCase):
    """Demo #4: two callers try to finalize the same slot; exactly one succeeds."""

    def test_second_finalize_loses(self):
        tenant = _tenant("scn4")
        lead_a, lead_b = _lead(tenant, 41), _lead(tenant, 42)
        slot = _next_slot(tenant)

        hold_a = booking.hold_appointment_slot(lead=lead_a, start=slot,
                                               event_type=EventType.GENERAL,
                                               tz="America/New_York")
        hold_b = booking.hold_appointment_slot(lead=lead_b, start=slot,
                                               event_type=EventType.GENERAL,
                                               tz="America/New_York")
        booking.finalize_appointment(hold_a, is_test=False)
        with self.assertRaises(scheduling.BookingError):
            booking.finalize_appointment(hold_b, is_test=False)
        self.assertEqual(Appointment.objects.filter(status="booked").count(), 1)


class Scenario05MidReadbackInterruptionTests(TestCase):
    """Demo #5: the caller interrupts DURING the meeting read-back with a correction —
    the unheard half of the old response is cancelled from history, and the corrected
    time's new hold replaces the old one (never two competing holds for one caller)."""

    def test_interrupt_then_corrected_hold_replaces_old(self):
        from crm.models import SlotHold, SlotHoldStatus
        from voice.agent import apply_interrupt
        from voice.tools import _hold_appointment_slot

        tenant = _tenant("scn5")
        lead = _lead(tenant, 51)
        session = _session(tenant, lead)

        # Agent held a slot and began the read-back…
        now = timezone.now()
        slots = scheduling.get_slots(EventType.GENERAL, "America/New_York", now,
                                     now + timedelta(days=14), limit=2, tenant=tenant)
        self.assertGreaterEqual(len(slots), 2)
        first, second = slots[0], slots[1]
        result = _hold_appointment_slot(session, date=first.strftime("%Y-%m-%d"),
                                        time=first.strftime("%I:%M %p"))
        self.assertEqual(result.status, "success")
        old_hold_id = session.slot_hold_id

        readback = "So that's confirmed for the first time we discussed — does that work?"
        session.messages = [{"role": "system", "content": "p"},
                            {"role": "user", "content": "ok"},
                            {"role": "assistant", "content": readback}]
        session.transcript = [("user", "ok"), ("assistant", readback)]

        # …the caller barges in mid-sentence with a correction.
        apply_interrupt(session, "So that's confirmed")
        self.assertEqual(session.messages[-1]["content"], "So that's confirmed")
        self.assertEqual(session.llm_meta["interruptions"], 1)

        # The corrected time is held — the OLD hold is cancelled, exactly one active hold.
        result = _hold_appointment_slot(session, date=second.strftime("%Y-%m-%d"),
                                        time=second.strftime("%I:%M %p"))
        self.assertEqual(result.status, "success")
        self.assertNotEqual(session.slot_hold_id, old_hold_id)
        self.assertEqual(SlotHold.objects.get(id=old_hold_id).status,
                         SlotHoldStatus.CANCELLED)
        self.assertEqual(SlotHold.objects.filter(lead=lead,
                                                 status=SlotHoldStatus.ACTIVE).count(), 1)


class Scenario08DuplicateWebhooksTests(TestCase):
    """Demo #8: duplicate recording and SMS webhooks do not create duplicate side
    effects."""

    def test_duplicate_recording_webhook_one_file(self):
        import tempfile
        from unittest.mock import MagicMock, patch

        from django.test import override_settings

        from crm.models import CallLog
        from voice.recording import store_recording

        tenant = _tenant("scn8a")
        lead = _lead(tenant, 81)
        call = CallLog.objects.create(tenant=tenant, lead=lead, call_type="qualify",
                                      status="ended")
        # Stream-compatible mock (Phase 2, 2D): store_recording now downloads via a context
        # manager + iter_content instead of buffering .content.
        resp = MagicMock(content=b"audio", headers={"Content-Type": "audio/mpeg"})
        resp.iter_content = lambda chunk_size=8192: iter([b"audio"])
        resp.__enter__ = MagicMock(return_value=resp)
        resp.__exit__ = MagicMock(return_value=False)
        with override_settings(MEDIA_ROOT=tempfile.mkdtemp()):
            with patch("voice.recording.requests.get", return_value=resp):
                store_recording(call, "https://x/1.mp3")
            call.refresh_from_db()
            name = call.recording_file.name
            with patch("voice.recording.requests.get",
                       side_effect=AssertionError("re-download")) as get:
                store_recording(call, "https://x/1.mp3")
            self.assertFalse(get.called)
        call.refresh_from_db()
        self.assertEqual(call.recording_file.name, name)

    def test_duplicate_sms_dispatch_one_message(self):
        from unittest.mock import patch

        from crm.models import Message
        from crm.tasks import send_sms_task

        tenant = _tenant("scn8b")
        lead = _lead(tenant, 82)
        lead.sms_consent = True
        lead.save(update_fields=["sms_consent"])
        Message.objects.create(tenant=tenant, lead=lead, channel=Message.Channel.SMS,
                               kind=Message.Kind.POST_CALL, destination=lead.phone,
                               body="x", status="sent")
        with patch("crm.tasks.send_sms") as sms:
            send_sms_task(lead.id, Message.Kind.POST_CALL, {"first_name": "S"})
        self.assertFalse(sms.called)


class Scenario09InboundCallerNoMarketingConsentTests(TestCase):
    """Demo #9: an unknown inbound caller becomes a valid tenant-scoped lead WITHOUT being
    granted outbound marketing consent."""

    def test_inbound_lead_created_unconsented_and_uncallable(self):
        from crm.utils.consent import can_call
        from voice.tools import get_lead

        tenant = _tenant("scn9")
        session = _session(tenant, _lead(tenant, 90), is_test=False)
        session.lead_id = None
        session.phone = "+12025559090"
        session.direction = "inbound"

        lead = get_lead(session)
        self.assertEqual(lead.tenant_id, tenant.id)
        self.assertFalse(lead.voice_consent)
        allowed, _ = can_call(lead)
        self.assertFalse(allowed)


class Scenario10DncPurgeReimportTests(TestCase):
    """Demo #10: a DNC lead is archived, purged, re-imported — and still cannot be
    called."""

    def test_full_lifecycle_keeps_number_suppressed(self):
        from crm.models import SuppressedNumber
        from crm.utils.consent import can_call, revoke_all

        tenant = _tenant("scn10")
        lead = _lead(tenant, 100, phone="+12025551000")
        revoke_all(lead, source="call")

        # Archive (the default Delete)…
        lead.is_archived = True
        lead.archived_at = timezone.now()
        lead.save(update_fields=["is_archived", "archived_at"])
        # …then purge with the suppression write (what api.views.lead_purge does for DNC).
        SuppressedNumber.objects.get_or_create(tenant=tenant, phone_hash=lead.phone_hash,
                                               defaults={"reason": "purged DNC lead"})
        phone = lead.phone
        lead.delete()

        reborn = Lead.objects.create(tenant=tenant, phone=phone, voice_consent=True)
        allowed, reason = can_call(reborn)
        self.assertFalse(allowed)
        self.assertIn("suppression", reason)


class Scenario12TransferFailFallbackTests(TestCase):
    """Demo #12: human transfer unavailable — the AI must not claim a transfer happened,
    and the full brief is saved for a human follow-up."""

    def test_no_number_refuses_then_brief_is_filed(self):
        from django.test import override_settings

        from crm.models import Task
        from voice.tools import _create_human_followup, _transfer_call

        tenant = _tenant("scn12")
        lead = _lead(tenant, 120)
        session = _session(tenant, lead)

        with override_settings(TRANSFER_NUMBER_DEFAULT=""):
            result = _transfer_call(session)
        self.assertEqual(result.status, "temporary_failure")
        self.assertIn("do NOT say you are transferring", result.user_message)
        self.assertEqual(session.pending_end, {})

        brief = _create_human_followup(
            session, summary="Asked for a human about pricing; promised follow-up today.",
            urgency="high")
        self.assertEqual(brief.status, "success")
        task = Task.objects.get(id=brief.data["task_id"])
        self.assertIn("pricing", task.notes)
        self.assertIn(lead.phone, task.notes)
