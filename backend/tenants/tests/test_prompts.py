"""Prompt versioning + A/B management API (admin only)."""
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APITestCase

from crm.models import AgentPrompt, CallAnalysis, CallLog, Disposition, Lead
from tenants.models import Tenant, TenantConfig, TenantMembership
from voice import agent, state as state_mod, tenancy


class PromptVersioningTests(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create(username="owner1")
        self.tenant = Tenant.objects.create(owner=self.owner, name="T", slug="t-prompts")
        TenantConfig.objects.create(tenant=self.tenant)
        TenantMembership.objects.create(user=self.owner, tenant=self.tenant, role="owner")
        self.client.force_authenticate(self.owner)

    def _create(self, name, content):
        return self.client.post(reverse("prompts"), {"name": name, "content": content}, format="json")

    def test_create_autoversions_and_starts_inactive(self):
        r1 = self._create("v1", "Prompt one.")
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(r1.data["version"], 1)
        self.assertFalse(r1.data["is_active"])          # a draft, doesn't disrupt live
        r2 = self._create("v2", "Prompt two, better.")
        self.assertEqual(r2.data["version"], 2)

    def test_activate_is_exclusive_by_default(self):
        a = self._create("v1", "one").data
        b = self._create("v2", "two").data
        # activate a, then activate b exclusively → b live, a off
        self.client.post(reverse("prompt-activate", args=[a["id"]]))
        self.client.post(reverse("prompt-activate", args=[b["id"]]))
        self.assertFalse(AgentPrompt.objects.get(pk=a["id"]).is_active)
        self.assertTrue(AgentPrompt.objects.get(pk=b["id"]).is_active)
        # active_prompt now resolves to b for live calls
        self.assertEqual(tenancy.active_prompt(self.tenant).id, b["id"])

    def test_ab_pool_when_not_exclusive(self):
        a = self._create("v1", "one").data
        b = self._create("v2", "two").data
        self.client.post(reverse("prompt-activate", args=[a["id"]]))
        self.client.post(reverse("prompt-activate", args=[b["id"]]),
                         {"exclusive": False, "weight": 30}, format="json")
        self.assertTrue(AgentPrompt.objects.get(pk=a["id"]).is_active)
        self.assertTrue(AgentPrompt.objects.get(pk=b["id"]).is_active)
        self.assertEqual(AgentPrompt.objects.get(pk=b["id"]).weight, 30)

    def test_deactivate_falls_back(self):
        a = self._create("v1", "one").data
        self.client.post(reverse("prompt-activate", args=[a["id"]]))
        self.client.post(reverse("prompt-deactivate", args=[a["id"]]))
        self.assertFalse(AgentPrompt.objects.get(pk=a["id"]).is_active)
        self.assertIsNone(tenancy.active_prompt(self.tenant))  # falls back to base prompt

    def test_member_is_forbidden(self):
        member = get_user_model().objects.create(username="member1")
        TenantMembership.objects.create(user=member, tenant=self.tenant, role="member")
        self.client.force_authenticate(member)
        self.assertEqual(self.client.get(reverse("prompts")).status_code, 403)

    def test_tenant_isolation(self):
        a = self._create("mine", "mine").data
        other = get_user_model().objects.create(username="owner2")
        t2 = Tenant.objects.create(owner=other, name="T2", slug="t2-prompts")
        TenantMembership.objects.create(user=other, tenant=t2, role="owner")
        self.client.force_authenticate(other)
        # owner2 must not see or edit owner1's prompt
        self.assertEqual(self.client.get(reverse("prompt-detail", args=[a["id"]])).status_code, 404)

    def test_init_session_records_prompt_version(self):
        p = self._create("v1", "Hello prompt for {{business_name}}.").data
        self.client.post(reverse("prompt-activate", args=[p["id"]]))
        lead = Lead.objects.create(tenant=self.tenant, first_name="X",
                                   phone="+16170001111", lead_source="test")
        sess = state_mod.Session(call_sid="s1", tenant_id=self.tenant.id, lead_id=lead.id,
                                 phone=lead.phone, is_test=True)
        agent.init_session(sess)
        self.assertEqual(sess.prompt_id, p["id"])  # the live version is recorded on the session
        state_mod.pop("s1")

    def test_report_aggregates_per_version(self):
        a = self._create("v1", "one").data
        b = self._create("v2", "two").data
        lead = Lead.objects.create(tenant=self.tenant, first_name="L", lead_source="test")
        # version a: 2 calls, 1 booked, scores 90 & 70, one hallucination
        for disp, score, hall in [(Disposition.BOOKED, 90, False),
                                  (Disposition.QUALIFIED_MANUAL, 70, True)]:
            cl = CallLog.objects.create(tenant=self.tenant, lead=lead, prompt_id=a["id"],
                                        disposition=disp, status="ended")
            CallAnalysis.objects.create(call_log=cl, ai_score=score, hallucination_detected=hall,
                                        objection_handling_score=80)
        # version b: 1 call, 0 booked
        CallLog.objects.create(tenant=self.tenant, lead=lead, prompt_id=b["id"],
                               disposition=Disposition.QUALIFIED_MANUAL, status="ended")

        report = self.client.get(reverse("prompt-report")).data["report"]
        ra = next(x for x in report if x["prompt_id"] == a["id"])
        self.assertEqual(ra["calls"], 2)
        self.assertEqual(ra["booked"], 1)
        self.assertEqual(ra["booking_rate"], 0.5)
        self.assertEqual(ra["avg_ai_score"], 80.0)      # (90 + 70) / 2
        self.assertEqual(ra["hallucination_rate"], 0.5)
        rb = next(x for x in report if x["prompt_id"] == b["id"])
        self.assertEqual(rb["calls"], 1)
        self.assertEqual(rb["booking_rate"], 0.0)
