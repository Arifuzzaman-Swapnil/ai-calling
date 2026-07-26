"""
Phase 4 API — question builder, sets, and collected answers (P4-09, P4-11, P4-15, P4-16).

Authoring endpoints decide what the AI says to customers, so they are tenant-admin only and
every write is audited; the isolation block at the end pins that a forged id from another
tenant is a 404 on every one of them.
"""
from django.test import TestCase

from api.tests.factories import auth_client, make_call, make_lead, make_tenant, make_user
from intelligence.questions import (
    AIQuestion,
    AnswerStatus,
    AnswerType,
    CallQuestionAnswer,
    QuestionSet,
    QuestionSetItem,
)
from intelligence.services import answers as answer_service
from intelligence.tests.test_questions import make_question
from tenants.models import AuditLog, TenantMembership


def admin_client(tenant):
    user = make_user(f"qadmin_{tenant.slug}")
    TenantMembership.objects.create(tenant=tenant, user=user,
                                    role=TenantMembership.Role.ADMIN)
    return auth_client(user), user


class QuestionCrudTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("qapi-a")
        self.client_api, self.user = admin_client(self.tenant)

    def _create(self, **over):
        body = {"title": "Budget", "internal_key": "budget",
                "question_text": "What's your budget?", "answer_type": "currency"}
        body.update(over)
        return self.client_api.post("/api/settings/questions", body, format="json")

    def test_create_and_list(self):
        self.assertEqual(self._create().status_code, 201)
        rows = self.client_api.get("/api/settings/questions").json()
        self.assertEqual(rows[0]["internal_key"], "budget")
        self.assertEqual(rows[0]["version"], 1)

    def test_create_is_audited(self):
        self._create()
        self.assertTrue(AuditLog.objects.filter(action="question.create").exists())

    def test_key_is_normalised_and_validated(self):
        resp = self._create(internal_key="  My Budget ")
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.json()["internal_key"], "my_budget")

        bad = self._create(internal_key="9lives", title="x")
        self.assertEqual(bad.status_code, 400)
        self.assertIn("lowercase letters", str(bad.json()["internal_key"]))

    def test_duplicate_key_is_rejected(self):
        self._create()
        second = self._create(title="Other")
        self.assertEqual(second.status_code, 400)
        self.assertIn("already in use", str(second.json()["internal_key"]))

    def test_choice_question_needs_options(self):
        resp = self._create(answer_type="single_choice", answer_options=[])
        self.assertEqual(resp.status_code, 400)
        self.assertIn("at least one option", str(resp.json()))

    def test_a_question_asked_on_neither_direction_is_rejected(self):
        resp = self._create(ask_on_inbound=False, ask_on_outbound=False)
        self.assertEqual(resp.status_code, 400)
        self.assertIn("never asked", str(resp.json()))

    def test_invalid_condition_rules_are_rejected_at_authoring_time(self):
        resp = self._create(condition_rules={"source": "answer", "operator": "wat"})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("unknown operator", str(resp.json()["condition_rules"]))

    def test_min_greater_than_max_is_rejected(self):
        resp = self._create(validation_rules={"min": 10, "max": 5})
        self.assertEqual(resp.status_code, 400)

    def test_editing_the_spoken_text_bumps_the_version_and_writes_a_revision(self):
        qid = self._create().json()["id"]
        resp = self.client_api.patch(f"/api/settings/questions/{qid}",
                                     {"question_text": "What price range?"}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["version"], 2)

        history = self.client_api.get(f"/api/settings/questions/{qid}/revisions").json()
        self.assertEqual(history["current_version"], 2)
        self.assertEqual(history["revisions"][0]["question_text"], "What's your budget?")

    def test_a_cosmetic_edit_does_not_bump_the_version(self):
        """Renaming the internal title changes nothing a caller hears."""
        qid = self._create().json()["id"]
        resp = self.client_api.patch(f"/api/settings/questions/{qid}",
                                     {"title": "Budget (renamed)"}, format="json")
        self.assertEqual(resp.json()["version"], 1)

    def test_delete_archives_rather_than_deleting(self):
        qid = self._create().json()["id"]
        self.assertEqual(self.client_api.delete(f"/api/settings/questions/{qid}").status_code,
                         204)
        question = AIQuestion.objects.get(pk=qid)
        self.assertTrue(question.is_archived)
        self.assertFalse(question.is_active)
        self.assertEqual(self.client_api.get("/api/settings/questions").json(), [])
        self.assertEqual(
            len(self.client_api.get("/api/settings/questions?archived=1").json()), 1)

    def test_restore(self):
        qid = self._create().json()["id"]
        self.client_api.delete(f"/api/settings/questions/{qid}")
        resp = self.client_api.post(f"/api/settings/questions/{qid}/restore", {},
                                    format="json")
        self.assertFalse(resp.json()["is_archived"])

    def test_reorder(self):
        first = self._create(internal_key="a", title="A").json()["id"]
        second = self._create(internal_key="b", title="B").json()["id"]
        resp = self.client_api.post("/api/settings/questions/reorder",
                                    {"order": [second, first]}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            [r["id"] for r in self.client_api.get("/api/settings/questions").json()],
            [second, first])

    def test_reorder_rejects_unknown_ids_rather_than_partially_applying(self):
        first = self._create().json()["id"]
        resp = self.client_api.post("/api/settings/questions/reorder",
                                    {"order": [first, 999999]}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["code"], "unknown_question")

    def test_a_non_admin_member_cannot_author(self):
        member = make_user("qmember")
        TenantMembership.objects.create(tenant=self.tenant, user=member,
                                        role=TenantMembership.Role.MEMBER)
        resp = auth_client(member).post("/api/settings/questions",
                                        {"title": "X", "internal_key": "x",
                                         "question_text": "?"}, format="json")
        self.assertEqual(resp.status_code, 403)


class QuestionPreviewTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("qapi-p")
        self.client_api, _ = admin_client(self.tenant)

    def test_preview_returns_every_spoken_variation(self):
        resp = self.client_api.post("/api/settings/questions/preview", {
            "title": "Budget", "internal_key": "budget",
            "question_text": "What's your budget?",
            "spoken_variations": ["Roughly what were you thinking of spending?"],
            "answer_type": "currency",
        }, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.json()["spoken"]), 2)

    def test_preview_runs_a_sample_answer_through_the_real_validator(self):
        resp = self.client_api.post("/api/settings/questions/preview", {
            "title": "Budget", "internal_key": "budget2",
            "question_text": "What's your budget?", "answer_type": "currency",
            "sample_answer": "about 500k",
        }, format="json")
        sample = resp.json()["sample"]
        self.assertTrue(sample["ok"])
        self.assertEqual(sample["normalised"], "500000")
        self.assertTrue(sample["needs_readback"])

    def test_preview_shows_a_rejected_sample_with_the_spoken_prompt(self):
        resp = self.client_api.post("/api/settings/questions/preview", {
            "title": "Email", "internal_key": "email2",
            "question_text": "Email?", "answer_type": "email",
            "sample_answer": "dana at",
        }, format="json")
        sample = resp.json()["sample"]
        self.assertFalse(sample["ok"])
        self.assertIn("spell", sample["message"])

    def test_preview_recognises_a_refusal(self):
        resp = self.client_api.post("/api/settings/questions/preview", {
            "title": "Budget", "internal_key": "budget3",
            "question_text": "Budget?", "answer_type": "currency",
            "sample_answer": "I'd rather not say",
        }, format="json")
        self.assertEqual(resp.json()["sample"]["outcome"], "refused")


class QuestionSetTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("qapi-s")
        self.client_api, _ = admin_client(self.tenant)
        self.q1 = make_question(self.tenant, "budget")
        self.q2 = make_question(self.tenant, "timeline")

    def _set(self, name="Buyer"):
        return self.client_api.post("/api/settings/question-sets",
                                    {"name": name, "kind": "buyer"}, format="json").json()

    def test_create_and_populate(self):
        set_id = self._set()["id"]
        resp = self.client_api.put(
            f"/api/settings/question-sets/{set_id}/items",
            {"items": [{"question": self.q2.id}, {"question": self.q1.id,
                                                  "required_override": True}]},
            format="json")
        self.assertEqual(resp.status_code, 200)
        items = resp.json()["items"]
        self.assertEqual([i["question"]["internal_key"] for i in items],
                         ["timeline", "budget"])
        self.assertTrue(items[1]["is_required"])

    def test_required_override_beats_the_question_default(self):
        self.q1.is_required = True
        self.q1.save(update_fields=["is_required"])
        set_id = self._set()["id"]
        resp = self.client_api.put(
            f"/api/settings/question-sets/{set_id}/items",
            {"items": [{"question": self.q1.id, "required_override": False}]},
            format="json")
        self.assertFalse(resp.json()["items"][0]["is_required"])

    def test_replacing_items_is_atomic_on_unknown_ids(self):
        set_id = self._set()["id"]
        self.client_api.put(f"/api/settings/question-sets/{set_id}/items",
                            {"items": [{"question": self.q1.id}]}, format="json")
        resp = self.client_api.put(f"/api/settings/question-sets/{set_id}/items",
                                   {"items": [{"question": 999999}]}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(QuestionSetItem.objects.filter(question_set_id=set_id).count(), 1,
                         "a rejected replace must not have wiped the existing membership")

    def test_duplicate_copies_membership_and_starts_inactive(self):
        set_id = self._set()["id"]
        self.client_api.put(f"/api/settings/question-sets/{set_id}/items",
                            {"items": [{"question": self.q1.id}]}, format="json")
        resp = self.client_api.post(f"/api/settings/question-sets/{set_id}/duplicate", {},
                                    format="json")
        self.assertEqual(resp.status_code, 201)
        self.assertFalse(resp.json()["is_active"])
        self.assertEqual(resp.json()["question_count"], 1)

    def test_activate_requires_at_least_one_question(self):
        set_id = self._set()["id"]
        resp = self.client_api.post(f"/api/settings/question-sets/{set_id}/activate",
                                    {"active": True}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["code"], "empty_set")

    def test_activate_bumps_the_version(self):
        set_id = self._set()["id"]
        self.client_api.put(f"/api/settings/question-sets/{set_id}/items",
                            {"items": [{"question": self.q1.id}]}, format="json")
        resp = self.client_api.post(f"/api/settings/question-sets/{set_id}/activate",
                                    {"active": True}, format="json")
        self.assertTrue(resp.json()["is_active"])
        self.assertEqual(resp.json()["version"], 2)

    def test_duplicate_name_is_rejected(self):
        self._set("Same")
        resp = self.client_api.post("/api/settings/question-sets", {"name": "Same"},
                                    format="json")
        self.assertEqual(resp.status_code, 400)


class AnswerViewTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("qapi-ans")
        self.client_api, self.user = admin_client(self.tenant)
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead)
        self.question = make_question(self.tenant, "budget",
                                      answer_type=AnswerType.CURRENCY, is_required=True)
        self.required_only = make_question(self.tenant, "timeline", is_required=True)
        answer_service.record_answer(
            question=self.question, call_log=self.call, lead=self.lead, tenant=self.tenant,
            raw_answer="500k", evidence_text="five hundred k", explicitly_confirmed=True)

    def test_lead_answers_lists_with_snapshot_and_evidence(self):
        body = self.client_api.get(f"/api/leads/{self.lead.id}/answers").json()
        row = body["results"][0]
        self.assertEqual(row["question_key"], "budget")
        self.assertEqual(row["normalised_answer"], "500000")
        self.assertIn("five hundred", row["evidence_text"])
        self.assertEqual(row["question_version"], 1)

    def test_unanswered_required_questions_are_surfaced(self):
        body = self.client_api.get(f"/api/leads/{self.lead.id}/answers").json()
        self.assertEqual([q["key"] for q in body["unanswered_required"]], ["timeline"])

    def test_stale_wording_is_flagged(self):
        self.question.question_text = "What price range?"
        self.question.version = 2
        self.question.save()
        row = self.client_api.get(f"/api/leads/{self.lead.id}/answers").json()["results"][0]
        self.assertTrue(row["is_stale_wording"])
        self.assertEqual(row["question_text_snapshot"], "What is your budget?")
        self.assertEqual(row["question_current_text"], "What price range?")

    def test_filter_by_call(self):
        body = self.client_api.get(
            f"/api/leads/{self.lead.id}/answers?call={self.call.id}").json()
        self.assertEqual(len(body["results"]), 1)
        empty = self.client_api.get(
            f"/api/leads/{self.lead.id}/answers?call=999999").json()
        self.assertEqual(empty["results"], [])

    def _answer_id(self):
        return CallQuestionAnswer.objects.get(lead=self.lead, question=self.question).id

    def test_dashboard_correction(self):
        resp = self.client_api.patch(
            f"/api/leads/{self.lead.id}/answers/{self._answer_id()}",
            {"action": "correct", "value": "650k"}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["answer"]["normalised_answer"], "650000")

    def test_dashboard_correction_rejects_an_invalid_value(self):
        resp = self.client_api.patch(
            f"/api/leads/{self.lead.id}/answers/{self._answer_id()}",
            {"action": "correct", "value": "sometime"}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_memory_inclusion_toggle(self):
        resp = self.client_api.patch(
            f"/api/leads/{self.lead.id}/answers/{self._answer_id()}",
            {"action": "memory", "include_in_memory": False}, format="json")
        self.assertFalse(resp.json()["answer"]["include_in_memory"])

    def test_internal_note(self):
        resp = self.client_api.patch(
            f"/api/leads/{self.lead.id}/answers/{self._answer_id()}",
            {"action": "note", "internal_note": "verified by email"}, format="json")
        self.assertEqual(resp.json()["answer"]["internal_note"], "verified by email")

    def test_answer_edits_are_audited(self):
        self.client_api.patch(f"/api/leads/{self.lead.id}/answers/{self._answer_id()}",
                              {"action": "confirm"}, format="json")
        self.assertTrue(AuditLog.objects.filter(action="answer.confirm").exists())

    def test_call_questions_returns_plan_answers_and_completion(self):
        self.call.script = {"question_plan": {
            "to_ask": [{"key": "budget", "text": "Budget?", "required": True}],
            "skipped": [{"key": "timeline", "reason": "already_known", "known_value": "3mo"}],
        }}
        self.call.save(update_fields=["script"])

        body = self.client_api.get(f"/api/calls/{self.call.id}/questions").json()
        self.assertEqual(body["plan"]["to_ask"][0]["key"], "budget")
        self.assertEqual(body["plan"]["skipped"][0]["reason"], "already_known")
        self.assertEqual(len(body["answers"]), 1)
        self.assertEqual(body["completion"]["total"], 1)


class QuestionIsolationTests(TestCase):
    """A forged id from another tenant must be a 404 on every question endpoint."""

    def setUp(self):
        self.t1, self.t2 = make_tenant("qiso-1"), make_tenant("qiso-2")
        self.client1, _ = admin_client(self.t1)

        self.victim_q = make_question(self.t2, "budget")
        self.victim_set = QuestionSet.objects.create(tenant=self.t2, name="Theirs")
        QuestionSetItem.objects.create(question_set=self.victim_set, question=self.victim_q)
        self.victim_lead = make_lead(self.t2, 1)
        self.victim_call = make_call(self.t2, self.victim_lead)
        self.victim_answer = CallQuestionAnswer.objects.create(
            tenant=self.t2, call_log=self.victim_call, lead=self.victim_lead,
            question=self.victim_q, answer_status=AnswerStatus.ANSWERED,
            raw_answer="secret", question_version=1)

    def test_lists_are_scoped(self):
        self.assertEqual(self.client1.get("/api/settings/questions").json(), [])
        self.assertEqual(self.client1.get("/api/settings/question-sets").json(), [])

    def test_cannot_read_or_edit_another_tenants_question(self):
        self.assertEqual(
            self.client1.get(f"/api/settings/questions/{self.victim_q.id}").status_code, 404)
        resp = self.client1.patch(f"/api/settings/questions/{self.victim_q.id}",
                                  {"title": "hijacked"}, format="json")
        self.assertEqual(resp.status_code, 404)
        self.victim_q.refresh_from_db()
        self.assertNotEqual(self.victim_q.title, "hijacked")

    def test_cannot_reorder_another_tenants_questions(self):
        resp = self.client1.post("/api/settings/questions/reorder",
                                 {"order": [self.victim_q.id]}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_cannot_add_another_tenants_question_to_a_set(self):
        own_set = self.client1.post("/api/settings/question-sets", {"name": "Mine"},
                                    format="json").json()
        resp = self.client1.put(f"/api/settings/question-sets/{own_set['id']}/items",
                                {"items": [{"question": self.victim_q.id}]}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["code"], "unknown_question")

    def test_cannot_read_another_tenants_answers(self):
        self.assertEqual(
            self.client1.get(f"/api/leads/{self.victim_lead.id}/answers").status_code, 404)
        self.assertEqual(
            self.client1.get(f"/api/calls/{self.victim_call.id}/questions").status_code, 404)

    def test_cannot_edit_another_tenants_answer(self):
        resp = self.client1.patch(
            f"/api/leads/{self.victim_lead.id}/answers/{self.victim_answer.id}",
            {"action": "confirm"}, format="json")
        self.assertEqual(resp.status_code, 404)

    def test_cannot_duplicate_or_activate_another_tenants_set(self):
        for url in (f"/api/settings/question-sets/{self.victim_set.id}/duplicate",
                    f"/api/settings/question-sets/{self.victim_set.id}/activate"):
            with self.subTest(url=url):
                self.assertEqual(self.client1.post(url, {}, format="json").status_code, 404)

    def test_a_key_may_be_reused_across_tenants(self):
        resp = self.client1.post("/api/settings/questions",
                                 {"title": "Budget", "internal_key": "budget",
                                  "question_text": "?"}, format="json")
        self.assertEqual(resp.status_code, 201)
