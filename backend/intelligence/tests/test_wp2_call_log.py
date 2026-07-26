"""
Phase 4, P4-12/P4-13 — questions have to reach a live call before any of this matters.

Before this package the question pipeline worked on **Twilio outbound only**:

  * INBOUND had no `CallLog` until `postcall.save_call` wrote one at hangup, and
    `CallQuestionAnswer.call_log` is non-nullable — so for the whole call there was nowhere to
    put an answer and `_record_question_answer` short-circuited to `saved=False`. The caller
    answered, the agent said thanks, and the answer was dropped.
  * TELNYX OUTBOUND had a row, but keyed `telnyx:{call_control_id}` (a `v3:…` id) while the
    relay `setup` frame hands us a different UUID — so the exact-id lookup missed it and the
    same silent `saved=False` applied.

Every test here drives a real entry point (`agent.init_session`, `tools.run_tool`, the
scheduler sweep) rather than the helper in isolation. Testing `ensure_session_call_log`
directly is what would have let this ship green again.
"""
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from api.tests.factories import make_lead, make_tenant
from crm.models import CallLog
from voice import agent, tools
from voice.state import Session


class InboundCallLogTests(TestCase):
    """An inbound call must have somewhere to record answers, from its first turn."""

    def setUp(self):
        self.tenant = make_tenant("wp2-in")
        self.lead = make_lead(self.tenant, 1)

    def _session(self, **over):
        kw = dict(call_sid="inb-1", lead_id=self.lead.id, tenant_id=self.tenant.id,
                  provider="twilio", direction="inbound")
        kw.update(over)
        return Session(**kw)

    def test_init_session_creates_the_row_for_an_inbound_call(self):
        session = self._session()
        with patch("voice.agent.system_prompt", return_value="p"), \
             patch("voice.tenancy.greeting", return_value=""):
            agent.init_session(session)

        call = CallLog.objects.get(retell_call_id="twilio:inb-1")
        self.assertEqual(call.lead_id, self.lead.id)
        self.assertEqual(call.status, "ongoing")

    def test_the_row_records_direction_inbound(self):
        """`CallLog.direction` had four readers and no writer — `notes._purpose` even branches
        on "inbound" and could never reach it."""
        session = self._session(call_sid="inb-2")
        with patch("voice.agent.system_prompt", return_value="p"), \
             patch("voice.tenancy.greeting", return_value=""):
            agent.init_session(session)
        self.assertEqual(CallLog.objects.get(retell_call_id="twilio:inb-2").direction, "inbound")

    def test_tools_can_now_find_the_call_log_mid_call(self):
        """This is the actual bug: `_session_call_log` returning None is what made every
        inbound answer unsaveable."""
        session = self._session(call_sid="inb-3")
        self.assertIsNone(tools._session_call_log(session))

        with patch("voice.agent.system_prompt", return_value="p"), \
             patch("voice.tenancy.greeting", return_value=""):
            agent.init_session(session)

        found = tools._session_call_log(session)
        self.assertIsNotNone(found)
        self.assertEqual(found.retell_call_id, "twilio:inb-3")

    def test_postcall_updates_the_row_instead_of_duplicating_it(self):
        session = self._session(call_sid="inb-4")
        with patch("voice.agent.system_prompt", return_value="p"), \
             patch("voice.tenancy.greeting", return_value=""):
            agent.init_session(session)
        session.transcript = [("assistant", "hello"), ("user", "hi there")]

        from voice import postcall

        with patch("voice.postcall._ai_summary", return_value="s"):
            postcall.save_call(session)

        rows = CallLog.objects.filter(lead=self.lead)
        self.assertEqual(rows.count(), 1, "postcall must reconcile, never duplicate")
        self.assertEqual(rows.first().status, "ended")

    def test_a_test_session_creates_nothing(self):
        session = self._session(call_sid="inb-5", is_test=True)
        with patch("voice.agent.system_prompt", return_value="p"), \
             patch("voice.tenancy.greeting", return_value=""):
            agent.init_session(session)
        self.assertFalse(CallLog.objects.filter(retell_call_id="twilio:inb-5").exists())

    def test_an_anonymous_caller_creates_nothing(self):
        """No lead resolves for a withheld caller id, and `CallQuestionAnswer.lead` is
        non-null — so there is nothing to attach. Documented, not silently swallowed."""
        session = Session(call_sid="inb-6", tenant_id=self.tenant.id, provider="twilio",
                          direction="inbound")
        with patch("voice.tools.get_lead", return_value=None), \
             patch("voice.agent.system_prompt", return_value="p"), \
             patch("voice.tenancy.greeting", return_value=""):
            agent.init_session(session)
        self.assertFalse(CallLog.objects.filter(retell_call_id="twilio:inb-6").exists())


