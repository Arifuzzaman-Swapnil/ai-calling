"""
Phase 4 API — lead facts, memory timeline, review queue, campaigns.

Half of this file is tenant isolation (P9-01 in miniature). Every one of these endpoints
takes an id from the URL, and an id from a URL is attacker-controlled: the tests below pin
that a forged id from another tenant is a 404, never another tenant's relationship history.
"""
from django.test import TestCase

from api.tests.factories import auth_client, make_call, make_lead, make_tenant, make_user
from crm.models import Campaign
from intelligence.models import (
    FactCategory,
    FactStatus,
    LeadFact,
    MemoryReviewItem,
    ReviewStatus,
)
from intelligence.services import facts, snapshots
from tenants.models import AuditLog, TenantMembership


def _admin_client(tenant):
    """A tenant-ADMIN client — the fact-mutating endpoints sit behind IsTenantAdmin."""
    user = make_user(f"admin_{tenant.slug}")
    TenantMembership.objects.create(tenant=tenant, user=user,
                                    role=TenantMembership.Role.ADMIN)
    return auth_client(user), user


class LeadFactsApiTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("api-a")
        self.client_api, self.user = _admin_client(self.tenant)
        self.lead = make_lead(self.tenant, 1, message="Wants a 3-bed in Queens")
        self.call = make_call(self.tenant, self.lead)
        self.fact, _ = facts.record_fact(
            lead=self.lead, tenant=self.tenant, fact_key="budget.max", value="700k",
            category=FactCategory.BUDGET, source_call=self.call,
            evidence_text="up to seven hundred k", confidence=0.9,
            explicitly_confirmed=True,
        )

    def test_list_returns_active_facts_with_evidence_and_citation(self):
        resp = self.client_api.get(f"/api/leads/{self.lead.id}/facts")
        self.assertEqual(resp.status_code, 200)
        row = resp.json()["facts"][0]
        self.assertEqual(row["fact_key"], "budget.max")
        self.assertEqual(row["label"], "budget up to")
        self.assertEqual(row["source_call_id"], self.call.id)
        self.assertIn("seven hundred", row["evidence_text"])
        self.assertTrue(row["explicitly_confirmed"])

    def test_history_flag_includes_superseded_rows(self):
        facts.correct_fact(lead=self.lead, fact_key="budget.max", value="650k",
                           evidence_text="actually six fifty", category=FactCategory.BUDGET)

        without = self.client_api.get(f"/api/leads/{self.lead.id}/facts").json()["facts"]
        self.assertEqual(len(without), 1)

        with_history = self.client_api.get(
            f"/api/leads/{self.lead.id}/facts?history=1").json()["facts"]
        self.assertEqual(len(with_history), 2)
        self.assertIn(FactStatus.SUPERSEDED, [r["status"] for r in with_history])

    def test_snapshots_are_included(self):
        snapshots.capture_first_interaction(self.lead)
        snapshots.refresh_latest(self.lead, call=self.call)
        body = self.client_api.get(f"/api/leads/{self.lead.id}/facts").json()
        self.assertIn("Queens", body["first_interaction"]["original_message"])
        self.assertIsNotNone(body["latest_interaction"])

    def test_category_filter(self):
        facts.record_fact(lead=self.lead, tenant=self.tenant, fact_key="timeline",
                          value="3 months", category=FactCategory.TIMELINE,
                          evidence_text="three months", confidence=0.9)
        rows = self.client_api.get(
            f"/api/leads/{self.lead.id}/facts?category=timeline").json()["facts"]
        self.assertEqual([r["fact_key"] for r in rows], ["timeline"])


class LeadFactMutationTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("api-b")
        self.client_api, self.user = _admin_client(self.tenant)
        self.lead = make_lead(self.tenant, 1)
        self.fact, _ = facts.record_fact(
            lead=self.lead, tenant=self.tenant, fact_key="timeline", value="3 months",
            category=FactCategory.TIMELINE, evidence_text="three months", confidence=0.6,
        )

    def _patch(self, payload, fact_id=None):
        return self.client_api.patch(
            f"/api/leads/{self.lead.id}/facts/{fact_id or self.fact.id}",
            payload, format="json")

    def test_confirm(self):
        resp = self._patch({"action": "confirm", "evidence": "yes, three months"})
        self.assertEqual(resp.status_code, 200)
        self.fact.refresh_from_db()
        self.assertTrue(self.fact.explicitly_confirmed)

    def test_correct_supersedes_and_returns_the_new_fact(self):
        resp = self._patch({"action": "correct", "value": "2 months",
                            "evidence": "they emailed to say two months"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["fact"]["normalised_value"], "2 months")
        self.fact.refresh_from_db()
        self.assertEqual(self.fact.status, FactStatus.SUPERSEDED)

    def test_correct_without_a_value_is_rejected(self):
        resp = self._patch({"action": "correct", "evidence": "x"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["code"], "missing_value")

    def test_retract(self):
        resp = self._patch({"action": "retract", "reason": "wrong person"})
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.json()["fact"])
        self.fact.refresh_from_db()
        self.assertEqual(self.fact.status, FactStatus.RETRACTED)

    def test_unknown_action_is_rejected(self):
        self.assertEqual(self._patch({"action": "delete"}).status_code, 400)

    def test_unknown_fact_is_404(self):
        self.assertEqual(self._patch({"action": "confirm"}, fact_id=999999).status_code, 404)

    def test_every_mutation_is_audited_with_old_and_new(self):
        self._patch({"action": "correct", "value": "2 months", "evidence": "two months"})
        entry = AuditLog.objects.filter(action="lead.fact_corrected").first()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.metadata["old"], "3 months")
        self.assertEqual(entry.metadata["new"], "2 months")
        self.assertEqual(entry.actor_id, self.user.id)

    def test_a_dashboard_correction_outranks_a_confirmed_value(self):
        """A human editing the record IS the authority — this must not go to review."""
        facts.record_fact(lead=self.lead, tenant=self.tenant, fact_key="identity.email",
                          value="old@example.test", category=FactCategory.IDENTITY,
                          evidence_text="o-l-d at example, correct", confidence=0.95,
                          explicitly_confirmed=True)
        confirmed = LeadFact.objects.get(lead=self.lead, fact_key="identity.email",
                                         status=FactStatus.ACTIVE)
        resp = self._patch({"action": "correct", "value": "new@example.test"},
                           fact_id=confirmed.id)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["fact"]["normalised_value"], "new@example.test")
        self.assertFalse(MemoryReviewItem.objects.filter(lead=self.lead).exists())

    def test_a_non_admin_member_cannot_mutate_facts(self):
        member = make_user("member-b")
        TenantMembership.objects.create(tenant=self.tenant, user=member,
                                        role=TenantMembership.Role.MEMBER)
        resp = auth_client(member).patch(
            f"/api/leads/{self.lead.id}/facts/{self.fact.id}",
            {"action": "confirm"}, format="json")
        self.assertEqual(resp.status_code, 403)


class MemoryTimelineApiTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("api-c")
        self.client_api, _ = _admin_client(self.tenant)
        self.lead = make_lead(self.tenant, 1)
        self.call = make_call(self.tenant, self.lead)
        facts.record_fact(lead=self.lead, tenant=self.tenant, fact_key="timeline",
                          value="3 months", category=FactCategory.TIMELINE,
                          source_call=self.call, evidence_text="three months",
                          confidence=0.9, explicitly_confirmed=True)
        facts.correct_fact(lead=self.lead, fact_key="timeline", value="1 month",
                           evidence_text="actually one month", source_call=self.call,
                           category=FactCategory.TIMELINE)

    def test_timeline_lists_events_newest_first(self):
        body = self.client_api.get(f"/api/leads/{self.lead.id}/memory").json()
        self.assertGreaterEqual(body["count"], 2)
        self.assertEqual(body["results"][0]["event_type"], "fact_corrected")

    def test_correction_event_exposes_old_and_new(self):
        body = self.client_api.get(f"/api/leads/{self.lead.id}/memory").json()
        payload = body["results"][0]["payload"]
        self.assertEqual(payload["old"], "3 months")
        self.assertEqual(payload["new"], "1 month")

    def test_filter_by_event_type(self):
        body = self.client_api.get(
            f"/api/leads/{self.lead.id}/memory?event_type=fact_added").json()
        self.assertTrue(all(r["event_type"] == "fact_added" for r in body["results"]))

    def test_filter_by_call(self):
        body = self.client_api.get(
            f"/api/leads/{self.lead.id}/memory?call={self.call.id}").json()
        self.assertTrue(all(r["call_id"] == self.call.id for r in body["results"]))

    def test_pagination_caps_the_page_size(self):
        body = self.client_api.get(f"/api/leads/{self.lead.id}/memory?limit=9999").json()
        self.assertLessEqual(body["limit"], 200)


class ReviewQueueApiTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("api-d")
        self.client_api, self.user = _admin_client(self.tenant)
        self.lead = make_lead(self.tenant, 1)
        facts.record_fact(lead=self.lead, tenant=self.tenant, fact_key="identity.email",
                          value="real@example.test", category=FactCategory.IDENTITY,
                          evidence_text="r-e-a-l at example, yes", confidence=0.95,
                          explicitly_confirmed=True)
        facts.record_fact(lead=self.lead, tenant=self.tenant, fact_key="identity.email",
                          value="guess@example.test", category=FactCategory.IDENTITY,
                          evidence_text="maybe guess at example", confidence=0.4)
        self.item = MemoryReviewItem.objects.get(lead=self.lead)

    def test_queue_lists_open_items_with_the_conflicting_value(self):
        body = self.client_api.get("/api/review-queue").json()
        self.assertEqual(body["count"], 1)
        row = body["results"][0]
        self.assertEqual(row["conflicting"]["value"], "real@example.test")
        self.assertEqual(row["proposed"]["value"], "guess@example.test")
        self.assertEqual(row["lead"]["id"], self.lead.id)

    def test_accept_writes_the_fact(self):
        resp = self.client_api.post(f"/api/review-queue/{self.item.id}/resolve",
                                    {"accept": True, "note": "checked with the caller"},
                                    format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["fact"]["normalised_value"], "guess@example.test")
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, ReviewStatus.ACCEPTED)
        self.assertEqual(self.item.resolved_by_id, self.user.id)

    def test_reject_changes_nothing_on_the_lead(self):
        resp = self.client_api.post(f"/api/review-queue/{self.item.id}/resolve",
                                    {"accept": False, "note": "misheard"}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.json()["fact"])
        self.assertEqual(facts.fact_map(self.lead)["identity.email"].normalised_value,
                         "real@example.test")

    def test_accept_with_an_edited_value(self):
        self.client_api.post(f"/api/review-queue/{self.item.id}/resolve",
                             {"accept": True, "value": "fixed@example.test"}, format="json")
        self.assertEqual(facts.fact_map(self.lead)["identity.email"].normalised_value,
                         "fixed@example.test")

    def test_resolving_twice_conflicts(self):
        self.client_api.post(f"/api/review-queue/{self.item.id}/resolve",
                             {"accept": True}, format="json")
        second = self.client_api.post(f"/api/review-queue/{self.item.id}/resolve",
                                      {"accept": True}, format="json")
        self.assertEqual(second.status_code, 409)

    def test_non_admin_cannot_resolve(self):
        member = make_user("member-d")
        TenantMembership.objects.create(tenant=self.tenant, user=member,
                                        role=TenantMembership.Role.MEMBER)
        resp = auth_client(member).post(f"/api/review-queue/{self.item.id}/resolve",
                                        {"accept": True}, format="json")
        self.assertEqual(resp.status_code, 403)


class CampaignApiTests(TestCase):
    def setUp(self):
        self.tenant = make_tenant("api-e")
        self.client_api, _ = _admin_client(self.tenant)

    def test_create_list_and_count_leads(self):
        resp = self.client_api.post("/api/settings/campaigns",
                                    {"name": "Spring 2026"}, format="json")
        self.assertEqual(resp.status_code, 201)
        campaign = Campaign.objects.get(tenant=self.tenant)
        make_lead(self.tenant, 1, campaign=campaign)

        rows = self.client_api.get("/api/settings/campaigns").json()
        self.assertEqual(rows[0]["name"], "Spring 2026")
        self.assertEqual(rows[0]["lead_count"], 1)

    def test_create_is_audited(self):
        self.client_api.post("/api/settings/campaigns", {"name": "Audited"}, format="json")
        self.assertTrue(AuditLog.objects.filter(action="campaign.create").exists())

    def test_duplicate_name_is_a_clean_400_not_a_500(self):
        """Reusing a name is an ordinary user action — it must not surface the DB's
        IntegrityError as "something went wrong on our side"."""
        self.client_api.post("/api/settings/campaigns", {"name": "Dupe"}, format="json")
        second = self.client_api.post("/api/settings/campaigns", {"name": "Dupe"},
                                      format="json")
        self.assertEqual(second.status_code, 400)
        self.assertIn("already exists", str(second.json()["name"]))

    def test_duplicate_check_is_case_insensitive(self):
        self.client_api.post("/api/settings/campaigns", {"name": "Spring"}, format="json")
        second = self.client_api.post("/api/settings/campaigns", {"name": "  spring "},
                                      format="json")
        self.assertEqual(second.status_code, 400)

    def test_a_name_may_be_reused_by_a_different_tenant(self):
        other = make_tenant("api-e2")
        other_client, _ = _admin_client(other)
        self.client_api.post("/api/settings/campaigns", {"name": "Shared"}, format="json")
        resp = other_client.post("/api/settings/campaigns", {"name": "Shared"},
                                 format="json")
        self.assertEqual(resp.status_code, 201)

    def test_renaming_a_campaign_to_its_own_name_is_allowed(self):
        self.client_api.post("/api/settings/campaigns", {"name": "Keep"}, format="json")
        campaign = Campaign.objects.get(tenant=self.tenant, name="Keep")
        resp = self.client_api.patch(f"/api/settings/campaigns/{campaign.id}",
                                     {"name": "Keep", "description": "edited"},
                                     format="json")
        self.assertEqual(resp.status_code, 200)

    def test_deleting_a_campaign_keeps_its_leads(self):
        self.client_api.post("/api/settings/campaigns", {"name": "Retired"}, format="json")
        campaign = Campaign.objects.get(tenant=self.tenant)
        lead = make_lead(self.tenant, 2, campaign=campaign)

        resp = self.client_api.delete(f"/api/settings/campaigns/{campaign.id}")
        self.assertEqual(resp.status_code, 204)
        lead.refresh_from_db()
        self.assertIsNone(lead.campaign_id)


