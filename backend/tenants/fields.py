"""
Application-level encryption for secrets at rest (Part P security fix).
Stores Fernet ciphertext in a TextField; transparently decrypts on read.
Key = settings.FIELD_ENCRYPTION_KEY (keep OUT of the database; rotate carefully).
"""
from functools import lru_cache

from django.conf import settings
from django.db import models


@lru_cache(maxsize=1)
def _fernet():
    from cryptography.fernet import Fernet

    key = settings.FIELD_ENCRYPTION_KEY
    if not key:
        raise RuntimeError("FIELD_ENCRYPTION_KEY is not configured")
    return Fernet(key.encode() if isinstance(key, str) else key)


class EncryptedTextField(models.TextField):
    """Encrypt on the way to the DB, decrypt on the way out. Empty stays empty."""

    description = "Fernet-encrypted text"

    def get_prep_value(self, value):
        if value in (None, ""):
            return value
        return _fernet().encrypt(str(value).encode()).decode()

    def from_db_value(self, value, expression, connection):
        if value in (None, ""):
            return value
        try:
            return _fernet().decrypt(value.encode()).decode()
        except Exception:
            # Tolerate plaintext/legacy values rather than crashing reads.
            return value
