"""Lead.phone_hash stays consistent with Lead.phone (S0-3).

`phone_hash` used to be computed once, at create, and never again — so editing a lead's number
left the ORIGINAL number's hash behind. Two safety mechanisms key off that hash and both failed
silently on such rows:

  1. `crm.utils.dedupe.find_recent_duplicate` matches on the hash, so an edited number stopped
     matching itself and the same person could be re-intaked and auto-dialed;
  2. `lead_purge` writes a `SuppressedNumber` tombstone from `lead.phone_hash` so a purged DNC
     number can never be laundered back into callability — with a stale hash it suppressed a
     number the lead no longer had, leaving the real one re-dialable.

Run with:  python manage.py test api.tests.test_phone_hash
"""
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from api.tests.test_isolation import _make_tenant
from crm.models import Lead, SuppressedNumber
from crm.utils.dedupe import phone_hash


class LeadPhoneHashTests(TestCase):
    def setUp(self):
        self.tenant, self.user = _make_tenant("phash")

    def test_hash_set_on_create(self):
        lead = Lead.objects.create(tenant=self.tenant, phone="+12025550301")
        self.assertEqual(lead.phone_hash, phone_hash("+12025550301"))

    def test_editing_phone_recomputes_hash(self):
        lead = Lead.objects.create(tenant=self.tenant, phone="+12025550302")
        lead.phone = "+12025550303"
        lead.save()
        lead.refresh_from_db()
        self.assertEqual(lead.phone_hash, phone_hash("+12025550303"))

    def test_update_fields_phone_persists_recomputed_hash(self):
        """The trap: a save(update_fields=["phone"]) would write the new number while leaving
        the stale hash in the database, making the fix a no-op on the exact path that needs it."""
        lead = Lead.objects.create(tenant=self.tenant, phone="+12025550304")
        lead.phone = "+12025550305"
        lead.save(update_fields=["phone"])
        lead.refresh_from_db()
        self.assertEqual(lead.phone_hash, phone_hash("+12025550305"))

    def test_edited_number_is_still_deduped(self):
        from crm.utils.dedupe import find_recent_duplicate

        lead = Lead.objects.create(tenant=self.tenant, phone="+12025550306")
        lead.phone = "+12025550307"
        lead.save(update_fields=["phone"])
        self.assertIsNotNone(find_recent_duplicate("+12025550307", tenant=self.tenant))


class PurgedEditedLeadSuppressionTests(TestCase):
    """End to end: the DNC leak the stale hash caused."""

    def setUp(self):
        self.tenant, self.user = _make_tenant("phashdnc")
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_purge_suppresses_the_number_the_lead_actually_has(self):
        lead = Lead.objects.create(tenant=self.tenant, phone="+12025550310", is_dnc=True)
        # The number is corrected after intake — the case that used to strand the hash.
        lead.phone = "+12025550311"
        lead.save(update_fields=["phone"])

        resp = self.client.post(reverse("lead-purge", args=[lead.id]),
                                {"confirm": "+12025550311"}, format="json")
        self.assertEqual(resp.status_code, 204)

        # The tombstone must cover the CURRENT number, not the one intake first saw.
        self.assertTrue(SuppressedNumber.is_suppressed("+12025550311", tenant=self.tenant))
        self.assertFalse(SuppressedNumber.is_suppressed("+12025550310", tenant=self.tenant))


class PhoneHashBackfillTests(TestCase):
    """crm/0025 repairs rows already stranded in production. The migration body is exercised
    directly — a full migrator round-trip is slow, and the interesting part is the convergence
    rule rather than Django's schema machinery."""

    def setUp(self):
        self.tenant, _ = _make_tenant("phashmig")

    @staticmethod
    def _rehash():
        # The module name starts with a digit, so it cannot be imported with `import`.
        import importlib

        module = importlib.import_module("crm.migrations.0025_backfill_lead_phone_hash")
        return module._rehash

    def test_stale_rows_are_repaired_and_correct_rows_untouched(self):
        from django.apps import apps

        stale = Lead.objects.create(tenant=self.tenant, phone="+12025550320")
        # Strand the hash behind the model's back — .update() bypasses save().
        Lead.objects.filter(pk=stale.pk).update(phone_hash=phone_hash("+19999999999"))
        good = Lead.objects.create(tenant=self.tenant, phone="+12025550321")

        self._rehash()(apps, None)

        stale.refresh_from_db()
        good.refresh_from_db()
        self.assertEqual(stale.phone_hash, phone_hash("+12025550320"))
        self.assertEqual(good.phone_hash, phone_hash("+12025550321"))
