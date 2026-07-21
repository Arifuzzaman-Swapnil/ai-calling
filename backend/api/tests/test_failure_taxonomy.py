"""
Phase 2 (2F) tests: structured error contract via the DRF exception handler, provider-error
redaction, dead-letter capture + replay, and the reconciliation sweeps.
"""
from datetime import timedelta
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from crm.models import (
    Appointment, CallLog, DeadLetter, IdempotencyRecord, IdempotencyStatus, Lead, Message,
    SlotHold, SlotHoldStatus,
)
from crm.services import reconciliation


def _tenant(slug):
    from django.contrib.auth.models import User

    from tenants.models import Tenant

    user = User.objects.create_user(username=f"u_{slug}", email=f"{slug}@t.com", password="x")
    return Tenant.objects.create(owner=user, name=slug, slug=slug, status=Tenant.Status.TRIAL)


def _lead(tenant, n, **over):
    defaults = dict(tenant=tenant, phone=f"+1555040{n:04d}", voice_consent=True)
    defaults.update(over)
    return Lead.objects.create(**defaults)


class StructuredErrorContractTests(TestCase):
    def test_error_body_has_taxonomy_fields_and_keeps_legacy_keys(self):
        from api.errors import ErrorCategory, structured_error

        body = structured_error("SLOT_CONFLICT", ErrorCategory.CONFLICT, "Slot taken.")
        self.assertEqual(body["code"], "SLOT_CONFLICT")
        self.assertEqual(body["category"], "CONFLICT")
        self.assertFalse(body["retryable"])
        self.assertTrue(body["correlation_id"])

    def test_retryable_derived_from_category(self):
        from api.errors import ErrorCategory, structured_error

        temp = structured_error("X", ErrorCategory.TEMPORARY_EXTERNAL_FAILURE, "…")
        self.assertTrue(temp["retryable"])
        perm = structured_error("X", ErrorCategory.PERMANENT_EXTERNAL_FAILURE, "…")
        self.assertFalse(perm["retryable"])

    def test_drf_404_response_gains_structured_fields(self):
        # An unauthenticated request to a JWT-protected endpoint → DRF 401 with detail; the
        # handler must ADD taxonomy fields without renaming existing keys.
        resp = self.client.get("/api/leads")
        self.assertEqual(resp.status_code, 401)
        data = resp.json()
        self.assertIn("detail", data)          # legacy key preserved
        self.assertIn("category", data)
        self.assertIn("correlation_id", data)
        self.assertEqual(data["category"], "AUTHENTICATION_FAILURE")

    def test_provider_error_is_redacted_from_dial_result(self):
        from crm.services.telephony import start_outbound_call

        tenant = _tenant("redact")
        lead = _lead(tenant, 1)
        with mock.patch("crm.services.telephony._client") as client, \
             mock.patch("voice.tenancy.twilio_creds",
                        return_value=("AC123", "secret-token", "+15550000000")), \
             mock.patch("django.conf.settings.VOICE", {"PUBLIC_BASE": "https://x.example",
                                                       "PROVIDER": "twilio"}):
            client.return_value.calls.create.side_effect = RuntimeError(
                "Unable to create record: https://api.twilio.com/... auth AC123:secret-token")
            result = start_outbound_call(lead)
        self.assertFalse(result["started"])
        self.assertNotIn("secret-token", result["reason"])
        self.assertNotIn("api.twilio.com", result["reason"])
        self.assertIn("correlation_id", result)
        log = CallLog.objects.filter(lead=lead, status="failed").first()
        self.assertIsNotNone(log)
        self.assertNotIn("secret-token", log.summary)


class DeadLetterTests(TestCase):
    def test_capture_signal_creates_row(self):
        from config.celery import _capture_dead_letter

        class FakeTask:
            name = "crm.tasks.send_email_task"

        _capture_dead_letter(sender=FakeTask(), task_id="tid-1",
                             exception=RuntimeError("smtp down"), args=[1, "kind", {}],
                             kwargs={})
        dl = DeadLetter.objects.get()
        self.assertEqual(dl.task_name, "crm.tasks.send_email_task")
        self.assertEqual(dl.error_code, "RuntimeError")
        self.assertEqual(dl.status, DeadLetter.Status.PENDING)

    def test_replay_command_redispatches_and_marks(self):
        from django.core.management import call_command

        dl = DeadLetter.objects.create(task_name="crm.tasks.analyze_call_task",
                                       args=[999999], kwargs={})
        # analyze_call_task is registered; eager mode runs it (no CallLog 999999 → no-op).
        call_command("replay_dead_letters", "--id", str(dl.id))
        dl.refresh_from_db()
        self.assertEqual(dl.status, DeadLetter.Status.REPLAYED)
        self.assertIsNotNone(dl.replayed_at)

    def test_discard_command(self):
        from django.core.management import call_command

        dl = DeadLetter.objects.create(task_name="x.y", args=[], kwargs={})
        call_command("replay_dead_letters", "--id", str(dl.id), "--discard")
        dl.refresh_from_db()
        self.assertEqual(dl.status, DeadLetter.Status.DISCARDED)