class TelnyxOutboundLookupTests(TestCase):
    """Telnyx's two ids meant outbound answers silently vanished on that carrier too."""

    def setUp(self):
        self.tenant = make_tenant("wp2-tx")
        self.lead = make_lead(self.tenant, 1)
        # The dial-time row, keyed by call_control_id — NOT by the relay session id.
        self.dialed = CallLog.objects.create(
            tenant=self.tenant, lead=self.lead, provider="telnyx",
            retell_call_id="telnyx:v3:abc-control-id", call_type="follow-up", status="ongoing")

    def test_the_dial_row_is_found_from_the_unrelated_relay_session_id(self):
        session = Session(call_sid="relay-uuid-999", lead_id=self.lead.id,
                          tenant_id=self.tenant.id, provider="telnyx")
        found = tools._session_call_log(session)
        self.assertIsNotNone(found, "Telnyx outbound answers were lost to this lookup miss")
        self.assertEqual(found.id, self.dialed.id)

    def test_init_session_does_not_create_a_second_row(self):
        session = Session(call_sid="relay-uuid-999", lead_id=self.lead.id,
                          tenant_id=self.tenant.id, provider="telnyx")
        with patch("voice.agent.system_prompt", return_value="p"), \
             patch("voice.tenancy.greeting", return_value=""):
            agent.init_session(session)
        self.assertEqual(CallLog.objects.filter(lead=self.lead).count(), 1,
                         "a duplicate row would orphan the dial row as permanently 'ongoing'")

    def test_a_closed_row_is_not_adopted(self):
        self.dialed.status = "ended"
        self.dialed.save(update_fields=["status"])
        session = Session(call_sid="relay-uuid-999", lead_id=self.lead.id,
                          tenant_id=self.tenant.id, provider="telnyx")
        self.assertIsNone(tools._session_call_log(session))


class CallTypeSurvivalTests(TestCase):
    """`call_type` is decided before the call. Post-call reconciliation used to erase it."""

    def setUp(self):
        self.tenant = make_tenant("wp2-ct")
        self.lead = make_lead(self.tenant, 1)

    def test_postcall_keeps_the_dial_time_call_type(self):
        CallLog.objects.create(tenant=self.tenant, lead=self.lead, provider="twilio",
                               retell_call_id="twilio:ct-1", call_type="follow-up",
                               status="ongoing")
        session = Session(call_sid="ct-1", lead_id=self.lead.id, tenant_id=self.tenant.id,
                          provider="twilio")
        session.transcript = [("assistant", "hi"), ("user", "hello")]

        from voice import postcall

        with patch("voice.postcall._ai_summary", return_value="s"):
            postcall.save_call(session)

        self.assertEqual(CallLog.objects.get(retell_call_id="twilio:ct-1").call_type,
                         "follow-up",
                         "a retry dialled as follow-up must not be relabelled 'qualify'")

    def test_dial_forwards_call_type_into_the_question_plan_build(self):
        """`script_for_dial` filters the question set by call_type (`selection.py:103`), and
        every dial site had the value in scope while passing none of it — so in production the
        filter only ever matched "".

        Drives the real `start_outbound_call` with the carrier faked at the seam, so the
        assertion cannot pass by the call never happening.
        """
        from unittest.mock import MagicMock

        from crm.services import telephony
        from voice import script as _script

        fake_carrier = MagicMock()
        fake_carrier.calls.create.return_value = MagicMock(sid="twilio-sid-1")

        with patch.object(telephony, "_client", return_value=fake_carrier), \
             patch.object(telephony.settings, "VOICE",
                          {**telephony.settings.VOICE, "PUBLIC_BASE": "https://x.test"}), \
             patch("voice.tenancy.twilio_creds", return_value=("AC", "tok", "+15550001111")), \
             patch.object(_script, "script_for_dial", return_value={}) as spy:
            result = telephony.start_outbound_call(self.lead, call_type="re-engage")

        self.assertTrue(result.get("started"), f"dial did not run: {result}")
        spy.assert_called_once()
        self.assertEqual(spy.call_args.kwargs.get("call_type"), "re-engage")


class StaleSweepSafetyTests(TestCase):
    """The dangerous side effect of creating inbound rows, guarded at the source."""

    def setUp(self):
        self.tenant = make_tenant("wp2-sweep")
        self.lead = make_lead(self.tenant, 1)

    def _stale(self, **over):
        kw = dict(tenant=self.tenant, lead=self.lead, provider="twilio",
                  status="ongoing", transcript="")
        kw.update(over)
        call = CallLog.objects.create(**kw)
        CallLog.objects.filter(pk=call.pk).update(
            created_at=timezone.now() - timedelta(hours=6))
        return call

    def test_an_orphaned_inbound_row_is_never_marked_no_answer(self):
        """`mark_no_answer` schedules a RETRY DIAL. Applied to an inbound row that is a call
        back to someone who rang US and never gave outbound consent."""
        call = self._stale(retell_call_id="twilio:sweep-in", direction="inbound")

        from crm.services import scheduler

        with patch("voice.state.active_sessions", return_value=[]):
            scheduler._sweep_stale_calls(timezone.now())

        call.refresh_from_db()
        self.assertEqual(call.status, "ongoing")
        self.lead.refresh_from_db()
        self.assertIsNone(self.lead.next_retry_at,
                          "an inbound caller must never be auto-dialled back")

    def test_a_stale_outbound_row_is_still_swept(self):
        call = self._stale(retell_call_id="twilio:sweep-out", direction="")

        from crm.services import scheduler

        with patch("voice.state.active_sessions", return_value=[]):
            scheduler._sweep_stale_calls(timezone.now())

        call.refresh_from_db()
        self.assertNotEqual(call.status, "ongoing",
                            "the guard must not disable the sweep it protects")
