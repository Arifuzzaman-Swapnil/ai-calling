"""Re-key SuppressedNumber rows that were hashed from un-normalised operator input (S1).

`tenants.admin_views.suppress_number` used to hash the operator's raw string, while every
enforcement gate hashes normalised E.164. So a row created by typing "(212) 555-0123" carries
the hash of that literal text and blocks nobody — the operator saw "Suppressed platform-wide"
and got no protection at all.

WHAT THIS MIGRATION CAN AND CANNOT DO
-------------------------------------
`SuppressedNumber` deliberately stores ONLY the sha256 hash; the raw number never persists.
A hash cannot be reversed, so there is no way to simply recompute these rows.

What it CAN do is recover the subset that matters most. For every lead in the CRM we render
that lead's number in the formats an operator plausibly types, hash each, and look for a
suppression row carrying one of those hashes. A hit is proof: that row was created to block
this lead and currently does not. Those rows are re-keyed to the E.164 hash.

What it CANNOT do is fix a suppression for a number that has no lead in the CRM — a
complaint call-in, a pre-emptive block. Nothing links those rows to any number we still know.
They stay inert, and the only remedy is re-entering them. The migration prints a count so the
operator knows how many are in that state; docs/operations/ carries the instruction.

Data-only (RunPython): no schema SQL, so the migration-safety CI gate has nothing to flag.
"""
from django.db import migrations

# Every rendering of one number an operator might reasonably paste or type.
_FORMATS = ("E164", "INTERNATIONAL", "NATIONAL", "RFC3966")


def _variants(e164: str) -> set[str]:
    """Plausible written forms of one E.164 number, including the digit-only ones."""
    import phonenumbers

    out = {e164}
    try:
        num = phonenumbers.parse(e164, None)
    except phonenumbers.NumberParseException:
        return out

    for name in _FORMATS:
        try:
            out.add(phonenumbers.format_number(num, getattr(phonenumbers.PhoneNumberFormat, name)))
        except Exception:
            continue

    national = str(num.national_number)
    country = str(num.country_code)
    out.update({
        national,                                    # 2125550123
        f"{country}{national}",                      # 12125550123
        f"+{country} {national}",
    })
    # Punctuation the library never emits but humans do.
    if len(national) == 10:
        a, b, c = national[:3], national[3:6], national[6:]
        out.update({
            f"({a}) {b}-{c}", f"({a}){b}-{c}", f"{a}-{b}-{c}", f"{a}.{b}.{c}",
            f"{a} {b} {c}", f"+{country} ({a}) {b}-{c}", f"+{country}-{a}-{b}-{c}",
        })
    return {v for v in out if v}


def _rekey(apps, schema_editor):
    from crm.models import SuppressedNumber as _Live  # for key_for only — not a data access
    from crm.utils.dedupe import phone_hash
    from crm.utils.validate import canonical_phone

    key_for = _Live.key_for

    Lead = apps.get_model("crm", "Lead")
    Suppressed = apps.get_model("crm", "SuppressedNumber")

    if not Suppressed.objects.exists():
        return

    live = set(Suppressed.objects.values_list("phone_hash", flat=True))

    # stale hash -> correct hash, built only from numbers we can still see.
    repair: dict[str, str] = {}
    seen_numbers: set[str] = set()
    correct_hashes: set[str] = set()
    for phone in (Lead.objects.exclude(phone="")
                  .values_list("phone", flat=True).iterator()):
        e164 = canonical_phone(phone)
        if not e164 or e164 in seen_numbers:
            continue
        seen_numbers.add(e164)
        correct = key_for(e164)
        correct_hashes.add(correct)
        for variant in _variants(e164):
            h = phone_hash(variant)
            if h != correct and h in live:
                repair[h] = correct

    repaired = collided = 0
    for stale, correct in repair.items():
        for row in Suppressed.objects.filter(phone_hash=stale):
            # The correct key may already exist for this tenant (operator suppressed the
            # number twice, once in each format). The unique constraint would reject the
            # update, and the correctly-keyed row already provides the protection — so the
            # inert duplicate is dropped rather than kept as confusing dead weight.
            if Suppressed.objects.filter(tenant_id=row.tenant_id,
                                         phone_hash=correct).exists():
                row.delete()
                collided += 1
            else:
                row.phone_hash = correct
                row.save(update_fields=["phone_hash"])
                repaired += 1

    # Membership-test in Python rather than a WHERE ... NOT IN (<every lead hash>) clause,
    # which would be one enormous bound-parameter list on a real tenant table.
    unmatched = sum(1 for h in Suppressed.objects.values_list("phone_hash", flat=True)
                    if h not in correct_hashes)

    if repaired or collided:
        print(f"\n  SuppressedNumber: re-keyed {repaired}, dropped {collided} inert duplicate(s).")
    if unmatched:
        print(f"  SuppressedNumber: {unmatched} row(s) match no lead in the CRM. If any were "
              f"created before this release by typing a non-E.164 number, they are inert and "
              f"must be re-added — a hash cannot be reversed to check. See "
              f"docs/operations/SUPPRESSION_REKEY.md")


def _noop(apps, schema_editor):
    """Irreversible in substance: the old keys were wrong and blocked nothing."""


class Migration(migrations.Migration):

    dependencies = [
        ("crm", "0031_appointment_collected_appointment_question_set_and_more"),
    ]

    operations = [
        migrations.RunPython(_rekey, _noop),
    ]