class ReconciliationTests(TestCase):
    def setUp(self):
        self.tenant = _tenant("rec2f")
        self.lead = _lead(self.tenant, 1)

    def test_stale_active_hold_expired(self):
        hold = SlotHold.objects.create(
            tenant=self.tenant, lead=self.lead, event_type="general_consultation",
            start_time=timezone.now() + timedelta(days=3), timezone="America/New_York",
            idempotency_key="h1", status=SlotHoldStatus.ACTIVE,
            expires_at=timezone.now() - timedelta(minutes=30),
        )
        n = reconciliation.expire_stale_holds()
        hold.refresh_from_db()
        self.assertEqual(n, 1)
        self.assertEqual(hold.status, SlotHoldStatus.EXPIRED)

    def test_recent_active_hold_untouched(self):
        hold = SlotHold.objects.create(
            tenant=self.tenant, lead=self.lead, event_type="general_consultation",
            start_time=timezone.now() + timedelta(days=3), timezone="America/New_York",
            idempotency_key="h2", status=SlotHoldStatus.ACTIVE,
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        reconciliation.expire_stale_holds()
        hold.refresh_from_db()
        self.assertEqual(hold.status, SlotHoldStatus.ACTIVE)

    def test_stuck_pending_recording_failed(self):
        call = CallLog.objects.create(tenant=self.tenant, lead=self.lead, status="ended",
                                      recording_status="pending")
        CallLog.objects.filter(pk=call.pk).update(
            created_at=timezone.now() - timedelta(hours=1))
        n = reconciliation.fail_stuck_pending_recordings()
        call.refresh_from_db()
        self.assertEqual(n, 1)
        self.assertEqual(call.recording_status, "failed")

    def test_stuck_queued_message_failed(self):
        msg = Message.objects.create(tenant=self.tenant, lead=self.lead,
                                     kind=Message.Kind.CONFIRMATION, status="queued")
        Message.objects.filter(pk=msg.pk).update(
            created_at=timezone.now() - timedelta(hours=3))
        n = reconciliation.fail_stuck_queued_messages()
        msg.refresh_from_db()
        self.assertEqual(n, 1)
        self.assertEqual(msg.status, "failed")

    def test_missing_usage_backfilled_idempotently(self):
        from tenants.models import UsageRecord

        call = CallLog.objects.create(tenant=self.tenant, lead=self.lead, status="ended",
                                      duration_seconds=120, ended_at=timezone.now())
        n1 = reconciliation.backfill_missing_usage()
        n_rows = UsageRecord.objects.filter(tenant=self.tenant, kind="call_minutes").count()
        reconciliation.backfill_missing_usage()  # second pass must not duplicate
        self.assertEqual(n1, 1)
        self.assertEqual(n_rows, 1)
        self.assertEqual(
            UsageRecord.objects.filter(tenant=self.tenant, kind="call_minutes").count(), 1)

    def test_abandoned_processing_lease_expired(self):
        rec = IdempotencyRecord.objects.create(
            operation="op", idempotency_key="k", status=IdempotencyStatus.PROCESSING,
            locked_until=timezone.now() - timedelta(hours=2),
            expires_at=timezone.now() + timedelta(days=1),
        )
        n = reconciliation.expire_abandoned_idempotency()
        rec.refresh_from_db()
        self.assertEqual(n, 1)
        self.assertEqual(rec.status, IdempotencyStatus.EXPIRED)

    def test_reconcile_all_never_raises(self):
        results = reconciliation.reconcile_all()
        self.assertIn("stale_holds", results)
        self.assertIn("usage_backfill", results)
        self.assertNotIn("error", [v for v in results.values() if isinstance(v, str)])
