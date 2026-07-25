"""
Prompt versioning + A/B management (tenants/prompt_views.py), wired in Tier-2 of the
phase1b follow-up. The parked module bound to a `crm.models.AgentPrompt` that did not exist;
these pin the CRUD + activate/deactivate + real-call report against the now-added model, and
the prompt_report aggregation against OUR CallAnalysis schema (score, not the fork's ai_score).

Run with:  python manage.py test api.tests.test_prompts
"""
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from api.tests.test_isolation import _auth_client, _make_lead, _make_tenant
from crm.models import AgentPrompt, CallAnalysis, CallLog, Disposition


class AgentPromptCrudTests(TestCase):
    def setUp(self):
        self.tenant, self.user = _make_tenant("prompt_a")
        self.other, self.other_user = _make_tenant("prompt_b")
        self.client = _auth_client(self.user)

    def test_create_assigns_monotonic_version_and_starts_inactive(self):
        r1 = self.client.post("/api/prompts", {"name": "v1", "content": "hi"}, format="json")
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(r1.data["version"], 1)
        self.assertFalse(r1.data["is_active"])
        self.assertEqual(r1.data["char_count"], 2)

        r2 = self.client.post("/api/prompts", {"name": "v2", "content": "hello"}, format="json")
        self.assertEqual(r2.data["version"], 2)

    def test_list_is_tenant_scoped_and_unpaginated(self):
        self.client.post("/api/prompts", {"name": "mine", "content": "x"}, format="json")
        AgentPrompt.objects.create(tenant=self.other, name="theirs", content="y", version=1)

        resp = self.client.get("/api/prompts")
        self.assertEqual(resp.status_code, 200)
        names = {p["name"] for p in resp.data}   # plain array, pagination disabled
        self.assertEqual(names, {"mine"})

    def test_activate_exclusive_deactivates_siblings(self):
        a = AgentPrompt.objects.create(tenant=self.tenant, name="a", content="x", version=1, is_active=True)
        b = AgentPrompt.objects.create(tenant=self.tenant, name="b", content="y", version=2)

        resp = self.client.post(f"/api/prompts/{b.id}/activate", {}, format="json")
        self.assertEqual(resp.status_code, 200)
        a.refresh_from_db(); b.refresh_from_db()
        self.assertFalse(a.is_active)   # exclusive activation deactivated the sibling
        self.assertTrue(b.is_active)

    def test_activate_non_exclusive_builds_weighted_pool(self):
        a = AgentPrompt.objects.create(tenant=self.tenant, name="a", content="x", version=1, is_active=True)
        b = AgentPrompt.objects.create(tenant=self.tenant, name="b", content="y", version=2)

        resp = self.client.post(f"/api/prompts/{b.id}/activate",
                                {"exclusive": False, "weight": 3}, format="json")
        self.assertEqual(resp.status_code, 200)
        a.refresh_from_db(); b.refresh_from_db()
        self.assertTrue(a.is_active)    # left in the pool
        self.assertTrue(b.is_active)
        self.assertEqual(b.weight, 3)

    def test_deactivate(self):
        a = AgentPrompt.objects.create(tenant=self.tenant, name="a", content="x", version=1, is_active=True)
        resp = self.client.post(f"/api/prompts/{a.id}/activate", {}, format="json")  # ensure active
        resp = self.client.post(f"/api/prompts/{a.id}/deactivate", {}, format="json")
        self.assertEqual(resp.status_code, 200)
        a.refresh_from_db()
        self.assertFalse(a.is_active)

    def test_requires_auth(self):
        self.assertIn(APIClient().get("/api/prompts").status_code, (401, 403))


class PromptReportTests(TestCase):
    def setUp(self):
        self.tenant, self.user = _make_tenant("prompt_rep")
        self.client = _auth_client(self.user)
        self.lead = _make_lead(self.tenant, 800)
        self.prompt = AgentPrompt.objects.create(
            tenant=self.tenant, name="v1", content="x", version=1, is_active=True
        )

    def test_report_aggregates_stamped_calls_with_our_callanalysis_score(self):
        # Two calls on this prompt version; one booked, one not; both scored.
        c1 = CallLog.objects.create(tenant=self.tenant, lead=self.lead, call_type="qualify",
                                    status="ended", prompt=self.prompt, disposition=Disposition.BOOKED)
        c2 = CallLog.objects.create(tenant=self.tenant, lead=self.lead, call_type="qualify",
                                    status="ended", prompt=self.prompt)
        # OUR prompt_report averages CallAnalysis.ai_score (the LLM QA layer), not the
        # deterministic .score, and also surfaces objection/hallucination.
        CallAnalysis.objects.create(tenant=self.tenant, call_log=c1, ai_score=90)
        CallAnalysis.objects.create(tenant=self.tenant, call_log=c2, ai_score=70)

        resp = self.client.get("/api/prompts/report")
        self.assertEqual(resp.status_code, 200)
        row = next(r for r in resp.data["report"] if r["prompt_id"] == self.prompt.id)
        self.assertEqual(row["calls"], 2)
        self.assertEqual(row["booked"], 1)
        self.assertEqual(row["booking_rate"], 0.5)
        self.assertEqual(row["avg_ai_score"], 80.0)   # (90 + 70) / 2, from CallAnalysis.ai_score

    def test_report_ignores_unstamped_calls(self):
        CallLog.objects.create(tenant=self.tenant, lead=self.lead, call_type="qualify", status="ended")
        resp = self.client.get("/api/prompts/report")
        # OUR report lists every AgentPrompt version (incl. zero-call ones) so the A/B UI can show
        # them; an unstamped call is simply not attributed, so the prompt reports calls=0 rather
        # than the report being empty.
        row = next(r for r in resp.data["report"] if r["prompt_id"] == self.prompt.id)
        self.assertEqual(row["calls"], 0)


class MigratePromptsCommandTests(TestCase):
    def test_migrates_legacy_tenantconfig_prompt_into_agentprompt(self):
        tenant, _ = _make_tenant("prompt_mig")
        cfg = tenant.config
        cfg.agent_prompt = "You are Alex, a helpful assistant."
        cfg.save(update_fields=["agent_prompt"])

        call_command("migrate_prompts")

        ap = AgentPrompt.objects.get(tenant=tenant)
        self.assertEqual(ap.version, 1)
        self.assertTrue(ap.is_active)
        self.assertEqual(ap.content, "You are Alex, a helpful assistant.")

    def test_migrate_is_idempotent(self):
        tenant, _ = _make_tenant("prompt_mig2")
        cfg = tenant.config
        cfg.agent_prompt = "Prompt text."
        cfg.save(update_fields=["agent_prompt"])

        call_command("migrate_prompts")
        call_command("migrate_prompts")   # second run must not create a duplicate
        self.assertEqual(AgentPrompt.objects.filter(tenant=tenant).count(), 1)
