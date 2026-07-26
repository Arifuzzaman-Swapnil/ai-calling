"""
Phase 3 remediation, S1/S2 — the suppression list must key on the SAME string every
enforcement site keys on.

Found by an independent audit of P3-03, not by the original test suite: every existing
suppression test uses an already-E.164 literal (`+15550101234`), so nothing ever exercised
the format an operator actually types. Two defects hid behind that:

  S1. `suppress_number` / `suppressions_check` hashed the operator's RAW input, while every
      enforcement site (`consent.can_call/can_sms/can_email`, `sheets_sync`,
      `template_views`) hashes normalised E.164. Adding "(212) 555-0123" therefore returned
      200 {"suppressed": true} and blocked NOBODY — the two hashes never matched. The check
      panel had the mirror-image bug: it reported "not suppressed" for a number that was.

  S2. `LeadDetailSerializer` exposed `phone` as a plain writable field, and
      `Lead.save()` re-derives `phone_hash` from whatever it is given. So an ordinary tenant
      user could PATCH a suppressed lead's phone from "+12125550123" to "(212) 555-0123" —
      same person, same line — and walk straight out of the suppression list.

Both are TCPA exposure, not cosmetics: the operator sees "suppressed" and believes the
number is unreachable. These tests fail against the pre-fix code.
"""
from django.test import TestCase
from django.urls import reverse

from api.tests.factories import auth_client, make_lead, make_staff, make_tenant, make_user
from crm.models import SuppressedNumber
from crm.utils.consent import can_call, can_email, can_sms
from crm.utils.dedupe import phone_hash

# The same line, written five ways an operator plausibly types it.
E164 = "+12125550123"
VARIANTS = ["(212) 555-0123", "212-555-0123", "212.555.0123", "2125550123", " +1 212 555 0123 "]


class SuppressionNormalizationTests(TestCase):
    """S1 — what the operator types must hash to what the enforcement gates look up."""

    def setUp(self):
        self.staff = make_staff("supp-norm-staff")
        self.client_ = auth_client(self.staff)
        self.tenant = make_tenant("supp-norm")
        self.lead = make_lead(self.tenant, 1)
        self.lead.phone = E164
        self.lead.save()

    def _suppress(self, phone, **extra):
        body = {"phone": phone, "confirm": "GLOBAL", "reason": "audit"}
        body.update(extra)
        return self.client_.post(reverse("admin-suppress-number"), body, format="json")

    def _check(self, phone):
        return self.client_.post(reverse("admin-suppressions-check"), {"phone": phone},
                                 format="json")

    def test_suppressing_a_formatted_number_actually_blocks_the_call(self):
        """THE defect. Pre-fix this returned 200 "suppressed" and can_call stayed True."""
        self.assertTrue(can_call(self.lead)[0])

        resp = self._suppress("(212) 555-0123")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["suppressed"])

        allowed, reason = can_call(self.lead)
        self.assertFalse(allowed, "operator was told the number was suppressed but it is dialable")
        self.assertIn("suppression", reason)

    def test_every_written_form_of_one_number_blocks_that_number(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                SuppressedNumber.objects.all().delete()
                self._suppress(variant)
                self.assertFalse(can_call(self.lead)[0], f"{variant!r} produced an inert row")

    def test_suppression_blocks_sms_and_email_too(self):
        """Suppression is person-scoped: it must close every channel, not just voice."""
        self._suppress("(212) 555-0123")
        self.assertFalse(can_sms(self.lead)[0])
        self.assertFalse(can_email(self.lead)[0])

    def test_check_panel_finds_a_suppressed_number_in_any_format(self):
        """Mirror-image bug: the panel reported a false NEGATIVE, the worse direction."""
        self._suppress(E164)
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                resp = self._check(variant)
                self.assertEqual(resp.status_code, 200)
                self.assertTrue(resp.json()["suppressed"],
                                f"check panel said {variant!r} is not suppressed, but it is")

    def test_one_number_cannot_accumulate_duplicate_rows(self):
        for variant in VARIANTS:
            self._suppress(variant)
        self.assertEqual(SuppressedNumber.objects.count(), 1,
                         "each written form created its own row")

    def test_unparseable_input_is_rejected_rather_than_stored(self):
        """Storing garbage is worse than refusing it: it looks like protection and is not."""
        for junk in ("not a phone number at all", "12", "abc"):
            with self.subTest(junk=junk):
                resp = self._suppress(junk)
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(resp.json().get("code"), "invalid_phone")
        self.assertFalse(SuppressedNumber.objects.exists())

    def test_a_number_the_library_calls_invalid_is_still_storable(self):
        """Deliberate: `canonical_phone` parses without demanding is_valid_number.

        Reserved 555 ranges and area codes newer than the bundled metadata fail strict
        validation. On a compliance list, refusing to store a number an operator is trying
        to block is a worse failure than storing an unusual one — so this must succeed, and
        must still block.
        """
        odd = "+15550101234"
        self.lead.phone = odd
        self.lead.save()
        self.assertEqual(self._suppress(odd).status_code, 200)
        self.assertFalse(can_call(self.lead)[0])

        # …and it unifies formats for those numbers too.
        SuppressedNumber.objects.all().delete()
        self._suppress("(555) 010-1234")
        self.assertFalse(can_call(self.lead)[0])

    def test_check_rejects_unparseable_input(self):
        resp = self._check("not a phone number")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json().get("code"), "invalid_phone")

    def test_delete_confirmation_still_matches_after_normalization(self):
        """The DELETE confirm token is the hash prefix — it must be the NORMALISED hash,
        or an operator can never remove a row they just created."""
        self._suppress("(212) 555-0123")
        row = SuppressedNumber.objects.get()
        resp = self.client_.delete(reverse("admin-suppress-number"),
                                   {"phone": "212-555-0123", "confirm": row.phone_hash[:12]},
                                   format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["removed"], 1)


