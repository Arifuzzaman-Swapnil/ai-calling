"""
Phase 2 (2E) shared-idempotency-platform tests: the acquire/replay/conflict/re-entry contract
plus adoption behavior at the dial chokepoint and the fn booking replay.
"""
from datetime import timedelta
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from crm.models import IdempotencyRecord, IdempotencyStatus, Lead
from crm.services import idempotency


def _tenant(slug):
    from django.contrib.auth.models import User

    from tenants.models import Tenant

    user = User.objects.create_user(username=f"u_{slug}", email=f"{slug}@t.com", password="x")
    return Tenant.objects.create(owner=user, name=slug, slug=slug, status=Tenant.Status.TRIAL)


class AcquireContractTests(TestCase):
    def test_first_request_creates_processing_and_proceeds(self):
        acq = idempotency.acquire("op:test", "k1")
        self.assertTrue(acq.proceed)
        self.assertEqual(acq.record.status, IdempotencyStatus.PROCESSING)

    def test_in_progress_duplicate_does_not_execute(self):
        idempotency.acquire("op:test", "k2")
        dup = idempotency.acquire("op:test", "k2")
        self.assertFalse(dup.proceed)
        self.assertTrue(dup.in_progress)

    def test_succeeded_duplicate_replays_original_result(self):
        acq = idempotency.acquire("op:test", "k3")
        idempotency.mark_succeeded(acq.record, payload={"answer": 42}, response_code=201,
                                   result_type="thing", result_id=7)
        dup = idempotency.acquire("op:test", "k3")
        self.assertTrue(dup.replay)
        self.assertFalse(dup.proceed)
        self.assertEqual(dup.response, {"answer": 42})
        self.assertEqual(dup.response_code, 201)

    def test_same_key_different_payload_conflicts(self):
        acq = idempotency.acquire("op:test", "k4", req_hash=idempotency.request_hash({"a": 1}))
        idempotency.mark_succeeded(acq.record, payload={})
        dup = idempotency.acquire("op:test", "k4", req_hash=idempotency.request_hash({"a": 2}))
        self.assertTrue(dup.conflict)
        self.assertFalse(dup.proceed)
        self.assertFalse(dup.replay)

    def test_failed_retryable_permits_reentry(self):
        acq = idempotency.acquire("op:test", "k5")
        idempotency.mark_failed(acq.record, error_code="TEMP", retryable=True)
        again = idempotency.acquire("op:test", "k5")
        self.assertTrue(again.proceed)
        self.assertEqual(again.record.status, IdempotencyStatus.PROCESSING)

    def test_failed_final_replays_error_and_blocks_reexecution(self):
        acq = idempotency.acquire("op:test", "k6")
        idempotency.mark_failed(acq.record, error_code="PERM", retryable=False,
                                response_code=409, payload={"error": "no"})
        dup = idempotency.acquire("op:test", "k6")
        self.assertTrue(dup.failed_final)
        self.assertFalse(dup.proceed)
        self.assertEqual(dup.error_code, "PERM")

    def test_expired_processing_lease_permits_reentry(self):
        acq = idempotency.acquire("op:test", "k7", lease_seconds=60)
        IdempotencyRecord.objects.filter(pk=acq.record.pk).update(
            locked_until=timezone.now() - timedelta(seconds=1))
        stolen = idempotency.acquire("op:test", "k7")
        self.assertTrue(stolen.proceed)  # crashed holder — lease expired, re-entry wins

    def test_prune_removes_only_expired_records(self):
        a = idempotency.acquire("op:test", "k8")
        idempotency.mark_succeeded(a.record)
        IdempotencyRecord.objects.filter(pk=a.record.pk).update(
            expires_at=timezone.now() - timedelta(days=1))
        idempotency.acquire("op:test", "k9")  # fresh — must survive
        removed = idempotency.prune_expired()
        self.assertEqual(removed, 1)
        self.assertFalse(IdempotencyRecord.objects.filter(idempotency_key="k8").exists())
        self.assertTrue(IdempotencyRecord.objects.filter(idempotency_key="k9").exists())


class DialChokepointIdempotencyTests(TestCase):
    """trigger_outbound_call: one dial per (lead, attempt) — the duplicate replays/refuses."""

    def setUp(self):
        self.tenant = _tenant("dial")
        self.lead = Lead.objects.create(tenant=self.tenant, phone="+15550301111",
                                        voice_consent=True)

    def test_duplicate_trigger_same_attempt_dials_once(self):
        from crm.services.retell import trigger_outbound_call

        with mock.patch("crm.services.retell._dispatch_outbound_call",
                        return_value={"started": True, "reason": "ok", "call_id": "c1"}) as d:
            first = trigger_outbound_call(self.lead)
            second = trigger_outbound_call(self.lead)  # same call_attempts → same key
        self.assertEqual(d.call_count, 1)
        self.assertTrue(first["started"])
        # The duplicate replays the ORIGINAL result — deterministic, no second dial.
        self.assertEqual(second.get("call_id"), "c1")

    def test_next_attempt_gets_a_fresh_key(self):
        from crm.services.retell import trigger_outbound_call

        with mock.patch("crm.services.retell._dispatch_outbound_call",
                        return_value={"started": True, "reason": "ok", "call_id": "c1"}) as d:
            trigger_outbound_call(self.lead)
            self.lead.call_attempts = 1  # dial-time increment (normally done by the dialer)
            self.lead.save(update_fields=["call_attempts"])
            trigger_outbound_call(self.lead)
        self.assertEqual(d.call_count, 2)

    def test_policy_refusal_is_retryable_not_cached(self):
        from crm.services.retell import trigger_outbound_call

        with mock.patch("crm.services.retell._dispatch_outbound_call",
                        return_value={"started": False, "reason": "no voice consent"}):
            trigger_outbound_call(self.lead)
        # Consent granted a moment later → the SAME attempt may proceed again.
        with mock.patch("crm.services.retell._dispatch_outbound_call",
                        return_value={"started": True, "reason": "ok", "call_id": "c2"}) as d:
            result = trigger_outbound_call(self.lead)
        self.assertTrue(result["started"])
        self.assertEqual(d.call_count, 1)
