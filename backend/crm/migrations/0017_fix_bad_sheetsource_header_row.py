"""Backfill pre-existing corrupt SheetSource.header_row rows.

The old write path did `int(data.get("header_row") or 1)`. Because "0" is a truthy string
the `or 1` fallback never fired, so a `0` was stored. `header_row` is a
PositiveSmallIntegerField (0 is allowed), and `sheets_sync` reads `values[header_row - 1]`,
i.e. `values[-1]` — silently making the sheet's LAST row the header. The write path now
validates 1..1000 (tenants/sheets_views.py), but rows saved before that fix still hold 0.
This one-shot data migration clamps any header_row < 1 up to 1.
"""
from django.db import migrations


def fix_bad_header_rows(apps, schema_editor):
    SheetSource = apps.get_model("crm", "SheetSource")
    SheetSource.objects.filter(header_row__lt=1).update(header_row=1)


def noop(apps, schema_editor):
    # Irreversible by design: the original bad value (0) carried no information worth
    # restoring, and any row already at 1 is indistinguishable from a corrected one.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("crm", "0016_calllog_prompt_version_calllog_trace_callanalysis"),
    ]

    operations = [
        migrations.RunPython(fix_bad_header_rows, noop),
    ]