class SuppressionRekeyBackfillTests(TestCase):
    """The migration (crm/0032) that repairs rows created before the S1 fix.

    A hash cannot be reversed, so the only recoverable rows are those whose number still
    exists as a lead: render that lead's number the ways an operator types it, hash each,
    and a hit proves the row was meant to block this lead.
    """

    @staticmethod
    def _load():
        # The module name starts with a digit, so it cannot be imported with `import`.
        import importlib

        return importlib.import_module("crm.migrations.0032_rekey_suppressed_numbers")

    def test_variants_cover_the_formats_an_operator_types(self):
        mod = self._load()
        variants = mod._variants(E164)
        for expected in ("(212) 555-0123", "212-555-0123", "2125550123", "+12125550123"):
            self.assertIn(expected, variants)

    def test_a_mis_keyed_row_is_repaired_and_starts_blocking(self):
        from django.apps import apps as django_apps

        mod = self._load()
        tenant = make_tenant("rekey")
        lead = make_lead(tenant, 1)
        lead.phone = E164
        lead.save()

        # Exactly what the pre-fix endpoint stored: the hash of the typed text.
        SuppressedNumber.objects.create(
            tenant=None, phone_hash=phone_hash("(212) 555-0123"),
            reason="typed by hand", source=SuppressedNumber.Source.OPERATOR)
        self.assertTrue(can_call(lead)[0], "precondition: the inert row blocks nothing")

        mod._rekey(django_apps, None)

        self.assertFalse(can_call(lead)[0], "migration did not repair the row")
        self.assertEqual(SuppressedNumber.objects.get().phone_hash, SuppressedNumber.key_for(E164))

    def test_a_correctly_keyed_row_is_left_alone(self):
        from django.apps import apps as django_apps

        mod = self._load()
        tenant = make_tenant("rekey-ok")
        lead = make_lead(tenant, 2)
        lead.phone = E164
        lead.save()
        SuppressedNumber.objects.create(
            tenant=None, phone_hash=SuppressedNumber.key_for(E164), reason="already right",
            source=SuppressedNumber.Source.OPERATOR)

        mod._rekey(django_apps, None)

        self.assertEqual(SuppressedNumber.objects.count(), 1)
        self.assertEqual(SuppressedNumber.objects.get().phone_hash, SuppressedNumber.key_for(E164))
        self.assertFalse(can_call(lead)[0])

    def test_a_stale_row_that_would_collide_is_dropped_not_duplicated(self):
        """Operator suppressed the same line twice, in two formats. The unique constraint
        would reject the update; the correct row already protects, so drop the inert one."""
        from django.apps import apps as django_apps

        mod = self._load()
        tenant = make_tenant("rekey-dupe")
        lead = make_lead(tenant, 3)
        lead.phone = E164
        lead.save()
        SuppressedNumber.objects.create(tenant=None, phone_hash=SuppressedNumber.key_for(E164),
                                        source=SuppressedNumber.Source.OPERATOR)
        SuppressedNumber.objects.create(tenant=None, phone_hash=phone_hash("212-555-0123"),
                                        source=SuppressedNumber.Source.OPERATOR)

        mod._rekey(django_apps, None)

        self.assertEqual(SuppressedNumber.objects.count(), 1)
        self.assertFalse(can_call(lead)[0])


