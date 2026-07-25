"""
Phase 2 (2J) API/webhook/network protection tests: Telnyx replay window, trusted client-IP,
manage-token expiry, login throttle wiring, and request limits.
"""
import time
from datetime import timedelta
from unittest import mock

from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

from crm.models import Appointment, Lead
from tenants.models import Tenant


def _tenant(slug):
    from django.contrib.auth.models import User

    user = User.objects.create_user(username=f"u_{slug}", email=f"{slug}@t.com", password="pw12345!")
    return Tenant.objects.create(owner=user, name=slug, slug=slug, status=Tenant.Status.TRIAL)


class TelnyxReplayWindowTests(TestCase):
    """The Ed25519 signature was always verified; Phase 2 adds timestamp freshness so a
    captured webhook can't be replayed outside the window."""

    def _verify(self, timestamp):
        from api import auth as api_auth

        # A configured public key forces the freshness branch to run before crypto.
        with mock.patch.object(api_auth.settings, "TELNYX", {"PUBLIC_KEY": "AA=="}):
            return api_auth.verify_telnyx_signature("c2ln", timestamp, b"{}")

    def test_stale_timestamp_rejected(self):
        stale = str(time.time() - 3600)  # an hour old — far past the 300s window
        self.assertFalse(self._verify(stale))

    def test_malformed_timestamp_rejected(self):
        self.assertFalse(self._verify("not-a-number"))

    def test_fresh_timestamp_reaches_signature_check(self):
        # Fresh timestamp passes the window, then fails on the (bogus) signature — proving
        # freshness is checked FIRST and crypto still gates the final answer.
        self.assertFalse(self._verify(str(time.time())))


class TrustedClientIpTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def _ip(self, xff, remote="10.0.0.5"):
        from tenants.audit import _client_ip

        request = self.factory.get("/", HTTP_X_FORWARDED_FOR=xff, REMOTE_ADDR=remote)
        return _client_ip(request)

    def test_no_trusted_proxies_ignores_xff(self):
        with override_settings(TRUSTED_PROXY_COUNT=0):
            self.assertEqual(self._ip("6.6.6.6, 7.7.7.7"), "10.0.0.5")

    def test_one_proxy_takes_rightmost_hop(self):
        # nginx appends the peer it saw — the RIGHTMOST entry is ours; the left ones are
        # attacker-controlled padding.
        with override_settings(TRUSTED_PROXY_COUNT=1):
            self.assertEqual(self._ip("6.6.6.6, 203.0.113.9"), "203.0.113.9")


class ManageTokenExpiryTests(TestCase):
    def setUp(self):
        self.tenant = _tenant("tok")
        self.lead = Lead.objects.create(tenant=self.tenant, phone="+12125550166",
                                        email="x@t.com")

    def _appt(self, expires=None):
        return Appointment.objects.create(
            tenant=self.tenant, lead=self.lead, start_time=timezone.now() + timedelta(days=5),
            timezone="America/New_York", status="booked",
            manage_token_expires_at=expires,
        )

    def test_null_expiry_keeps_legacy_links_working(self):
        appt = self._appt(expires=None)
        resp = self.client.get(f"/api/appointments/manage/{appt.reschedule_token}")
        self.assertEqual(resp.status_code, 200)

    def test_future_expiry_still_works(self):
        appt = self._appt(expires=timezone.now() + timedelta(days=10))
        resp = self.client.get(f"/api/appointments/manage/{appt.reschedule_token}")
        self.assertEqual(resp.status_code, 200)

    def test_expired_link_404s(self):
        appt = self._appt(expires=timezone.now() - timedelta(days=1))
        resp = self.client.get(f"/api/appointments/manage/{appt.reschedule_token}")
        self.assertEqual(resp.status_code, 404)

    def test_new_bookings_get_expiry_stamped(self):
        from crm.services import scheduling

        now = timezone.now()
        slots = scheduling.get_slots("general_consultation", "America/New_York", now,
                                     now + timedelta(days=10), limit=1, tenant=self.tenant)
        appt = scheduling.create_booking(lead=self.lead, start=slots[0],
                                         event_type="general_consultation",
                                         tz="America/New_York")
        self.assertIsNotNone(appt.manage_token_expires_at)
        self.assertGreater(appt.manage_token_expires_at, appt.start_time)


class ThrottleWiringTests(TestCase):
    def test_login_view_has_dedicated_scope(self):
        from tenants.urls import ThrottledLoginView

        self.assertEqual(ThrottledLoginView.throttle_scope, "login")

    def test_signup_and_manage_scopes_attached(self):
        from api import views as api_views
        from tenants import auth_views

        self.assertEqual(auth_views.signup.cls.throttle_scope, "signup")
        self.assertEqual(api_views.manage_verify.cls.throttle_scope, "manage_public")
        self.assertEqual(api_views.manage_cancel.cls.throttle_scope, "manage_public")

    def test_rates_configured(self):
        from django.conf import settings

        rates = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
        for scope in ("login", "signup", "manage_public", "kb_upload", "test_agent"):
            self.assertIn(scope, rates)


class RequestLimitTests(TestCase):
    def test_upload_limits_configured(self):
        from django.conf import settings

        self.assertLessEqual(settings.DATA_UPLOAD_MAX_MEMORY_SIZE, 10 * 1024 * 1024)
        self.assertLessEqual(settings.DATA_UPLOAD_MAX_NUMBER_FIELDS, 1000)


class TwilioWebhookSignatureTests(TestCase):
    """S0-4: unsigned Twilio callbacks are rejected unless explicitly opted in.

    Previously the bypass keyed off settings.DEBUG, and CI runs with DJANGO_DEBUG=True and no
    TWILIO_AUTH_TOKEN — so every test exercised the fail-open branch and this regression was
    structurally uncatchable.
    """

    def setUp(self):
        self.rf = RequestFactory()

    @override_settings(ALLOW_UNVERIFIED_TWILIO_WEBHOOKS=False, TWILIO={"AUTH_TOKEN": ""})
    def test_unsigned_webhook_is_rejected_by_default(self):
        from api.auth import verify_twilio_webhook

        request = self.rf.post("/api/webhooks/sms-status/twilio", {})
        self.assertFalse(verify_twilio_webhook(request))

    @override_settings(ALLOW_UNVERIFIED_TWILIO_WEBHOOKS=True, TWILIO={"AUTH_TOKEN": ""})
    def test_explicit_opt_in_allows_unsigned_in_dev(self):
        from api.auth import verify_twilio_webhook

        request = self.rf.post("/api/webhooks/sms-status/twilio", {})
        self.assertTrue(verify_twilio_webhook(request))

    @override_settings(ALLOW_UNVERIFIED_TWILIO_WEBHOOKS=False, TWILIO={"AUTH_TOKEN": "sekrit"})
    def test_bad_signature_is_rejected_when_token_configured(self):
        from api.auth import verify_twilio_webhook

        request = self.rf.post("/api/webhooks/sms-status/twilio", {},
                               HTTP_X_TWILIO_SIGNATURE="not-a-valid-signature")
        self.assertFalse(verify_twilio_webhook(request))
