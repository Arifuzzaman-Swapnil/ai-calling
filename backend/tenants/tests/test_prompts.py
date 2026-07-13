"""Prompt versioning + A/B management API (admin only)."""
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APITestCase

from crm.models import AgentPrompt
from tenants.models import Tenant, TenantConfig, TenantMembership
from voice import tenancy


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