class LeadPhoneRewriteTests(TestCase):
    """S2 — a lead edit must not be a way out of the suppression list."""

    def setUp(self):
        # An ORDINARY tenant user, not staff — the point is that no elevated access is needed.
        self.owner = make_user("supp-patch-owner")
        self.tenant = make_tenant("supp-patch", owner=self.owner)
        self.client_ = auth_client(self.owner)
        self.lead = make_lead(self.tenant, 1)
        self.lead.phone = E164
        self.lead.save()
        SuppressedNumber.objects.create(
            tenant=None, phone_hash=SuppressedNumber.key_for(E164),
            reason="platform block", source=SuppressedNumber.Source.OPERATOR)

    def test_a_reformatted_phone_does_not_escape_suppression(self):
        """Pre-fix: PATCHing to "(212) 555-0123" flipped all three gates False -> True."""
        self.assertFalse(can_call(self.lead)[0])

        resp = self.client_.patch(reverse("lead-detail", args=[self.lead.id]),
                                  {"phone": "(212) 555-0123"}, format="json")
        self.assertIn(resp.status_code, (200, 202))

        self.lead.refresh_from_db()
        self.assertFalse(can_call(self.lead)[0], "reformatting the phone escaped suppression")
        self.assertFalse(can_sms(self.lead)[0])
        self.assertFalse(can_email(self.lead)[0])

    def test_the_stored_phone_is_normalized(self):
        self.client_.patch(reverse("lead-detail", args=[self.lead.id]),
                           {"phone": "(212) 555-0123"}, format="json")
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.phone, E164)

    def test_an_unparseable_phone_is_rejected(self):
        resp = self.client_.patch(reverse("lead-detail", args=[self.lead.id]),
                                  {"phone": "not a phone"}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.phone, E164)

    def test_the_gate_holds_even_if_a_caller_bypasses_the_serializer(self):
        """The real control lives in `key_for`, not in serializer validation — a direct
        model write must not escape either, or the fix depends on every future caller."""
        self.lead.phone = "(212) 555-0123"
        self.lead.save()
        self.assertFalse(can_call(self.lead)[0])

    def test_a_genuinely_different_number_is_still_editable(self):
        """The fix must not freeze the field — correcting a wrong number is legitimate."""
        resp = self.client_.patch(reverse("lead-detail", args=[self.lead.id]),
                                  {"phone": "(415) 555-0199"}, format="json")
        self.assertIn(resp.status_code, (200, 202))
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.phone, "+14155550199")
        self.assertTrue(can_call(self.lead)[0])
