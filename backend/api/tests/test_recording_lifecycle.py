"""
Phase 3, P3-07 — recording lifecycle: failure codes, operator retry, audited delete.
"""
from unittest import mock

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from api.tests.factories import auth_client, make_call, make_lead, make_staff, make_tenant
from crm.models import CallLog, IdempotencyRecord, IdempotencyStatus
from tenants import flags
from tenants.models import AuditLog


class RecordingErrorCodeTests(TestCase):
    """Each failure branch must name its own cause with a STABLE code, never exception text."""

    def setUp(self):
        self.tenant = make_tenant("rec-codes")
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead, provider="twilio")

    def _store(self, **response_kw):
        from voice import recording

        resp = mock.MagicMock()
        resp.__enter__.return_value = resp
        resp.raise_for_status.return_value = None
        resp.headers = response_kw.get("headers", {"Content-Type": "audio/mpeg"})
        resp.iter_content.return_value = response_kw.get("chunks", [b"audio-bytes"])
        with mock.patch.object(recording.requests, "get", return_value=resp):
            return recording.store_recording(self.call, "https://example.com/rec.mp3")

    def test_bad_content_type(self):
        self.assertFalse(self._store(headers={"Content-Type": "text/html"}))
        self.call.refresh_from_db()
        self.assertEqual(self.call.recording_status, "failed")
        self.assertEqual(self.call.recording_error, "bad_content_type")

    def test_empty_body(self):
        self.assertFalse(self._store(chunks=[]))
        self.call.refresh_from_db()
        self.assertEqual(self.call.recording_error, "empty_body")

    def test_too_large(self):
        with self.settings(RECORDING_MAX_MB=0):
            self.assertFalse(self._store(chunks=[b"x" * 1024]))
        self.call.refresh_from_db()
        self.assertEqual(self.call.recording_error, "too_large")

    def test_unsafe_url_is_marked_and_not_retryable(self):
        from voice import recording

        with mock.patch("voice.url_guard.is_safe_public_url", return_value=(False, "private ip")):
            self.assertFalse(recording.store_recording(self.call, "http://169.254.169.254/x"))
        self.call.refresh_from_db()
        self.assertEqual(self.call.recording_error, "unsafe_url")

    def test_the_source_url_is_persisted_so_twilio_retry_is_possible(self):
        self._store()
        self.call.refresh_from_db()
        self.assertEqual(self.call.recording_source_url, "https://example.com/rec.mp3")

    def test_reconciler_names_a_lost_callback(self):
        from crm.services import reconciliation

        stale = make_call(self.tenant, self.lead, recording_status="pending")
        CallLog.objects.filter(pk=stale.pk).update(
            created_at=timezone.now() - timezone.timedelta(hours=6))
        reconciliation.fail_stuck_pending_recordings()
        stale.refresh_from_db()
        self.assertEqual(stale.recording_status, "failed")
        self.assertEqual(stale.recording_error, "callback_lost")


class RecordingRowFieldsTests(TestCase):
    def test_call_rows_expose_the_lifecycle_without_leaking(self):
        tenant = make_tenant("rec-rows")
        lead = make_lead(tenant, 1)
        make_call(tenant, lead, recording_status="failed", recording_error="download_failed",
                  recording_sha256="a" * 64,
                  recording_source_url="https://secret.example/rec.mp3")

        data = auth_client(tenant.owner).get(reverse("logs-calls")).json()
        row = data["results"][0]
        self.assertEqual(row["recording_error"], "download_failed")
        self.assertEqual(row["recording_error_message"],
                         "Could not download from the provider")
        self.assertTrue(row["recording_retryable"])
        # Checksum PRESENCE only, and never the provider URL.
        self.assertTrue(row["recording_has_checksum"])
        body = str(data)
        self.assertNotIn("a" * 64, body)
        self.assertNotIn("secret.example", body)

    def test_unsafe_url_is_not_retryable(self):
        tenant = make_tenant("rec-rows2")
        lead = make_lead(tenant, 1)
        make_call(tenant, lead, recording_status="failed", recording_error="unsafe_url")
        row = auth_client(tenant.owner).get(reverse("logs-calls")).json()["results"][0]
        self.assertFalse(row["recording_retryable"])


