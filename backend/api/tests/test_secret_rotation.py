"""
Phase 2 (2I) secret-rotation tests: versioned ciphertext, previous-key decryption, legacy
plaintext gating, visible invalid-ciphertext failure, and the rotate_encrypted_fields command.

NB: BOTH values_list() and QuerySet.update() run the field converters (from_db_value /
get_prep_value), so raw ciphertext reads/writes in these tests go through SQL directly —
the same reason the rotation command reads via cursor.
"""
from io import StringIO

from cryptography.fernet import Fernet
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings

from tenants.fields import CIPHERTEXT_PREFIX, clear_key_cache
from tenants.models import PlatformSetting

OLD_KEY = Fernet.generate_key().decode()
NEW_KEY = Fernet.generate_key().decode()

_TABLE = PlatformSetting._meta.db_table


def _read_raw(pk):
    with connection.cursor() as cur:
        cur.execute(f'SELECT "openai_api_key" FROM "{_TABLE}" WHERE "id" = %s', [pk])
        return cur.fetchone()[0]


def _write_raw(pk, value):
    with connection.cursor() as cur:
        cur.execute(f'UPDATE "{_TABLE}" SET "openai_api_key" = %s WHERE "id" = %s', [value, pk])


class VersionedCiphertextTests(TestCase):
    def tearDown(self):
        clear_key_cache()

    def test_new_writes_carry_v2_prefix_and_round_trip(self):
        ps = PlatformSetting.load()
        ps.openai_api_key = "sk-test-123"
        ps.save()
        raw = _read_raw(ps.pk)
        self.assertTrue(raw.startswith(CIPHERTEXT_PREFIX))
        self.assertNotIn("sk-test-123", raw)
        ps.refresh_from_db()
        self.assertEqual(ps.openai_api_key, "sk-test-123")

    def test_legacy_unprefixed_ciphertext_still_decrypts(self):
        from django.conf import settings as dj_settings

        legacy = Fernet(dj_settings.FIELD_ENCRYPTION_KEY.encode()).encrypt(b"legacy-secret").decode()
        ps = PlatformSetting.load()
        _write_raw(ps.pk, legacy)
        ps.refresh_from_db()
        self.assertEqual(ps.openai_api_key, "legacy-secret")

    def test_previous_key_decrypts_during_transition(self):
        old_token = CIPHERTEXT_PREFIX + Fernet(OLD_KEY.encode()).encrypt(b"rotated-secret").decode()
        ps = PlatformSetting.load()
        _write_raw(ps.pk, old_token)
        with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY,
                               FIELD_ENCRYPTION_KEYS_PREVIOUS=[OLD_KEY]):
            clear_key_cache()
            ps.refresh_from_db()
            self.assertEqual(ps.openai_api_key, "rotated-secret")
        clear_key_cache()

    def test_v2_ciphertext_under_unknown_key_fails_visibly(self):
        orphan = CIPHERTEXT_PREFIX + Fernet(Fernet.generate_key()).encrypt(b"lost").decode()
        ps = PlatformSetting.load()
        _write_raw(ps.pk, orphan)
        with self.assertRaises(ValueError):
            PlatformSetting.objects.get(pk=ps.pk)

    def test_plaintext_tolerated_only_with_flag(self):
        ps = PlatformSetting.load()
        _write_raw(ps.pk, "raw-plaintext-key")
        with override_settings(ENCRYPTION_ALLOW_LEGACY_PLAINTEXT=True):
            got = PlatformSetting.objects.get(pk=ps.pk)
            self.assertEqual(got.openai_api_key, "raw-plaintext-key")
        with override_settings(ENCRYPTION_ALLOW_LEGACY_PLAINTEXT=False):
            with self.assertRaises(ValueError):
                PlatformSetting.objects.get(pk=ps.pk)


class RotateCommandTests(TestCase):
    def tearDown(self):
        clear_key_cache()

    def test_dry_run_reports_and_writes_nothing(self):
        ps = PlatformSetting.load()
        _write_raw(ps.pk, "plain-old-value")
        out = StringIO()
        call_command("rotate_encrypted_fields", "--dry-run", stdout=out)
        self.assertIn("would rotate", out.getvalue())
        self.assertEqual(_read_raw(ps.pk), "plain-old-value")  # untouched

    def test_execute_requires_confirm(self):
        from django.core.management.base import CommandError

        with self.assertRaises(CommandError):
            call_command("rotate_encrypted_fields", "--execute")

    def test_execute_re_encrypts_legacy_plaintext_and_is_idempotent(self):
        ps = PlatformSetting.load()
        _write_raw(ps.pk, "plain-old-value")
        call_command("rotate_encrypted_fields", "--execute", "--confirm=rotate",
                     stdout=StringIO())
        raw = _read_raw(ps.pk)
        self.assertTrue(raw.startswith(CIPHERTEXT_PREFIX))
        ps.refresh_from_db()
        self.assertEqual(ps.openai_api_key, "plain-old-value")
        # Second run: nothing left to rotate.
        out2 = StringIO()
        call_command("rotate_encrypted_fields", "--execute", "--confirm=rotate", stdout=out2)
        self.assertIn("0 value(s) re-encrypted", out2.getvalue())

    def test_full_rotation_old_to_new_key(self):
        # Write under OLD as primary, rotate to NEW with OLD in previous, verify round trip.
        with override_settings(FIELD_ENCRYPTION_KEY=OLD_KEY, FIELD_ENCRYPTION_KEYS_PREVIOUS=[]):
            clear_key_cache()
            ps = PlatformSetting.load()
            ps.openai_api_key = "the-secret"
            ps.save()
        with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY,
                               FIELD_ENCRYPTION_KEYS_PREVIOUS=[OLD_KEY]):
            clear_key_cache()
            call_command("rotate_encrypted_fields", "--execute", "--confirm=rotate",
                         stdout=StringIO())
        # Old key GONE from config — value must decrypt under the new primary alone.
        with override_settings(FIELD_ENCRYPTION_KEY=NEW_KEY, FIELD_ENCRYPTION_KEYS_PREVIOUS=[]):
            clear_key_cache()
            ps = PlatformSetting.objects.get(pk=PlatformSetting.load().pk)
            self.assertEqual(ps.openai_api_key, "the-secret")

    def test_broken_ciphertext_is_reported_not_overwritten(self):
        orphan = CIPHERTEXT_PREFIX + Fernet(Fernet.generate_key()).encrypt(b"lost").decode()
        ps = PlatformSetting.load()
        _write_raw(ps.pk, orphan)
        err = StringIO()
        with self.assertRaises(SystemExit):
            call_command("rotate_encrypted_fields", "--execute", "--confirm=rotate",
                         stdout=StringIO(), stderr=err)
        self.assertIn("BROKEN", err.getvalue())
        self.assertEqual(_read_raw(ps.pk), orphan)  # left untouched for key recovery
