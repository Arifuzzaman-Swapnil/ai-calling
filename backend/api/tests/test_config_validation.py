"""
Unit tests for the Phase 2 (2A) production-config validator, config.validation.

These exercise validate_production_config directly against a fake settings namespace, so no
second Django settings module has to boot. A "safe" baseline is mutated per case.
"""
from types import SimpleNamespace

from cryptography.fernet import Fernet
from django.test import SimpleTestCase

from config.validation import validate_production_config


def _safe_cfg(**overrides):
    cfg = SimpleNamespace(
        ENVIRONMENT="production",
        DEBUG=False,
        DATABASES={"default": {"ENGINE": "django.db.backends.postgresql"}},
        STORAGES={"default": {"BACKEND": "django.core.files.storage.FileSystemStorage"}},
        ALLOW_LOCAL_MEDIA=True,
        ALLOWED_HOSTS=["api.example.com"],
        CORS_ALLOW_ALL_ORIGINS=False,
        CORS_ALLOWED_ORIGINS=["https://app.example.com"],
        FIELD_ENCRYPTION_KEY=Fernet.generate_key().decode(),
        FIELD_ENCRYPTION_KEYS_PREVIOUS=[],
        SECRET_KEY="x" * 60,
        EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
        PUBLIC_BASE_URL="https://api.example.com",
    )
    for k, v in overrides.items():
        setattr(cfg, k, v)
    return cfg


class ProductionConfigValidationTests(SimpleTestCase):
    def test_safe_config_has_no_problems(self):
        problems, warnings = validate_production_config(_safe_cfg())
        self.assertEqual(problems, [])
        self.assertEqual(warnings, [])

    def test_debug_true_in_production_is_rejected(self):
        problems, _ = validate_production_config(_safe_cfg(DEBUG=True))
        self.assertTrue(any("DJANGO_DEBUG must be False" in p for p in problems))

    def test_sqlite_is_rejected(self):
        cfg = _safe_cfg(DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3"}})
        problems, _ = validate_production_config(cfg)
        self.assertTrue(any("SQLite" in p for p in problems))

    def test_local_media_without_ack_is_rejected(self):
        problems, _ = validate_production_config(_safe_cfg(ALLOW_LOCAL_MEDIA=False))
        self.assertTrue(any("Protected media" in p for p in problems))

    def test_unverified_twilio_webhooks_rejected_outside_local(self):
        """S0-4: the dev-only bypass for unsigned Twilio callbacks must not reach a deploy."""
        cfg = _safe_cfg(ALLOW_UNVERIFIED_TWILIO_WEBHOOKS=True)
        problems, _ = validate_production_config(cfg)
        self.assertTrue(any("ALLOW_UNVERIFIED_TWILIO_WEBHOOKS" in p for p in problems))

    def test_private_s3_storage_satisfies_media_guard(self):
        cfg = _safe_cfg(
            ALLOW_LOCAL_MEDIA=False,
            STORAGES={"default": {"BACKEND": "storages.backends.s3.S3Storage"}},
        )
        problems, _ = validate_production_config(cfg)
        self.assertFalse(any("Protected media" in p for p in problems))

    def test_localhost_allowed_hosts_is_rejected(self):
        problems, _ = validate_production_config(_safe_cfg(ALLOWED_HOSTS=["localhost", "127.0.0.1"]))
        self.assertTrue(any("ALLOWED_HOSTS" in p for p in problems))

    def test_wildcard_allowed_hosts_is_rejected(self):
        problems, _ = validate_production_config(_safe_cfg(ALLOWED_HOSTS=["api.example.com", "*"]))
        self.assertTrue(any("wildcard" in p for p in problems))

    def test_localhost_only_cors_is_rejected(self):
        problems, _ = validate_production_config(_safe_cfg(CORS_ALLOWED_ORIGINS=["http://localhost:5173"]))
        self.assertTrue(any("CORS_ALLOWED_ORIGINS" in p for p in problems))

    def test_cors_allow_all_is_rejected(self):
        problems, _ = validate_production_config(_safe_cfg(CORS_ALLOW_ALL_ORIGINS=True))
        self.assertTrue(any("CORS_ALLOW_ALL_ORIGINS" in p for p in problems))

    def test_placeholder_secret_key_is_rejected(self):
        problems, _ = validate_production_config(_safe_cfg(SECRET_KEY="change-me-to-a-long-random-string"))
        self.assertTrue(any("SECRET_KEY" in p for p in problems))

    def test_short_secret_key_is_rejected(self):
        problems, _ = validate_production_config(_safe_cfg(SECRET_KEY="short"))
        self.assertTrue(any("SECRET_KEY" in p for p in problems))

    def test_invalid_fernet_key_is_rejected(self):
        problems, _ = validate_production_config(_safe_cfg(FIELD_ENCRYPTION_KEY="not-a-valid-fernet-key"))
        self.assertTrue(any("FIELD_ENCRYPTION_KEY" in p for p in problems))

    def test_invalid_previous_fernet_key_is_rejected(self):
        cfg = _safe_cfg(FIELD_ENCRYPTION_KEYS_PREVIOUS=["garbage"])
        problems, _ = validate_production_config(cfg)
        self.assertTrue(any("FIELD_ENCRYPTION_KEYS_PREVIOUS" in p for p in problems))

    def test_console_email_is_a_warning_not_a_problem(self):
        problems, warnings = validate_production_config(
            _safe_cfg(EMAIL_BACKEND="django.core.mail.backends.console.EmailBackend")
        )
        self.assertEqual(problems, [])
        self.assertTrue(any("EMAIL_BACKEND" in w for w in warnings))

    def test_non_https_public_base_url_is_a_warning(self):
        _, warnings = validate_production_config(_safe_cfg(PUBLIC_BASE_URL="http://api"))
        self.assertTrue(any("PUBLIC_BASE_URL" in w for w in warnings))