class RecordingRetryTests(TestCase):
    def setUp(self):
        flags.clear_cache()
        self.addCleanup(flags.clear_cache)
        self.tenant = make_tenant("rec-retry")
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead, provider="twilio",
                              recording_status="failed", recording_error="download_failed",
                              recording_source_url="https://example.com/rec.mp3")
        self.client_ = auth_client(self.tenant.owner)

    def url(self, pk=None):
        return reverse("call-recording-retry", args=[pk or self.call.pk])

    def test_happy_path_queues_and_audits(self):
        with mock.patch("voice.recording.retry_store_recording_task.delay") as delay:
            delay.return_value = mock.Mock(id="task-1")
            resp = self.client_.post(self.url(), {}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["queued"])
        self.call.refresh_from_db()
        # Optimistic flip so the UI shows a spinner rather than appearing inert.
        self.assertEqual(self.call.recording_status, "pending")
        self.assertEqual(self.call.recording_error, "")
        self.assertTrue(AuditLog.objects.filter(action="recording.retry").exists())

    def test_unsafe_url_is_409_not_a_silent_no_op(self):
        self.call.recording_error = "unsafe_url"
        self.call.save(update_fields=["recording_error"])
        resp = self.client_.post(self.url(), {}, format="json")
        self.assertEqual(resp.status_code, 409)

    def test_deleted_recording_is_409(self):
        self.call.recording_deleted_at = timezone.now()
        self.call.save(update_fields=["recording_deleted_at"])
        self.assertEqual(self.client_.post(self.url(), {}, format="json").status_code, 409)

    def test_twilio_without_a_source_url_is_refused_up_front(self):
        self.call.recording_source_url = ""
        self.call.recording_url = ""
        self.call.save(update_fields=["recording_source_url", "recording_url"])
        resp = self.client_.post(self.url(), {}, format="json")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["code"], "NO_SOURCE_URL")

    def test_a_live_lease_returns_202_rather_than_a_false_success(self):
        IdempotencyRecord.objects.create(
            tenant=self.tenant, operation="recording:store",
            idempotency_key=f"cl{self.call.pk}", status=IdempotencyStatus.PROCESSING,
            locked_until=timezone.now() + timezone.timedelta(seconds=300),
            expires_at=timezone.now() + timezone.timedelta(days=2))
        resp = self.client_.post(self.url(), {}, format="json")
        self.assertEqual(resp.status_code, 202)
        self.assertFalse(resp.json()["queued"])

    def test_force_resets_the_ledger_and_audits_it(self):
        rec = IdempotencyRecord.objects.create(
            tenant=self.tenant, operation="recording:store",
            idempotency_key=f"cl{self.call.pk}", status=IdempotencyStatus.PROCESSING,
            locked_until=timezone.now() + timezone.timedelta(seconds=300),
            expires_at=timezone.now() + timezone.timedelta(days=2))
        with mock.patch("voice.recording.retry_store_recording_task.delay") as delay:
            delay.return_value = mock.Mock(id="t")
            resp = self.client_.post(self.url(), {"force": True}, format="json")
        self.assertEqual(resp.status_code, 200)
        rec.refresh_from_db()
        self.assertEqual(rec.status, IdempotencyStatus.EXPIRED)
        self.assertTrue(AuditLog.objects.filter(action="recording.idempotency_reset").exists())

    def test_flag_off_refuses(self):
        flags.set_flag("recording_ingestion", False, note="drill")
        flags.clear_cache()
        self.assertEqual(self.client_.post(self.url(), {}, format="json").status_code, 403)

    def test_cross_tenant_is_404(self):
        other = make_tenant("rec-other")
        self.assertEqual(
            auth_client(other.owner).post(self.url(), {}, format="json").status_code, 404)

    def test_already_stored_is_a_no_op(self):
        self.call.recording_file = "recordings/x.mp3"
        self.call.recording_status = "verified"
        self.call.save(update_fields=["recording_file", "recording_status"])
        resp = self.client_.post(self.url(), {}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()["queued"])

    def test_a_failed_row_with_a_stale_file_is_still_retryable(self):
        """Phase 3 remediation S17.

        Verification runs AFTER the file is saved, so a checksum mismatch used to leave a
        FAILED row holding an object. The old guard short-circuited on the file's mere
        presence, so retry answered `{"queued": false, "detail": "already stored"}` for
        precisely the rows the dashboard shows a Retry button on: the operator clicked, got
        a success-shaped response, and nothing happened. New rows no longer reach this
        state; rows already in it must still be recoverable.
        """
        self.call.recording_file = "recordings/stale.mp3"
        self.call.save(update_fields=["recording_file"])
        self.assertEqual(self.call.recording_status, "failed")

        with mock.patch("voice.recording.retry_store_recording_task.delay") as delay:
            delay.return_value = mock.Mock(id="task-retry")
            resp = self.client_.post(self.url(), {}, format="json")

        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["queued"], "retry was a no-op for a failed recording")


