"""
Phase 2 (2C) task-execution-safety tests: distributed locks, durable retry scheduling,
email window dedup, atomic per-lead retry claims, single sheet-sync ownership, and the
serialized Google Calendar create.
"""
from datetime import timedelta
from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone

from crm.models import Appointment, Lead, Message
from crm.services import booking, scheduler, scheduling
from crm.services.scheduling import EventType
from utils.locks import distributed_lock


def _tenant(slug):
    from django.contrib.auth.models import User

    from tenants.models import Tenant

    user = User.objects.create_user(username=f"u_{slug}", email=f"{slug}@t.com", password="x")
    return Tenant.objects.create(owner=user, name=slug, slug=slug, status=Tenant.Status.TRIAL)


def _lead(tenant, n, **over):
    defaults = dict(tenant=tenant, phone=f"+1555020{n:04d}", voice_consent=True,
                    email_consent=True, email=f"lead{n}@t.com", timezone="America/New_York")
    defaults.update(over)
    return Lead.objects.create(**defaults)


class DistributedLockTests(TestCase):
    def test_local_fallback_mutual_exclusion(self):
        # No REDIS_URL in tests → process-local fallback. A held lock refuses re-entry.
        with distributed_lock("test:lock-a") as first:
            self.assertTrue(first)
            with distributed_lock("test:lock-a") as second:
                self.assertFalse(second)
        # Released on exit → acquirable again.
        with distributed_lock("test:lock-a") as third:
            self.assertTrue(third)

    def test_distinct_names_do_not_contend(self):
        with distributed_lock("test:lock-b") as a, distributed_lock("test:lock-c") as b:
            self.assertTrue(a)
            self.assertTrue(b)


class ScheduleRetryTests(TestCase):
    """schedule_retry writes the durable next_retry_at (sweep-owned) instead of a Celery ETA
    task whose redelivery past the broker visibility timeout double-dialed (finding #3)."""

    def setUp(self):
        self.tenant = _tenant("sr")

    def test_attempt2_sets_next_retry_at_12m(self):
        from crm.tasks import schedule_retry

        lead = _lead(self.tenant, 1)
        before = timezone.now()
        schedule_retry(lead.id, 2)
        lead.refresh_from_db()
        self.assertIsNotNone(lead.next_retry_at)
        delta = (lead.next_retry_at - before).total_seconds()
        self.assertAlmostEqual(delta, 12 * 60, delta=10)

    def test_attempt3_sets_next_retry_at_24h(self):
        from crm.tasks import schedule_retry

        lead = _lead(self.tenant, 2)
        before = timezone.now()
        schedule_retry(lead.id, 3)
        lead.refresh_from_db()
        delta = (lead.next_retry_at - before).total_seconds()
        self.assertAlmostEqual(delta, 24 * 3600, delta=10)

    def test_dnc_lead_is_never_scheduled(self):
        from crm.tasks import schedule_retry

        lead = _lead(self.tenant, 3, is_dnc=True)
        schedule_retry(lead.id, 2)
        lead.refresh_from_db()
        self.assertIsNone(lead.next_retry_at)

    def test_exhausted_attempts_do_not_schedule_a_dial(self):
        from crm.tasks import schedule_retry

        lead = _lead(self.tenant, 4, sms_consent=True)
        # Mock the provider send: locally a real .env may carry live carrier creds and the
        # eager task would otherwise attempt an actual SMS API call.
        with mock.patch("crm.tasks.send_sms") as sent:
            schedule_retry(lead.id, 4)
        lead.refresh_from_db()
        self.assertIsNone(lead.next_retry_at)  # falls back to SMS follow-up, no re-dial
        sent.assert_called_once()


class DueRetryClaimTests(TestCase):
    def test_lead_is_claimed_atomically_and_dialed_once(self):
        tenant = _tenant("claim")
        lead = _lead(tenant, 1)
        Lead.objects.filter(pk=lead.pk).update(next_retry_at=timezone.now() - timedelta(minutes=1))
        with mock.patch("crm.services.retell.trigger_outbound_call",
                        return_value={"started": True, "reason": "ok"}) as m:
            first = scheduler._run_due_retries(timezone.now())
            second = scheduler._run_due_retries(timezone.now())
        self.assertEqual(first, 1)
        self.assertEqual(second, 0)  # claim cleared next_retry_at → nothing due
        self.assertEqual(m.call_count, 1)
        lead.refresh_from_db()
        self.assertIsNone(lead.next_retry_at)


