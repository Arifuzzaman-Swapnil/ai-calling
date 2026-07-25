"""
Phase 3, P3-05 — dead-letter queue.

The two assertions that carry the most weight:
  * a double-clicked replay dispatches EXACTLY ONCE (the conditional-UPDATE claim), and
  * args/kwargs are redacted before they leave the server — `send_sms_task` args carry a ctx
    dict with first_name, manage_url and meet_link.
"""
from unittest import mock

from django.test import TestCase
from django.urls import reverse

from api.tests.factories import auth_client, make_staff, make_tenant, make_user
from crm.models import DeadLetter
from crm.services import dead_letters
from tenants import flags
from tenants.models import AuditLog


def _dl(tenant=None, **over):
    defaults = dict(
        tenant=tenant, task_name="crm.tasks.send_sms_task", task_id="t-1",
        args=[7, "confirmation", {"first_name": "Ada", "manage_url": "https://x/m/abc"}, 3],
        kwargs={"note": "call +15550101234 or ada@example.test"},
        error_code="ConnectionError", error_category="TEMPORARY_EXTERNAL_FAILURE",
        error_message="failed to reach +15550101234", correlation_id="cid-abc123",
    )
    defaults.update(over)
    return DeadLetter.objects.create(**defaults)


class ReplayIdempotencyTests(TestCase):
    """The core guarantee: exactly one caller can win the PENDING → REPLAYED transition."""

    def setUp(self):
        flags.clear_cache()
        self.addCleanup(flags.clear_cache)
        self.tenant = make_tenant("dl-idem")

    def test_double_replay_dispatches_exactly_once(self):
        dl = _dl(self.tenant)
        with mock.patch.object(dead_letters, "resolve_task") as resolve:
            task = mock.Mock()
            task.apply_async.return_value = mock.Mock(id="task-1")
            resolve.return_value = task

            first = dead_letters.replay(dl)
            second = dead_letters.replay(DeadLetter.objects.get(pk=dl.pk))

        self.assertTrue(first.ok)
        self.assertFalse(second.ok)
        self.assertEqual(second.detail, "not pending")
        self.assertEqual(task.apply_async.call_count, 1)

    def test_replay_uses_a_deterministic_task_id(self):
        dl = _dl(self.tenant)
        with mock.patch.object(dead_letters, "resolve_task") as resolve:
            task = mock.Mock()
            task.apply_async.return_value = mock.Mock(id="task-1")
            resolve.return_value = task
            dead_letters.replay(dl)
        self.assertEqual(task.apply_async.call_args.kwargs["task_id"], f"dlreplay:{dl.pk}:1")

    def test_unknown_task_reverts_to_pending_without_dispatching(self):
        dl = _dl(self.tenant)
        with mock.patch.object(dead_letters, "resolve_task", return_value=None):
            outcome = dead_letters.replay(dl)
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.detail, "unknown task")
        dl.refresh_from_db()
        self.assertEqual(dl.status, DeadLetter.Status.PENDING)
        self.assertEqual(dl.replay_count, 0)  # the increment is rolled back too

    def test_dispatch_failure_reverts_to_pending(self):
        dl = _dl(self.tenant)
        with mock.patch.object(dead_letters, "resolve_task") as resolve:
            task = mock.Mock()
            task.apply_async.side_effect = RuntimeError("broker down")
            resolve.return_value = task
            outcome = dead_letters.replay(dl)
        self.assertFalse(outcome.ok)
        dl.refresh_from_db()
        self.assertEqual(dl.status, DeadLetter.Status.PENDING)

    def test_replay_is_refused_while_the_emergency_stop_is_engaged(self):
        """A stop that a replay can defeat is not a stop."""
        flags.set_flag(flags.EMERGENCY_STOP, True, note="drill")
        flags.clear_cache()
        dl = _dl(self.tenant)
        with mock.patch.object(dead_letters, "resolve_task") as resolve:
            outcome = dead_letters.replay(dl)
        self.assertFalse(outcome.ok)
        self.assertIn("emergency stop", outcome.detail)
        resolve.assert_not_called()

    def test_replay_writes_an_audit_row(self):
        dl = _dl(self.tenant)
        with mock.patch.object(dead_letters, "resolve_task") as resolve:
            task = mock.Mock()
            task.apply_async.return_value = mock.Mock(id="task-1")
            resolve.return_value = task
            dead_letters.replay(dl, source="cli")
        entry = AuditLog.objects.get(action="deadletter.replay")
        self.assertEqual(entry.metadata["source"], "cli")
        self.assertEqual(entry.metadata["task_name"], "crm.tasks.send_sms_task")


