"""Tier-1 data migration: crm/0017 clamps pre-existing corrupt SheetSource.header_row (0) to 1.

Runs the migration's forward function directly against the real model registry — the
`header_row < 1` filter + update is the whole contract, so exercising it on a row forced to
0 (mirroring the old `int("0" or 1)` bug) proves the backfill without the full executor.
"""
import importlib

from django.apps import apps as global_apps
from django.test import TestCase

from api.tests.test_isolation import _make_tenant
from crm.models import SheetSource


class HeaderRowBackfillMigrationTests(TestCase):
    def test_corrupt_header_rows_are_clamped_and_good_rows_untouched(self):
        tenant, _ = _make_tenant("hdr_mig")
        good = SheetSource.objects.create(
            tenant=tenant, name="good", spreadsheet_id="sheet-good", header_row=3
        )
        bad = SheetSource.objects.create(
            tenant=tenant, name="bad", spreadsheet_id="sheet-bad"
        )
        # Force the corrupt value the way the old write path persisted it — .update() skips
        # field/write validation, so it reproduces a genuine pre-fix row.
        SheetSource.objects.filter(pk=bad.pk).update(header_row=0)

        # The fork shipped this backfill as its own crm/0017; on the integrated tree it was ported
        # into crm/0024 (alongside the other net-new schema) with the SAME function name.
        mod = importlib.import_module(
            "crm.migrations.0024_deadletter_idempotencyrecord_and_more"
        )
        mod.fix_bad_header_rows(global_apps, None)

        bad.refresh_from_db()
        good.refresh_from_db()
        self.assertEqual(bad.header_row, 1)   # clamped up
        self.assertEqual(good.header_row, 3)  # left alone