class FailedRecordingLeavesNoAudioTests(TestCase):
    """Phase 3 remediation S17 — the invariant is: failed ⇒ nothing playable.

    Without it the dashboard offered an operator a player for audio the system had just
    proven does not match what the carrier sent, and the safe failure reason P3-07 exists
    to show was never rendered.
    """

    def setUp(self):
        self.tenant = make_tenant("rec-verify")
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead, provider="twilio",
                              recording_source_url="https://example.com/rec.mp3")

    def test_a_checksum_mismatch_leaves_no_file_behind(self):
        from django.core.files.base import ContentFile

        from voice import recording as rec

        # Simulate what the store path does: file saved, then verification fails.
        self.call.recording_file.save("x.mp3", ContentFile(b"audio-bytes"), save=False)
        self.call.recording_status = "stored"
        self.call.save()
        self.assertTrue(self.call.recording_file)

        rec._fail_recording(self.call, "checksum_mismatch")

        self.call.refresh_from_db()
        self.assertEqual(self.call.recording_status, "failed")
        self.assertEqual(self.call.recording_error, "checksum_mismatch")
        self.assertFalse(self.call.recording_file,
                         "unverified audio is still attached and would be offered for playback")

    def test_the_reconciler_clears_a_dangling_reference(self):
        from crm.services import reconciliation

        self.call.recording_file = "recordings/gone.mp3"
        self.call.recording_status = "verified"
        self.call.save()

        # DefaultStorage is a lazy proxy with no `exists` attribute of its own — patch the
        # concrete backend it forwards to.
        from django.core.files.storage import FileSystemStorage

        with mock.patch.object(FileSystemStorage, "exists", return_value=False):
            reconciliation.verify_stored_objects(sample=10)

        self.call.refresh_from_db()
        self.assertEqual(self.call.recording_error, "object_missing")
        self.assertFalse(self.call.recording_file,
                         "a pointer to a missing object still reads as a playable recording")

    def test_the_api_row_reports_no_recording_for_a_failed_call(self):
        """What the dashboard actually keys off."""
        self.call.recording_status = "failed"
        self.call.recording_error = "checksum_mismatch"
        self.call.save()
        client = auth_client(self.tenant.owner)
        resp = client.get(reverse("logs-calls"))
        row = next(r for r in resp.json()["results"] if r["id"] == self.call.id)
        self.assertFalse(row["has_recording"])
        self.assertEqual(row["recording_status"], "failed")


class RecordingDeleteTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("rec-del")
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead, recording_status="verified",
                              recording_file="recordings/x.mp3",
                              recording_sha256="b" * 64, transcript="the caller said hello")
        self.staff = make_staff("rec-del-staff")
        self.client_ = auth_client(self.staff)

    def url(self):
        return reverse("call-recording-delete", args=[self.call.pk])

    def test_requires_reason_and_typed_confirmation(self):
        self.assertEqual(self.client_.post(self.url(), {}, format="json").status_code, 400)
        self.assertEqual(
            self.client_.post(self.url(), {"reason": "gdpr"}, format="json").status_code, 400)
        self.assertEqual(
            self.client_.post(self.url(), {"reason": "gdpr", "confirm": "DELETE 999"},
                              format="json").status_code, 400)
        self.call.refresh_from_db()
        self.assertTrue(self.call.recording_file)

    def test_deletes_audio_but_keeps_the_transcript(self):
        with mock.patch.object(CallLog.recording_file.field.storage, "delete"):
            resp = self.client_.post(
                self.url(), {"reason": "erasure request", "confirm": f"DELETE {self.call.pk}"},
                format="json")
        self.assertEqual(resp.status_code, 200)
        self.call.refresh_from_db()
        self.assertFalse(self.call.recording_file)
        self.assertEqual(self.call.recording_status, "deleted")
        self.assertIsNotNone(self.call.recording_deleted_at)
        # The confirmation copy promises the transcript survives — it must.
        self.assertEqual(self.call.transcript, "the caller said hello")

    def test_audits_the_checksum_prefix_not_the_audio(self):
        with mock.patch.object(CallLog.recording_file.field.storage, "delete"):
            self.client_.post(self.url(),
                              {"reason": "erasure", "confirm": f"DELETE {self.call.pk}"},
                              format="json")
        entry = AuditLog.objects.get(action="recording.delete")
        self.assertEqual(entry.metadata["sha256_prefix"], "b" * 12)
        self.assertEqual(entry.metadata["reason"], "erasure")
        self.assertEqual(entry.metadata["previous_status"], "verified")

    def test_second_delete_is_idempotent(self):
        with mock.patch.object(CallLog.recording_file.field.storage, "delete"):
            self.client_.post(self.url(),
                              {"reason": "x", "confirm": f"DELETE {self.call.pk}"},
                              format="json")
            resp = self.client_.post(self.url(),
                                     {"reason": "x", "confirm": f"DELETE {self.call.pk}"},
                                     format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()["deleted"])

    def test_non_staff_cannot_delete(self):
        resp = auth_client(self.tenant.owner).post(
            self.url(), {"reason": "x", "confirm": f"DELETE {self.call.pk}"}, format="json")
        self.assertEqual(resp.status_code, 403)
