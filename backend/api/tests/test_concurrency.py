"""
Phase 2 (2B) concurrency suite — the 8 mandatory scenarios, exercised under TRUE concurrency.

The threaded race tests require PostgreSQL (SQLite serializes on one connection and treats
select_for_update / advisory locks as no-ops), so they `@skipUnless(postgres)` — CI runs on
Postgres and is the real gate; local SQLite skips them. The remaining scenarios are
deterministic state-transition checks and run everywhere.

Each worker thread closes its own DB connection in a finally, per Django's threaded-test guidance.
"""
import threading
from datetime import timedelta
from unittest import skipUnless

from django.db import connection, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from crm.models import Appointment, CallLog, Lead
from crm.services import booking, scheduling
from crm.services.scheduling import BookingError, EventType
from crm.utils.dedupe import advisory_phone_lock, find_recent_duplicate, phone_hash

_POSTGRES = connection.vendor == "postgresql"
_TZ = "America/New_York"


def _tenant(slug):
    from django.contrib.auth.models import User

    from tenants.models import Tenant

    user = User.objects.create_user(username=f"u_{slug}", email=f"{slug}@t.com", password="x")
    return Tenant.objects.create(owner=user, name=slug, slug=slug, status=Tenant.Status.TRIAL)


def _lead(tenant, n):
    return Lead.objects.create(tenant=tenant, phone=f"+1555010{n:04d}", voice_consent=True,
                               timezone=_TZ)


def _slot(tenant):
    now = timezone.now()
    slots = scheduling.get_slots(EventType.GENERAL, _TZ, now, now + timedelta(days=10),
                                 limit=1, tenant=tenant)
    assert slots, "expected an open slot within 10 days"
    return slots[0]


