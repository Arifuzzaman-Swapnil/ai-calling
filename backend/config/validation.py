"""
Production configuration validation (Phase 2, Workstream 2A).

Fail fast at boot when a deployment is configured unsafely, rather than degrading silently.
Called once at the tail of config/settings.py and only for non-local environments — local dev
and the offline CI suite (DJANGO_DEBUG=True, no DJANGO_ENV) are unaffected, so the existing
SECRET_KEY / FIELD_ENCRYPTION_KEY / CELERY_ENABLED guards keep behaving exactly as before.

`validate_production_config` returns (problems, warnings): the caller raises
ImproperlyConfigured if `problems` is non-empty (so every problem is reported at once instead
of one-per-restart), and emits `warnings` via the warnings module (non-fatal coherence hints).
"""
from __future__ import annotations

import os

# Hosts/origins that are never valid for a real production deployment.
_UNSAFE_HOSTS = {"*", "localhost", "127.0.0.1", "0.0.0.0", "[::1]", "::1"}
_SECRET_PLACEHOLDER_MARKERS = ("change-me", "changeme", "insecure", "placeholder", "example")


def _valid_fernet(key) -> bool:
    from cryptography.fernet import Fernet

    Fernet(key.encode() if isinstance(key, str) else key)  # raises if malformed
    return True