class EmailDedupTests(TestCase):
    def test_duplicate_email_within_window_sends_once(self):
        from crm.tasks import send_email_task

        tenant = _tenant("em")
        lead = _lead(tenant, 1)
        ctx = {"first_name": "A", "event_type": "General", "when": "3 PM",
               "manage_url": "", "reschedule_url": "", "meet_link": ""}
        send_email_task(lead.id, "reminder_30m", ctx)
        send_email_task(lead.id, "reminder_30m", ctx)  # redelivered duplicate → no-op
        self.assertEqual(
            Message.objects.filter(lead=lead, channel=Message.Channel.EMAIL).count(), 1
        )


class SheetSyncOwnershipTests(TestCase):
    def test_run_pending_skips_sheets_when_celery_owns_it(self):
        scheduler._tick_count = 0
        with override_settings(CELERY_ENABLED=True):
            results = scheduler.run_pending()
        self.assertNotIn("sheets", results)

    def test_run_pending_runs_sheets_in_dev_topology(self):
        scheduler._tick_count = 0
        with override_settings(CELERY_ENABLED=False):
            with mock.patch("crm.services.sheets_sync.sync_all", return_value={}) as m:
                results = scheduler.run_pending()
        self.assertIn("sheets", results)
        m.assert_called_once()


class CalendarCreateSerializationTests(TestCase):
    def test_duplicate_notify_booking_creates_one_calendar_event(self):
        from crm.tasks import notify_booking_task

        tenant = _tenant("cal")
        lead = _lead(tenant, 1, sms_consent=False, email_consent=False)  # mute messaging
        now = timezone.now()
        slots = scheduling.get_slots(EventType.GENERAL, "America/New_York", now,
                                     now + timedelta(days=10), limit=1, tenant=tenant)
        appt = booking.book_for_lead(lead=lead, start=slots[0], event_type=EventType.GENERAL,
                                     tz="America/New_York")

        def fake_create(account, appointment):
            appointment.google_event_id = "gev-1"
            appointment.meet_link = "https://meet.example/x"
            appointment.save(update_fields=["google_event_id", "meet_link"])

        # Patches _insert_meet_event, not create_meet_event: since Phase 3 (P3-01) every
        # create path routes through google_calendar.ensure_event, which calls the raising
        # inner helper so it can classify failures for the idempotency ledger.
        with mock.patch("crm.services.google_calendar.account_for_tenant",
                        return_value=object()), \
             mock.patch("crm.services.google_calendar._insert_meet_event",
                        side_effect=fake_create) as created:
            notify_booking_task(appt.id, kind="confirmation")
            notify_booking_task(appt.id, kind="confirmation")  # redelivery → must not re-create
        self.assertEqual(created.call_count, 1)
        appt.refresh_from_db()
        self.assertEqual(appt.google_event_id, "gev-1")


class PostCallMessagingDispatchTests(TestCase):
    """S0-5: messaging tasks are queued after commit, not executed inline.

    Called directly, `send_sms_task(...)` ran the carrier round-trip on the request thread —
    so it bypassed the queue's retry/backoff and dead-lettering entirely, and could act on a
    lead whose transaction had not committed (or was about to roll back).
    """

    def setUp(self):
        self.tenant = _tenant("dispatch")
        self.lead = Lead.objects.create(
            tenant=self.tenant, phone="+12025550401", first_name="Dee",
            sms_consent=True, next_action="call back tuesday",
        )

    def test_followup_sms_is_queued_on_commit_not_run_inline(self):
        from api.views import _post_call_messaging
        from crm.models import Disposition

        with mock.patch("crm.tasks.send_sms_task.delay") as delayed:
            with self.captureOnCommitCallbacks(execute=True):
                _post_call_messaging(self.lead, Disposition.CALLBACK)
                # Nothing may be dispatched until the surrounding transaction commits.
                delayed.assert_not_called()
        delayed.assert_called_once()
        self.assertEqual(delayed.call_args.args[0], self.lead.id)

    def test_nothing_is_dispatched_when_the_transaction_rolls_back(self):
        from api.views import _post_call_messaging
        from crm.models import Disposition

        with mock.patch("crm.tasks.send_sms_task.delay") as delayed:
            # Callbacks captured but never executed == the transaction never committed.
            with self.captureOnCommitCallbacks(execute=False):
                _post_call_messaging(self.lead, Disposition.CALLBACK)
            delayed.assert_not_called()