def _run_concurrently(fn, n=2):
    """Run fn(i) in n threads released together by a barrier. Returns [(kind, value|exc)]."""
    barrier = threading.Barrier(n)
    results = [None] * n

    def worker(i):
        try:
            barrier.wait(timeout=15)
            results[i] = ("ok", fn(i))
        except Exception as exc:  # noqa: BLE001 — record, don't crash the thread
            results[i] = ("err", exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


@skipUnless(_POSTGRES, "true concurrency requires PostgreSQL (SQLite locks are no-ops)")
class TrueConcurrencyTests(TransactionTestCase):
    # `reset_sequences = True` is deliberately NOT set. It rewinds every primary-key sequence
    # to 1 at setup, which collided head-on with rows already in the table:
    # `duplicate key value violates unique constraint "auth_user_pkey" ... Key (id)=(1)`,
    # failing whichever method happened to run first. It was never needed — these tests
    # assert COUNTS ("exactly one appointment", "exactly one ledger row"), never specific id
    # values, so predictable ids buy nothing and cost the whole class.
    #
    # Latent until now: the class is @skipUnless(_POSTGRES) and the local database is SQLite,
    # so the acceptance suite for P3-01 had never actually executed anywhere.

    def test_1_two_finalizations_one_slot_only_one_wins(self):
        tenant = _tenant("cc1")
        slot = _slot(tenant)
        holds = [
            booking.hold_appointment_slot(lead=_lead(tenant, i), start=slot,
                                          event_type=EventType.GENERAL, tz=_TZ)
            for i in (1, 2)
        ]
        results = _run_concurrently(lambda i: booking.finalize_appointment(holds[i]), 2)
        oks = [r for r in results if r[0] == "ok"]
        errs = [r for r in results if r[0] == "err"]
        self.assertEqual(len(oks), 1, results)
        self.assertEqual(len(errs), 1, results)
        self.assertIsInstance(errs[0][1], BookingError)
        self.assertEqual(
            Appointment.objects.filter(tenant=tenant, status="booked", is_test=False).count(), 1
        )

    def test_5_duplicate_provider_webhook_produces_one_calllog(self):
        tenant = _tenant("cc5")
        lead = _lead(tenant, 1)
        rid = "retell:dup-abc"

        def fn(i):
            cl, _ = CallLog.objects.update_or_create(
                retell_call_id=rid,
                defaults={"tenant": tenant, "lead": lead, "provider": "retell", "status": "ended"},
            )
            return cl.id

        results = _run_concurrently(fn, 2)
        self.assertEqual(CallLog.objects.filter(retell_call_id=rid).count(), 1, results)

    def test_7_concurrent_lead_dedup_creates_one_lead(self):
        tenant = _tenant("cc7")
        phone = "+15550109999"

        def fn(i):
            with transaction.atomic():
                with advisory_phone_lock(tenant, phone):
                    existing = find_recent_duplicate(phone, within_hours=24, tenant=tenant)
                    if existing is None:
                        return Lead.objects.create(tenant=tenant, phone=phone).id
                    return existing.id

        results = _run_concurrently(fn, 2)
        self.assertEqual(
            Lead.objects.filter(tenant=tenant, phone_hash=phone_hash(phone)).count(), 1, results
        )

    def test_8_usage_recording_during_retry_does_not_double_count(self):
        from tenants import usage
        from tenants.models import UsageRecord

        tenant = _tenant("cc8")
        _run_concurrently(lambda i: usage.record(tenant, "call", 1, external_ref="call:retry"), 2)
        self.assertEqual(UsageRecord.objects.filter(tenant=tenant, kind="call").count(), 1)

    # ── Phase 3, P3-01: the two operations that joined the shared ledger ──

    def test_9_concurrent_calendar_create_makes_one_event(self):
        """Two dispatches racing on one appointment must produce exactly one Google event,
        one SUCCEEDED ledger row, and one google_event_id."""
        from unittest import mock

        from crm.models import IdempotencyRecord, IdempotencyStatus
        from crm.services import google_calendar

        tenant = _tenant("cc9")
        lead = _lead(tenant, 1)
        appt = booking.book_for_lead(lead=lead, start=_slot(tenant),
                                     event_type=EventType.GENERAL, tz=_TZ)

        calls = []
        lock = threading.Lock()

        def fake_insert(account, appointment):
            with lock:
                calls.append(appointment.pk)
            appointment.google_event_id = "gev-race"
            appointment.meet_link = "https://meet.example/race"
            appointment.save(update_fields=["google_event_id", "meet_link"])
            return appointment.meet_link

        def fn(i):
            # Each thread gets its own instance, as two workers would.
            fresh = Appointment.objects.get(pk=appt.pk)
            return google_calendar.ensure_event(fresh)

        with mock.patch.object(google_calendar, "account_for_tenant", return_value=object()), \
             mock.patch.object(google_calendar, "_insert_meet_event", side_effect=fake_insert):
            results = _run_concurrently(fn, 2)

        self.assertEqual(len(calls), 1, results)
        appt.refresh_from_db()
        self.assertEqual(appt.google_event_id, "gev-race")
        rows = IdempotencyRecord.objects.filter(operation="calendar:create")
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.first().status, IdempotencyStatus.SUCCEEDED)

    def test_11_concurrent_usage_record_writes_one_ledger_row(self):
        from crm.models import IdempotencyRecord
        from tenants import usage
        from tenants.models import UsageRecord

        tenant = _tenant("cc11")
        _run_concurrently(
            lambda i: usage.record(tenant, "call_minutes", 4.0, external_ref="call_minutes:1"), 2)
        self.assertEqual(UsageRecord.objects.filter(tenant=tenant, kind="call_minutes").count(), 1)
        self.assertEqual(IdempotencyRecord.objects.filter(operation="usage:record").count(), 1)