class TenantIsolationTests(TestCase):
    """A forged id from another tenant must be a 404, never a leak."""

    def setUp(self):
        self.t1, self.t2 = make_tenant("iso-api-1"), make_tenant("iso-api-2")
        self.client1, _ = _admin_client(self.t1)
        self.victim = make_lead(self.t2, 1, message="Other tenant's enquiry")
        self.victim_fact, _ = facts.record_fact(
            lead=self.victim, tenant=self.t2, fact_key="budget.max", value="900k",
            category=FactCategory.BUDGET, evidence_text="nine hundred", confidence=0.9,
            explicitly_confirmed=True,
        )
        facts.record_fact(lead=self.victim, tenant=self.t2, fact_key="budget.max",
                          value="100k", category=FactCategory.BUDGET,
                          evidence_text="mumble", confidence=0.3)
        self.victim_item = MemoryReviewItem.objects.get(lead=self.victim)
        self.victim_campaign = Campaign.objects.create(tenant=self.t2, name="Theirs")

    def test_cannot_read_another_tenants_facts(self):
        self.assertEqual(
            self.client1.get(f"/api/leads/{self.victim.id}/facts").status_code, 404)

    def test_cannot_read_another_tenants_timeline(self):
        self.assertEqual(
            self.client1.get(f"/api/leads/{self.victim.id}/memory").status_code, 404)

    def test_cannot_mutate_another_tenants_fact(self):
        resp = self.client1.patch(
            f"/api/leads/{self.victim.id}/facts/{self.victim_fact.id}",
            {"action": "confirm"}, format="json")
        self.assertEqual(resp.status_code, 404)
        self.victim_fact.refresh_from_db()
        self.assertEqual(self.victim_fact.normalised_value, "900000")

    def test_review_queue_shows_only_own_tenant(self):
        body = self.client1.get("/api/review-queue").json()
        self.assertEqual(body["count"], 0)

    def test_cannot_resolve_another_tenants_review_item(self):
        resp = self.client1.post(f"/api/review-queue/{self.victim_item.id}/resolve",
                                 {"accept": True}, format="json")
        self.assertEqual(resp.status_code, 404)
        self.victim_item.refresh_from_db()
        self.assertEqual(self.victim_item.status, ReviewStatus.OPEN)

    def test_campaign_list_is_scoped(self):
        self.assertEqual(self.client1.get("/api/settings/campaigns").json(), [])

    def test_cannot_delete_another_tenants_campaign(self):
        resp = self.client1.delete(f"/api/settings/campaigns/{self.victim_campaign.id}")
        self.assertEqual(resp.status_code, 404)
        self.assertTrue(Campaign.objects.filter(id=self.victim_campaign.id).exists())

    def test_anonymous_access_is_refused_everywhere(self):
        from rest_framework.test import APIClient

        anon = APIClient()
        for url in (f"/api/leads/{self.victim.id}/facts",
                    f"/api/leads/{self.victim.id}/memory",
                    "/api/review-queue",
                    "/api/settings/campaigns"):
            with self.subTest(url=url):
                self.assertIn(anon.get(url).status_code, (401, 403))
