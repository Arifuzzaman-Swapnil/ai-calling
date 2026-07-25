"""Backfill Lead.phone_hash for rows whose stored hash no longer matches their number (S0-3).

Before this, `Lead.save()` computed `phone_hash` only when it was blank, so editing a lead's
phone left the ORIGINAL number's hash behind. Two things key off that hash and both silently
misbehaved on such rows:

  * `crm.utils.dedupe.find_recent_duplicate` — an edited number stopped matching itself, so the
    same person could be re-intaked and auto-dialed;
  * the `SuppressedNumber` tombstone `lead_purge` writes — it hashed the CURRENT number while the
    suppression check for a re-imported lead hashed a different one, leaving a purged DNC number
    re-dialable.

Data-only (RunPython): emits no schema SQL, so the migration-safety CI gate has nothing to flag.
Reversible as a no-op — the corrected hash is strictly more accurate than what it replaced, and
restoring the stale values would only reintroduce the defect.
"""
from django.db import migrations

BATCH = 500


def _rehash(apps, schema_editor):
    from crm.utils.dedupe import phone_hash

    Lead = apps.get_model("crm", "Lead")
    stale = []
    # .iterator() keeps a large lead table off the heap; the queryset is read-only here and
    # the writes go through bulk_update in batches.
    for lead in Lead.objects.exclude(phone="").only("id", "phone", "phone_hash").iterator():
        expected = phone_hash(lead.phone)
        if lead.phone_hash != expected:
            lead.phone_hash = expected
            stale.append(lead)
            if len(stale) >= BATCH:
                Lead.objects.bulk_update(stale, ["phone_hash"])
                stale.clear()
    if stale:
        Lead.objects.bulk_update(stale, ["phone_hash"])


def _noop(apps, schema_editor):
    """Irreversible in substance: the old values were wrong. Declared so the migration can be
    rolled back with the rest of a release without blocking it."""


class Migration(migrations.Migration):

    dependencies = [
        ("crm", "0024_deadletter_idempotencyrecord_and_more"),
    ]

    operations = [
        migrations.RunPython(_rehash, _noop),
    ]
