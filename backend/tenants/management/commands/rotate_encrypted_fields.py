"""
Encrypted-field re-encryption (Phase 2, Workstream 2I).

    python manage.py rotate_encrypted_fields --dry-run
    python manage.py rotate_encrypted_fields --execute --confirm=rotate

Procedure (zero-downtime):
  1. Move the old FIELD_ENCRYPTION_KEY into FIELD_ENCRYPTION_KEYS_PREVIOUS and set a new
     primary. Restart services — old rows still decrypt via the previous keys.
  2. Run this command with --execute: every encrypted value is decrypted (with whichever key
     matches, or taken as tolerated legacy plaintext) and re-written under the NEW primary
     with the enc:v2 prefix.
  3. Verify --dry-run reports 0 pending, then remove the previous key from the env and set
     ENCRYPTION_ALLOW_LEGACY_PLAINTEXT=False.

Idempotent + resumable: values already under the primary are skipped, so a partially
completed run can simply be re-run. Undecryptable values are REPORTED, never overwritten.
Secret VALUES are never printed — only model/pk/field names and counts.
"""
from django.core.management.base import BaseCommand, CommandError

# Every EncryptedTextField in the schema (post-merge audit: 10 fields, 5 models). Must stay in
# sync with the EncryptedTextField columns in tenants/models.py + crm/models.py — a missing field
# is never re-encrypted, so after a key rotation + ENCRYPTION_ALLOW_LEGACY_PLAINTEXT=False it
# becomes undecryptable. telnyx_api_key / gemini_api_key / TenantWebhook.secret were the
# multi-brain-side additions the fork's original list didn't know about.
ENCRYPTED_FIELDS = [
    ("tenants", "TenantConfig", ["twilio_account_sid", "twilio_auth_token",
                                 "google_client_secret", "telnyx_api_key"]),
    ("tenants", "PlatformSetting", ["openai_api_key", "gemini_api_key"]),
    ("tenants", "TenantWebhook", ["secret"]),
    ("crm", "SheetSource", ["service_account_json"]),
    ("crm", "GoogleAccount", ["access_token", "refresh_token"]),
]


def _raw_stored_value(model, pk, column):
    """The value as stored in the DB. NB: values_list()/only() still run from_db_value (the
    decrypt converter), so raw SQL is the only honest way to see the ciphertext."""
    from django.db import connection

    with connection.cursor() as cur:
        cur.execute(
            f'SELECT "{column}" FROM "{model._meta.db_table}" WHERE '
            f'"{model._meta.pk.column}" = %s', [pk])
        row = cur.fetchone()
    return row[0] if row else None


class Command(BaseCommand):
    help = "Re-encrypt every EncryptedTextField value under the current primary key."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true",
                            help="Report what would change; write nothing.")
        parser.add_argument("--execute", action="store_true", help="Perform the rewrite.")
        parser.add_argument("--confirm", default="",
                            help="Must be 'rotate' together with --execute.")

    def handle(self, *args, **opts):
        from cryptography.fernet import Fernet

        from django.apps import apps
        from django.conf import settings
        from django.db import router  # noqa: F401  (single-db today; kept explicit)

        from tenants.fields import CIPHERTEXT_PREFIX, clear_key_cache

        if opts["execute"] and opts["confirm"] != "rotate":
            raise CommandError("Refusing to execute without --confirm=rotate.")
        if not opts["execute"] and not opts["dry_run"]:
            opts["dry_run"] = True  # default to the safe mode

        clear_key_cache()  # never re-encrypt with a stale in-process key set
        primary = Fernet(settings.FIELD_ENCRYPTION_KEY.encode()
                         if isinstance(settings.FIELD_ENCRYPTION_KEY, str)
                         else settings.FIELD_ENCRYPTION_KEY)

        total_current = total_rotate = total_broken = 0
        for app_label, model_name, fields in ENCRYPTED_FIELDS:
            model = apps.get_model(app_label, model_name)
            # defer() the encrypted columns: instantiating a row must NOT eagerly decrypt
            # them, or one broken value would crash the whole sweep before the per-field
            # error handling below can report it.
            for pk in list(model.objects.values_list("pk", flat=True)):
                row = model.objects.defer(*fields).get(pk=pk)
                changed = []
                for field in fields:
                    raw = _raw_stored_value(model, row.pk, model._meta.get_field(field).column)
                    if raw in (None, ""):
                        continue
                    body = raw[len(CIPHERTEXT_PREFIX):] if raw.startswith(CIPHERTEXT_PREFIX) else raw

                    # Already under the primary? → current, skip (idempotent/resumable).
                    try:
                        primary.decrypt(body.encode())
                        if raw.startswith(CIPHERTEXT_PREFIX):
                            total_current += 1
                            continue
                        # decrypts with primary but unprefixed → rewrite to add the prefix
                    except Exception:
                        pass

                    # Decryptable at all (previous keys / legacy plaintext)? getattr uses the
                    # field's from_db_value → plaintext value or raises for broken ciphertext.
                    try:
                        plaintext = getattr(row, field)
                    except Exception:
                        total_broken += 1
                        self.stderr.write(self.style.ERROR(
                            f"BROKEN {app_label}.{model_name}#{row.pk}.{field} — no configured "
                            f"key decrypts it (left untouched; restore the right previous key)"))
                        continue
                    if plaintext in (None, ""):
                        continue
                    changed.append(field)
                    if opts["execute"]:
                        setattr(row, field, plaintext)  # get_prep_value re-encrypts w/ primary
                if changed:
                    total_rotate += len(changed)
                    if opts["execute"]:
                        row.save(update_fields=changed)
                        self.stdout.write(f"rotated {app_label}.{model_name}#{row.pk}: "
                                          f"{', '.join(changed)}")
                    else:
                        self.stdout.write(f"would rotate {app_label}.{model_name}#{row.pk}: "
                                          f"{', '.join(changed)}")

        mode = "EXECUTED" if opts["execute"] else "DRY RUN"
        summary = (f"{mode}: {total_rotate} value(s) "
                   f"{'re-encrypted' if opts['execute'] else 'pending rotation'}, "
                   f"{total_current} already current, {total_broken} broken")
        if total_broken:
            self.stderr.write(self.style.ERROR(summary))
            raise SystemExit(1)
        self.stdout.write(self.style.SUCCESS(summary))