class DeterministicConcurrencyTests(TestCase):
    """Scenarios whose correctness is a state transition, not a lock race — run on any DB."""

    def test_10_replay_after_success_has_no_side_effect(self):
        """The replay half of "concurrency AND replay tests pass": once succeeded, a further
        call returns the stored result and never touches Google again.

        Lives HERE, not in TrueConcurrencyTests, because it spawns no threads and races
        nothing — it is two sequential calls. Being in the Postgres-only class cost twice
        over: it was skipped on SQLite, so the replay half of the acceptance criterion went
        unverified on every local and CI run; and under `TransactionTestCase` with
        `reset_sequences = True` it actually FAILED against Postgres with
        `duplicate key value violates unique constraint "auth_user_pkey"`, because the
        sequence is reset to 1 while rows committed by a previous test's worker threads are
        still present. A sequential test does not need — and here could not survive — the
        truncate/reset cycle that real concurrency tests require.
        """
        from unittest import mock

        from crm.services import google_calendar

        tenant = _tenant("cc10")
        lead = _lead(tenant, 1)
        appt = booking.book_for_lead(lead=lead, start=_slot(tenant),
                                     event_type=EventType.GENERAL, tz=_TZ)

        def fake_insert(account, appointment):
            appointment.google_event_id = "gev-once"
            appointment.meet_link = "https://meet.example/once"
            appointment.save(update_fields=["google_event_id", "meet_link"])
            return appointment.meet_link

        with mock.patch.object(google_calendar, "account_for_tenant", return_value=object()), \
             mock.patch.object(google_calendar, "_insert_meet_event",
                               side_effect=fake_insert) as ins:
            google_calendar.ensure_event(Appointment.objects.get(pk=appt.pk))
            stale = Appointment.objects.get(pk=appt.pk)
            stale.google_event_id = ""      # force past the cheap pre-check
            res = google_calendar.ensure_event(stale)

        self.assertEqual(ins.call_count, 1)
        self.assertTrue(res["replayed"])
        self.assertEqual(res["google_event_id"], "gev-once")

    def test_2_hold_expiry_during_confirmation(self):
        tenant = _tenant("cc2")
        hold = booking.hold_appointment_slot(lead=_lead(tenant, 1), start=_slot(tenant),
                                             event_type=EventType.GENERAL, tz=_TZ)
        hold.expires_at = timezone.now() - timedelta(minutes=1)
        hold.save(update_fields=["expires_at"])
        with self.assertRaises(BookingError) as ctx:
            booking.finalize_appointment(hold)
        self.assertEqual(ctx.exception.code, "hold_expired")
        self.assertEqual(Appointment.objects.filter(tenant=tenant).count(), 0)

    def test_3_reschedule_into_appointments_own_slot(self):
        tenant = _tenant("cc3")
        slot = _slot(tenant)
        appt = booking.book_for_lead(lead=_lead(tenant, 1), start=slot,
                                     event_type=EventType.GENERAL, tz=_TZ)
        out = scheduling.reschedule_booking(appt, appt.start_time, _TZ)
        self.assertEqual(out.status, "booked")
        self.assertEqual(Appointment.objects.filter(tenant=tenant, status="booked").count(), 1)

    def test_4_cancellation_frees_slot(self):
        # A cancelled appointment must stop being "booked": it neither blocks availability nor is
        # picked up by the reminder sweep (which filters status) — the essence of "cancel during
        # reminder processing" not resurrecting the appointment.
        tenant = _tenant("cc4")
        slot = _slot(tenant)
        appt = booking.book_for_lead(lead=_lead(tenant, 1), start=slot,
                                     event_type=EventType.GENERAL, tz=_TZ)
        self.assertFalse(scheduling.is_free(EventType.GENERAL, slot, _TZ, tenant=tenant))
        scheduling.cancel_booking(appt)
        self.assertEqual(appt.status, "cancelled")
        self.assertTrue(scheduling.is_free(EventType.GENERAL, slot, _TZ, tenant=tenant))

    def test_6_dnc_lead_is_not_dialed_by_retry(self):
        from unittest import mock

        tenant = _tenant("cc6")
        lead = _lead(tenant, 1)
        lead.is_dnc = True
        lead.save(update_fields=["is_dnc"])
        with mock.patch("crm.services.retell.trigger_outbound_call") as m:
            from crm.tasks import retry_call_task

            retry_call_task(lead.id, 2)
        m.assert_not_called()