def validate_production_config(cfg) -> tuple[list[str], list[str]]:
    """Validate a settings module `cfg`. Returns (problems, warnings)."""
    problems: list[str] = []
    warnings: list[str] = []

    environment = getattr(cfg, "ENVIRONMENT", "local")
    debug = bool(getattr(cfg, "DEBUG", False))

    # 1. DEBUG must be off in staging/production (debug disables every prod guard + leaks tracebacks).
    if environment in ("staging", "production") and debug:
        problems.append(
            f"DJANGO_DEBUG must be False when DJANGO_ENV={environment} — debug mode disables "
            "the production security guards and leaks tracebacks."
        )

    # 2. Reject SQLite outside local dev — production/staging must use PostgreSQL.
    engine = cfg.DATABASES.get("default", {}).get("ENGINE", "")
    if "sqlite" in engine:
        problems.append(
            "SQLite is not supported outside local dev — set DATABASE_URL to a PostgreSQL DSN "
            "(the booking-concurrency select_for_update guards are a no-op on SQLite)."
        )

    # 3. Protected media (recordings, KB uploads) must not be publicly served from local disk.
    #    Private object storage (S3) is fine; local FileSystemStorage is only acceptable when
    #    nginx serves `location /media/` as `internal;` (X-Accel only), which the operator
    #    acknowledges by setting ALLOW_LOCAL_MEDIA=True.
    default_backend = ""
    if hasattr(cfg, "STORAGES"):
        default_backend = cfg.STORAGES.get("default", {}).get("BACKEND", "")
    uses_private_object_store = "s3" in default_backend.lower()
    if not uses_private_object_store and not getattr(cfg, "ALLOW_LOCAL_MEDIA", False):
        problems.append(
            "Protected media would be served from local disk. Configure private object storage "
            "(RECORDINGS_S3_BUCKET), or set ALLOW_LOCAL_MEDIA=True AFTER confirming nginx serves "
            "`location /media/` as `internal;` — recordings must never be publicly downloadable "
            "at /media/<path> (bypasses the auth-gated /api/calls/<id>/recording view)."
        )

    # 3a. Object-storage configuration must be COMPLETE, not just present (Phase 3, P3-08).
    #     Each of these fails at the first recording upload — i.e. forty minutes into a live
    #     call, in a Celery worker, where nobody is watching. Boot is the right place.
    if uses_private_object_store:
        has_named_creds = bool(getattr(cfg, "RECORDINGS_S3_ACCESS_KEY_ID", "")
                               and getattr(cfg, "RECORDINGS_S3_SECRET_ACCESS_KEY", ""))
        has_ambient_creds = bool(os.environ.get("AWS_ACCESS_KEY_ID")
                                 or os.environ.get("AWS_PROFILE")
                                 or os.environ.get("AWS_ROLE_ARN"))
        if not (has_named_creds or has_ambient_creds):
            problems.append(
                "RECORDINGS_S3_BUCKET is set but no credentials are resolvable — set "
                "RECORDINGS_S3_ACCESS_KEY_ID/RECORDINGS_S3_SECRET_ACCESS_KEY. There is no "
                "instance profile on a VPS, so boto3's ambient chain will find nothing and "
                "every recording upload will fail."
            )
        options = {}
        if hasattr(cfg, "STORAGES"):
            options = cfg.STORAGES.get("default", {}).get("OPTIONS", {}) or {}
        if options.get("endpoint_url") and not options.get("region_name"):
            problems.append(
                "RECORDINGS_S3_ENDPOINT is set but RECORDINGS_S3_REGION is empty. "
                "Cloudflare R2 requires the literal region 'auto'; an empty region produces "
                "an opaque SigV4 signature failure at upload time."
            )

    # 3b. Unsigned Twilio webhooks are a local-development convenience only (S0-4). Accepting
    #     them in a deployed environment lets anyone who can reach the host forge SMS-status and
    #     recording callbacks, and drive messages_send.
    if getattr(cfg, "ALLOW_UNVERIFIED_TWILIO_WEBHOOKS", False):
        problems.append(
            "ALLOW_UNVERIFIED_TWILIO_WEBHOOKS must be False outside local development — it "
            "accepts forged Twilio callbacks on the SMS-status, recording and message-send "
            "endpoints. Configure TWILIO_AUTH_TOKEN instead."
        )

    # 4. ALLOWED_HOSTS must be real hostnames — not empty, wildcard, or localhost-only.
    hosts = [h.strip() for h in cfg.ALLOWED_HOSTS if h and str(h).strip()]
    if not hosts or all(h in _UNSAFE_HOSTS for h in hosts):
        problems.append(
            f"DJANGO_ALLOWED_HOSTS is unsafe for production ({cfg.ALLOWED_HOSTS!r}) — set it to "
            "your real host(s); empty, '*', and localhost-only are rejected."
        )
    elif "*" in hosts:
        problems.append("DJANGO_ALLOWED_HOSTS must not contain the '*' wildcard in production.")

    # 5. CORS must not be wide open or localhost-only.
    if getattr(cfg, "CORS_ALLOW_ALL_ORIGINS", False):
        problems.append("CORS_ALLOW_ALL_ORIGINS must not be True in production.")
    cors = [o.strip() for o in getattr(cfg, "CORS_ALLOWED_ORIGINS", []) if o and str(o).strip()]
    if cors and all(("localhost" in o or "127.0.0.1" in o) for o in cors):
        problems.append(
            f"CORS_ALLOWED_ORIGINS is localhost-only ({cfg.CORS_ALLOWED_ORIGINS!r}) — set your "
            "real frontend origin(s) for production."
        )

    # 6. FIELD_ENCRYPTION_KEY (and any rotation previous-keys) must be valid Fernet keys — parse
    #    now at boot instead of failing lazily on the first encrypt/decrypt in production.
    try:
        _valid_fernet(cfg.FIELD_ENCRYPTION_KEY)
    except Exception as exc:
        problems.append(f"FIELD_ENCRYPTION_KEY is not a valid Fernet key: {exc}")
    for prev in getattr(cfg, "FIELD_ENCRYPTION_KEYS_PREVIOUS", []) or []:
        try:
            _valid_fernet(prev)
        except Exception as exc:
            problems.append(f"A FIELD_ENCRYPTION_KEYS_PREVIOUS entry is not a valid Fernet key: {exc}")

    # 7. SECRET_KEY strength: reject short or placeholder keys (but tolerate an already-deployed
    #    long random key that merely differs from the dev literal).
    secret = cfg.SECRET_KEY or ""
    lowered = secret.lower()
    if len(secret) < 32 or any(m in lowered for m in _SECRET_PLACEHOLDER_MARKERS):
        problems.append(
            "DJANGO_SECRET_KEY is too short or looks like a placeholder — generate a long random "
            'value: python -c "from django.core.management.utils import get_random_secret_key as g; print(g())"'
        )

    # ── Non-fatal coherence warnings ──
    if "console" in getattr(cfg, "EMAIL_BACKEND", ""):
        warnings.append(
            "EMAIL_BACKEND is the console backend — configure SMTP for production or "
            "confirmation/reminder emails are silently dropped."
        )
    if not getattr(cfg, "PUBLIC_BASE_URL", "").startswith("https://"):
        warnings.append(
            "PUBLIC_BASE_URL is not https:// — carrier webhooks/function callbacks target this "
            "URL and providers require TLS in production."
        )

    return problems, warnings
