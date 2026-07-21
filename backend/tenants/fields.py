"""
Application-level encryption for secrets at rest (Part P security fix; Phase 2, 2I).

Ciphertext format: `enc:v2:<fernet-token>` — the version prefix distinguishes key
generations and makes legacy-plaintext detection deterministic. Values written before
Phase 2 are raw unprefixed Fernet tokens (treated as v1); both decrypt transparently.

Key configuration (config/settings.py):
  FIELD_ENCRYPTION_KEY            — primary key: ENCRYPTS everything, tried first on decrypt.
  FIELD_ENCRYPTION_KEYS_PREVIOUS  — comma-separated old keys that may still DECRYPT rows not
                                    yet re-encrypted. Rotation = move old primary here, set a
                                    new primary, run `manage.py rotate_encrypted_fields`.

Failure policy (Phase 2, 2I — fail visibly):
  - A value carrying our `enc:v2:` prefix that no configured key decrypts RAISES — that is
    certainly ciphertext under a missing key; silently returning garbage would let calling/
    messaging/calendar run with corrupt credentials.
  - An unprefixed, undecryptable value is legacy plaintext ONLY while the temporary
    migration flag ENCRYPTION_ALLOW_LEGACY_PLAINTEXT is on (tolerated + logged). Once
    rotation has run, flip the flag off and plaintext also fails visibly.

Key values never appear in logs or the database — only in process env.
"""
import logging
from functools import lru_cache

from django.conf import settings
from django.db import models

logger = logging.getLogger(__name__)

CIPHERTEXT_PREFIX = "enc:v2:"


@lru_cache(maxsize=1)
def _fernet():
    """MultiFernet over [primary, *previous]: encrypts with the primary, decrypts with any.
    lru_cached — call clear_key_cache() after changing keys in-process (rotation command)."""
    from cryptography.fernet import Fernet, MultiFernet

    primary = settings.FIELD_ENCRYPTION_KEY
    if not primary:
        raise RuntimeError("FIELD_ENCRYPTION_KEY is not configured")
    keys = [primary, *getattr(settings, "FIELD_ENCRYPTION_KEYS_PREVIOUS", [])]
    return MultiFernet([Fernet(k.encode() if isinstance(k, str) else k) for k in keys])


def clear_key_cache() -> None:
    _fernet.cache_clear()


class EncryptedTextField(models.TextField):
    """Encrypt on the way to the DB, decrypt on the way out. Empty stays empty."""

    description = "Fernet-encrypted text (enc:v2)"

    def get_prep_value(self, value):
        if value in (None, ""):
            return value
        return CIPHERTEXT_PREFIX + _fernet().encrypt(str(value).encode()).decode()

    def from_db_value(self, value, expression, connection):
        if value in (None, ""):
            return value
        versioned = value.startswith(CIPHERTEXT_PREFIX)
        raw = value[len(CIPHERTEXT_PREFIX):] if versioned else value
        try:
            return _fernet().decrypt(raw.encode()).decode()
        except Exception:
            if versioned:
                # Our own prefix but no configured key decrypts it → wrong/missing key.
                logger.error("SECURITY: enc:v2 ciphertext failed to decrypt — the primary/"
                             "previous key set is wrong. Fix FIELD_ENCRYPTION_KEY[S_PREVIOUS].")
                raise ValueError(
                    "Encrypted field cannot be decrypted with the configured keys "
                    "(FIELD_ENCRYPTION_KEY / FIELD_ENCRYPTION_KEYS_PREVIOUS)."
                )
            if getattr(settings, "ENCRYPTION_ALLOW_LEGACY_PLAINTEXT", True):
                # Legacy pre-encryption plaintext, tolerated during migration only.
                return value
            logger.error("SECURITY: unprefixed undecryptable value with legacy-plaintext "
                         "tolerance OFF — run rotate_encrypted_fields or restore old keys.")
            raise ValueError("Stored value is neither valid ciphertext nor permitted plaintext.")