class DeadLetterApiTests(TestCase):
    def setUp(self):
        flags.clear_cache()
        self.addCleanup(flags.clear_cache)
        self.tenant = make_tenant("dl-api")
        self.staff = make_staff("dl-staff")
        self.client_ = auth_client(self.staff)
        self.dl = _dl(self.tenant)

    def test_list_redacts_the_error_message(self):
        body = self.client_.get(reverse("dead-letters")).content.decode()
        self.assertNotIn("+15550101234", body)

    def test_detail_redacts_args_and_kwargs(self):
        """send_sms_task args carry first_name / manage_url; kwargs here carry a phone+email."""
        resp = self.client_.get(reverse("dead-letter-detail", args=[self.dl.id]))
        body = resp.content.decode()
        self.assertNotIn("+15550101234", body)
        self.assertNotIn("ada@example.test", body)
        # …but the structure is still there for debugging.
        self.assertIn("confirmation", resp.json()["args"])

    def test_list_filters_narrow(self):
        _dl(self.tenant, task_name="crm.tasks.send_email_task", error_code="SMTPException")
        url = reverse("dead-letters")
        self.assertEqual(self.client_.get(url).json()["count"], 2)
        self.assertEqual(
            self.client_.get(url, {"task_name": "crm.tasks.send_email_task"}).json()["count"], 1)
        self.assertEqual(self.client_.get(url, {"error_code": "ConnectionError"}).json()["count"], 1)
        self.assertEqual(self.client_.get(url, {"correlation_id": "cid-abc123"}).json()["count"], 2)
        self.assertEqual(self.client_.get(url, {"q": "send_email"}).json()["count"], 1)

    def test_platform_rows_are_filterable_with_the_none_sentinel(self):
        _dl(None, task_name="crm.tasks.reconcile_task")   # beat job, tenant is NULL
        url = reverse("dead-letters")
        self.assertEqual(self.client_.get(url, {"tenant_id": "none"}).json()["count"], 1)
        self.assertEqual(
            self.client_.get(url, {"tenant_id": str(self.tenant.id)}).json()["count"], 1)

    def test_status_facets_ignore_the_status_filter(self):
        """Otherwise every tab would show the active tab's own count."""
        _dl(self.tenant, status=DeadLetter.Status.DISCARDED)
        data = self.client_.get(reverse("dead-letters"), {"status": "pending"}).json()
        self.assertEqual(data["count"], 1)                       # the page respects it…
        self.assertEqual(data["facets"]["statuses"]["pending"], 1)
        self.assertEqual(data["facets"]["statuses"]["discarded"], 1)   # …the tabs do not

    def test_replay_endpoint_is_409_on_a_second_attempt(self):
        url = reverse("dead-letter-replay", args=[self.dl.id])
        with mock.patch.object(dead_letters, "resolve_task") as resolve:
            task = mock.Mock()
            task.apply_async.return_value = mock.Mock(id="task-1")
            resolve.return_value = task
            self.assertEqual(self.client_.post(url).status_code, 200)
            # A refused replay must be distinguishable from a successful one.
            self.assertEqual(self.client_.post(url).status_code, 409)
            self.assertEqual(task.apply_async.call_count, 1)

    def test_discard_records_who_and_why(self):
        resp = self.client_.post(reverse("dead-letter-discard", args=[self.dl.id]),
                                 {"note": "duplicate of #12"}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.dl.refresh_from_db()
        self.assertEqual(self.dl.status, DeadLetter.Status.DISCARDED)
        self.assertEqual(self.dl.reviewed_by, self.staff)
        self.assertEqual(self.dl.review_note, "duplicate of #12")

    def test_review_requires_a_note(self):
        url = reverse("dead-letter-review", args=[self.dl.id])
        self.assertEqual(self.client_.post(url, {}, format="json").status_code, 400)
        self.assertEqual(
            self.client_.post(url, {"note": "known carrier blip"}, format="json").status_code, 200)
        self.dl.refresh_from_db()
        # Review records triage WITHOUT changing status — the state operators actually need.
        self.assertEqual(self.dl.status, DeadLetter.Status.PENDING)
        self.assertEqual(self.dl.review_note, "known carrier blip")

    def test_bulk_requires_the_exact_typed_confirmation(self):
        other = _dl(self.tenant)
        url = reverse("dead-letters-bulk")
        ids = [self.dl.id, other.id]

        self.assertEqual(
            self.client_.post(url, {"action": "discard", "ids": ids}, format="json").status_code, 400)
        self.assertEqual(
            self.client_.post(url, {"action": "discard", "ids": ids, "confirm": "DISCARD 3"},
                              format="json").status_code, 400)
        self.assertEqual(DeadLetter.objects.filter(status="discarded").count(), 0)

        resp = self.client_.post(url, {"action": "discard", "ids": ids, "confirm": "DISCARD 2"},
                                 format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["applied"], 2)

    def test_bulk_reports_partial_failure_rather_than_refusing_everything(self):
        good = _dl(self.tenant)
        already = _dl(self.tenant, status=DeadLetter.Status.DISCARDED)
        with mock.patch.object(dead_letters, "resolve_task") as resolve:
            task = mock.Mock()
            task.apply_async.return_value = mock.Mock(id="t")
            resolve.return_value = task
            resp = self.client_.post(
                reverse("dead-letters-bulk"),
                {"action": "replay", "ids": [good.id, already.id], "confirm": "REPLAY 2"},
                format="json")
        data = resp.json()
        self.assertEqual(data["requested"], 2)
        self.assertEqual(data["applied"], 1)          # one succeeded, one refused
        self.assertEqual(len(data["results"]), 2)

    def test_bulk_is_capped(self):
        resp = self.client_.post(reverse("dead-letters-bulk"),
                                 {"action": "replay", "ids": list(range(1, 300)),
                                  "confirm": "REPLAY 299"}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_bulk_writes_one_summary_audit_row(self):
        self.client_.post(reverse("dead-letters-bulk"),
                          {"action": "discard", "ids": [self.dl.id], "confirm": "DISCARD 1"},
                          format="json")
        entry = AuditLog.objects.get(action="deadletter.bulk_discard")
        self.assertEqual(entry.metadata["applied"], 1)

    def test_non_staff_is_forbidden_everywhere(self):
        client = auth_client(make_user("dl-pleb"))
        self.assertEqual(client.get(reverse("dead-letters")).status_code, 403)
        self.assertEqual(
            client.get(reverse("dead-letter-detail", args=[self.dl.id])).status_code, 403)
        self.assertEqual(
            client.post(reverse("dead-letter-replay", args=[self.dl.id])).status_code, 403)
        self.assertEqual(client.post(reverse("dead-letters-bulk"), {}, format="json").status_code, 403)


class ReplayCommandTests(TestCase):
    """The CLI shares the service, so it finally writes audit rows too."""

    def setUp(self):
        flags.clear_cache()
        self.addCleanup(flags.clear_cache)
        self.tenant = make_tenant("dl-cli")

    def test_command_replay_writes_audit(self):
        from django.core.management import call_command

        dl = _dl(self.tenant)
        with mock.patch.object(dead_letters, "resolve_task") as resolve:
            task = mock.Mock()
            task.apply_async.return_value = mock.Mock(id="t")
            resolve.return_value = task
            call_command("replay_dead_letters", "--id", str(dl.id))

        entry = AuditLog.objects.get(action="deadletter.replay")
        self.assertEqual(entry.metadata["source"], "cli")

    def test_command_refuses_a_large_batch_without_yes(self):
        from django.core.management import call_command

        for _ in range(12):
            _dl(self.tenant)
        with mock.patch.object(dead_letters, "resolve_task") as resolve:
            call_command("replay_dead_letters", "--task", "crm.tasks.send_sms_task")
            resolve.assert_not_called()
        self.assertEqual(DeadLetter.objects.filter(status="pending").count(), 12)


class ErrorCategoryTests(TestCase):
    def test_categorize_maps_common_failures(self):
        from api.errors import ErrorCategory, categorize

        self.assertEqual(categorize(TimeoutError("x")), ErrorCategory.TEMPORARY_EXTERNAL_FAILURE)
        self.assertEqual(categorize(ConnectionError("x")), ErrorCategory.TEMPORARY_EXTERNAL_FAILURE)
        self.assertEqual(categorize(ValueError("x")), ErrorCategory.VALIDATION_ERROR)
        self.assertEqual(categorize(None), "")
        # Anything unanticipated is an internal bug — the honest default.
        self.assertEqual(categorize(RuntimeError("x")), ErrorCategory.INTERNAL_BUG)

    def test_categorize_never_reads_the_message(self):
        """A message can carry PII; only the class name is inspected."""
        from api.errors import ErrorCategory, categorize

        self.assertEqual(categorize(RuntimeError("RateLimit for +15551234567")),
                         ErrorCategory.INTERNAL_BUG)
