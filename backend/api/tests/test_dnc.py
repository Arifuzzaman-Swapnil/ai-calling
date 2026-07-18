"""Do-not-call safety net — the code-level enforcement that must NOT depend on the model."""
from django.contrib.auth import get_user_model
from django.test import TestCase

from crm.models import Consent, Lead
from crm.utils.consent import looks_like_dnc
from tenants.models import Tenant, TenantConfig
from voice import state, tools


class DncDetectorTests(TestCase):
    def test_high_confidence_requests(self):
        for t in ["Take me off your list.", "Please stop calling me.",
                  "remove me from your database", "lose my number", "unsubscribe me",
                  "put me on your do not call list", "no more calls",
                  "don't call me back, and take me off the list"]:
            self.assertTrue(looks_like_dnc(t), t)

    def test_not_dnc(self):
        # a soft decline is still contactable; a callback/reschedule is not suppression
        for t in ["I'm not interested.", "No thanks, not right now.",
                  "Don't call me back until next week.", "Can you call me tomorrow instead?",
                  "stop calling me until I'm ready", ""]:
            self.assertFalse(looks_like_dnc(t), t)


class DncHonorTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create(username="dnc_owner", email="d@example.com")
        self.tenant = Tenant.objects.create(owner=user, name="T", slug="t-dnc")
        TenantConfig.objects.create(tenant=self.tenant)
        self.lead = Lead.objects.create(
            tenant=self.tenant, first_name="Trevor", phone="+16175551234",
            voice_consent=True, sms_consent=True, email_consent=True, lead_source="test")
        self.session = state.get_or_create(
            "dnctest", tenant_id=self.tenant.id, lead_id=self.lead.id,
            phone=self.lead.phone, is_test=True)

    def tearDown(self):
        state.pop("dnctest")

    def test_honor_suppresses_and_audits(self):
        handled = tools.maybe_honor_dnc(self.session, "Take me off your list, do not call again.")
        self.assertTrue(handled)
        self.lead.refresh_from_db()
        self.assertTrue(self.lead.is_dnc)
        self.assertFalse(self.lead.voice_consent)
        self.assertEqual(self.lead.status, "dnc")
        self.assertEqual(Consent.objects.filter(lead=self.lead,
                                                action=Consent.Action.REVOKED).count(), 3)

    def test_soft_decline_does_not_suppress(self):
        handled = tools.maybe_honor_dnc(self.session, "I'm not really interested right now.")
        self.assertFalse(handled)
        self.lead.refresh_from_db()
        self.assertFalse(self.lead.is_dnc)
        self.assertTrue(self.lead.voice_consent)
