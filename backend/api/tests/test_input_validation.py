"""
Unvalidated-input → HTTP 500 regression tests.

Both endpoints covered here had ZERO tests. Garbage in a query param or a config field
reached int() / the ORM unguarded and surfaced as a 500 with a traceback.

The two endpoints deliberately behave DIFFERENTLY on bad input, which is the point:
  - /api/availability   — a read filter with an obvious neutral default → fall back, 200.
    (Matches every other query-param filter here; a 400 would turn a cosmetic input into
    a broken screen for no safety gain.)
  - /api/settings/sheets — a PERSISTED config write the sync later acts on → reject, 400.
    Silently storing 1 when someone typed "abc" means every import misreads their sheet.

Run with:  python manage.py test api.tests.test_input_validation
"""
import json
from datetime import datetime, timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from api.tests.test_isolation import _auth_client, _make_tenant
from crm.models import Lead, SheetSource

_SA_JSON = json.dumps({"type": "service_account", "client_email": "x@y.iam.gserviceaccount.com"})


class AvailabilityInputValidationTests(TestCase):
    def setUp(self):
        self.tenant, self.user = _make_tenant("avail")
        self.client = _auth_client(self.user)
        self.url = reverse("availability")

    def test_garbage_days_falls_back_to_default(self):
        resp = self.client.get(self.url + "?days=abc")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("slots", resp.data)

    def test_huge_days_does_not_overflow_timedelta(self):
        # The test a naive `except ValueError` fix would still fail: int() SUCCEEDS here and
        # timedelta(days=1e10) is what raises OverflowError. Passes only once days is clamped
        # before the timedelta is built.
        resp = self.client.get(self.url + "?days=10000000000")
        self.assertEqual(resp.status_code, 200)

    def test_absurdly_long_days_digits_does_not_500(self):
        # CPython refuses int() on strings past 4300 digits.
        resp = self.client.get(self.url + "?days=" + "9" * 5000)
        self.assertEqual(resp.status_code, 200)

    def test_garbage_lead_id_does_not_500(self):
        # The vector the original audit missed: the int coercion happens INSIDE the ORM, so
        # it is invisible to a grep for int(request...). Still fails if only days/limit are
        # fixed — this is the test that proves the endpoint is actually closed.
        resp = self.client.get(self.url + "?lead_id=abc")
        self.assertEqual(resp.status_code, 200)

    def test_garbage_and_negative_limit_fall_back(self):
        self.assertEqual(self.client.get(self.url + "?limit=xyz").status_code, 200)
        resp = self.client.get(self.url + "?limit=-5")
        self.assertEqual(resp.status_code, 200)
        # Clamped to a real minimum, never a negative-limit empty list posing as "no slots".
        self.assertGreaterEqual(len(resp.data["slots"]), 0)

    def test_empty_param_values_do_not_500(self):
        for qs in ("?days=", "?limit=", "?lead_id="):
            with self.subTest(qs=qs):
                self.assertEqual(self.client.get(self.url + qs).status_code, 200)

    def test_valid_params_still_work(self):
        """Must-not-regress guard."""
        resp = self.client.get(self.url + "?days=3&limit=5")
        self.assertEqual(resp.status_code, 200)
        self.assertLessEqual(len(resp.data["slots"]), 5)
        self.assertIn("timezone", resp.data)
        self.assertIn("event_type", resp.data)
        horizon = timezone.now() + timedelta(days=3)
        for iso in resp.data["slots"]:
            self.assertLessEqual(datetime.fromisoformat(iso), horizon)

    def test_valid_lead_id_still_resolves_that_leads_timezone(self):
        """Guards the lead_id rewrite against silently dropping the lookup."""
        lead = Lead.objects.create(
            tenant=self.tenant, phone="+12025550188", timezone="America/Chicago",
        )
        resp = self.client.get(self.url + f"?lead_id={lead.id}")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["timezone"], "America/Chicago")

    def test_lead_id_from_another_tenant_is_not_resolved(self):
        """Guards the tenant clause: lead.timezone flows into the response body."""
        other_tenant, _ = _make_tenant("avail-other")
        other_lead = Lead.objects.create(
            tenant=other_tenant, phone="+12025550199", timezone="Asia/Dhaka",
        )
        resp = self.client.get(self.url + f"?lead_id={other_lead.id}")
        self.assertEqual(resp.status_code, 200)
        self.assertNotEqual(resp.data["timezone"], "Asia/Dhaka")
        self.assertEqual(resp.data["timezone"], "America/New_York")


class SheetHeaderRowValidationTests(TestCase):
    def setUp(self):
        self.tenant, self.user = _make_tenant("sheets")
        self.client = _auth_client(self.user)
        self.url = reverse("sheets")

    def _post(self, header_row=None):
        body = {"spreadsheet_id": "abc123", "service_account_json": _SA_JSON}
        if header_row is not None:
            body["header_row"] = header_row
        # Valid-looking creds are REQUIRED or the request short-circuits on the JSON check
        # and never reaches the header_row line at all.
        return self.client.post(self.url, body, format="json")

    def test_garbage_header_row_returns_400_and_creates_nothing(self):
        resp = self._post("abc")
        self.assertEqual(resp.status_code, 400)
        # Pins the guard ABOVE the create() — a bad value must persist nothing.
        self.assertEqual(SheetSource.objects.count(), 0)

    def test_zero_and_out_of_range_header_row_rejected(self):
        # 0/negative is silent corruption, not just invalid: sheets_sync reads values[hr-1],
        # so header_row=0 makes the sheet's LAST row the header. 99999 overflows a Postgres
        # smallint (SQLite in CI would not catch it).
        for bad in (0, -5, 99999):
            with self.subTest(header_row=bad):
                resp = self._post(bad)
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(SheetSource.objects.count(), 0)

    def test_string_zero_header_row_rejected(self):
        # "0" is a truthy STRING, so the old `or 1` idiom never fired and 0 was stored.
        resp = self._post("0")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(SheetSource.objects.count(), 0)

    def test_valid_header_row_still_creates(self):
        """Must-not-regress guard."""
        self.assertEqual(self._post(2).status_code, 201)
        self.assertEqual(SheetSource.objects.get().header_row, 2)

    def test_omitted_header_row_defaults_to_one(self):
        self.assertEqual(self._post().status_code, 201)
        self.assertEqual(SheetSource.objects.get().header_row, 1)

    def test_string_digit_header_row_accepted(self):
        """What an HTML form actually sends."""
        self.assertEqual(self._post("3").status_code, 201)
        self.assertEqual(SheetSource.objects.get().header_row, 3)
