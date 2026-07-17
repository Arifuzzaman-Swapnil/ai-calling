"""
Retell custom-function endpoint tests (/api/functions/*).

These endpoints had ZERO test coverage, which is exactly why they shipped completely
unauthenticatable: the project-wide JWTAuthentication claims the `Bearer` scheme and
raised 401 in DRF's initial() — before the view body — so verify_function_token was
unreachable for the one header Retell actually sends. Every call 401'd in production.

Run with:  python manage.py test api.tests.test_function_endpoints
"""
from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from api import views
from api.tests.test_isolation import _make_lead, _make_tenant
from crm.models import Lead

# The spread is mandatory, not style: api.auth does a bare settings.RETELL["FUNCTION_TOKEN"]
# lookup and config.settings defines four other RETELL keys a partial dict would KeyError on.
# Overriding is also REQUIRED rather than relying on DEBUG: Django's test runner forces
# settings.DEBUG=False, so verify_function_token fail-closes without a configured token.
_FN_TOKEN = "test-fn-token"
_RETELL_OVERRIDE = {**settings.RETELL, "FUNCTION_TOKEN": _FN_TOKEN}

_FN_VIEWS = (
    views.fn_check_availability,
    views.fn_book_appointment,
    views.fn_appointment_booking,
    views.fn_send_notification,
    views.fn_log_callback,
    views.fn_mark_dnc,
)

_FN_ROUTES = (
    "fn-check-availability",
    "fn-book-appointment",
    "fn-appointment-booking",
    "fn-send-notification",
    "fn-log-callback",
    "fn-mark-dnc",
)


class FunctionViewAuthWiringTests(TestCase):
    """No DB, no client — pins the decorator-order trap, whose failure is otherwise silent."""

    def test_function_views_declare_no_drf_authentication(self):
        # `.cls` is the WrappedAPIView @api_view generates, and the only place DRF reads
        # authentication_classes from. Writing @authentication_classes([]) ABOVE @api_view
        # sets the attribute on the already-returned closure: nothing reads it, no error is
        # raised, and the bug silently persists. This test names that failure.
        for view in _FN_VIEWS:
            with self.subTest(view=view.__name__):
                self.assertEqual(view.cls.authentication_classes, [])


@override_settings(RETELL=_RETELL_OVERRIDE)
class FunctionTokenAuthTests(TestCase):
    """The bug: Retell's `Authorization: Bearer <function token>` never reached the view."""

    def setUp(self):
        self.tenant, self.user = _make_tenant("fn")
        self.lead = Lead.objects.create(
            tenant=self.tenant, phone="+12025550143", first_name="Fn", voice_consent=True,
        )
        self.client = APIClient()

    def _post(self, route, args, token=_FN_TOKEN):
        kwargs = {"HTTP_AUTHORIZATION": f"Bearer {token}"} if token else {}
        return self.client.post(reverse(route), {"args": args}, format="json", **kwargs)

    def test_mark_dnc_accepts_retell_bearer_function_token(self):
        resp = self._post("fn-mark-dnc", {"phone": "+12025550143", "reason": "test"})
        self.assertEqual(resp.status_code, 200)
        self.lead.refresh_from_db()
        self.assertTrue(self.lead.is_dnc)
        self.assertEqual(self.lead.status, "dnc")
        self.assertFalse(self.lead.voice_consent)

    def test_mark_dnc_rejects_wrong_bearer_token_from_the_view_not_from_jwt(self):
        # Status alone cannot tell the bug from correct behaviour — both are 401. The BODY
        # is the discriminator: simplejwt's InvalidToken always carries code="token_not_valid",
        # while our view returns a bare {"error": "unauthorized"}.
        resp = self._post("fn-mark-dnc", {"phone": "+12025550143"}, token="wrong-token")
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.json(), {"error": "unauthorized"})
        self.assertNotIn("code", resp.json())
        self.lead.refresh_from_db()
        self.assertFalse(self.lead.is_dnc)

    def test_all_six_function_endpoints_reach_view_body_with_valid_bearer(self):
        # Broad guard: a fix applied to 5 of 6 views must not pass.
        for route in _FN_ROUTES:
            with self.subTest(route=route):
                resp = self._post(route, {})
                self.assertEqual(resp.status_code, 200)
                self.assertNotEqual(resp.json().get("code"), "token_not_valid")

    def test_mark_dnc_with_non_numeric_lead_id_does_not_500(self):
        # lead_id arrives from the LLM's own function args — a hallucinated "abc" hit a raw
        # ORM id= lookup and raised ValueError. Only reachable once the auth fix lands.
        resp = self._post("fn-mark-dnc", {"lead_id": "abc", "phone": "+12025550143"})
        self.assertEqual(resp.status_code, 200)

    def test_log_callback_with_non_numeric_lead_id_does_not_500(self):
        resp = self._post("fn-log-callback", {"lead_id": "abc", "reason": "x"})
        self.assertEqual(resp.status_code, 200)
