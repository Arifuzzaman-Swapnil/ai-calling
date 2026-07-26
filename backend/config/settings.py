"""
Django settings for the Jahid Khan AI Calling System backend.

Env-driven via django-environ. See `.env.example`.
"""
import datetime as _dt
import sys
from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(
    DJANGO_DEBUG=(bool, False),
    DJANGO_ALLOWED_HOSTS=(list, ["localhost", "127.0.0.1"]),
    CELERY_ENABLED=(bool, False),
    CALL_WINDOW_START_HOUR=(int, 9),
    CALL_WINDOW_END_HOUR=(int, 20),
)

# Read .env if present (dev). In prod, real env vars take precedence.
env_file = BASE_DIR / ".env"
if env_file.exists():
    environ.Env.read_env(str(env_file))

SECRET_KEY = env("DJANGO_SECRET_KEY", default="dev-insecure-change-me")
DEBUG = env("DJANGO_DEBUG")
ALLOWED_HOSTS = env("DJANGO_ALLOWED_HOSTS")

# Deployment environment marker (Phase 2, 2A): local | staging | production. Distinct from
# DEBUG so that DEBUG=True in a staging/production env is itself a detectable misconfiguration
# (see config/validation.py). Also reused for Sentry environment/release tagging (2K).
ENVIRONMENT = env("DJANGO_ENV", default="local")

# Refuse to boot in production with the insecure dev SECRET_KEY (security fix, Part P).
if not DEBUG and SECRET_KEY == "dev-insecure-change-me":
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured("DJANGO_SECRET_KEY must be set in production.")

# Fernet key for encrypting tenant secrets at rest (tenants.fields.EncryptedTextField).
# Dev fallback is a VALID but insecure Fernet key (base64url of 32 zero-bytes) so values
# decrypt across restarts; generate a real one for prod: Fernet.generate_key().
FIELD_ENCRYPTION_KEY = env(
    "FIELD_ENCRYPTION_KEY", default="MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
)
if not DEBUG and FIELD_ENCRYPTION_KEY == "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=":
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured("FIELD_ENCRYPTION_KEY must be set in production.")

# Key rotation (Phase 2, 2I): previous keys may still DECRYPT rows not yet re-encrypted;
# the primary alone encrypts. Rotate = move the old primary here, set a new primary, run
# `manage.py rotate_encrypted_fields --execute --confirm=rotate`. Validated at prod boot
# (config/validation.py).
FIELD_ENCRYPTION_KEYS_PREVIOUS = [
    k.strip() for k in env("FIELD_ENCRYPTION_KEYS_PREVIOUS", default="").split(",") if k.strip()
]
# TEMPORARY migration flag: tolerate pre-encryption plaintext in encrypted columns. Flip to
# False after rotate_encrypted_fields has run so invalid values fail visibly (2I).
ENCRYPTION_ALLOW_LEGACY_PLAINTEXT = env("ENCRYPTION_ALLOW_LEGACY_PLAINTEXT", default=True,
                                        cast=bool)

# Public URL of this backend (Retell calls our function/webhook endpoints here).
PUBLIC_BASE_URL = env("PUBLIC_BASE_URL", default="http://localhost:8000")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "corsheaders",
    "tenants",
    "crm",
    "api",
    # Phase 4 — evidence-backed lead memory + custom AI questions. Its own app so the
    # Phase 4/5/6 model growth stays out of crm's migration chain (which already has a
    # crm.0024 ↔ tenants.0013 interdependency).
    "intelligence",
]

MIDDLEWARE = [
    # First: stamp/ingest the correlation id so every later log line carries it (Phase 2, 2K).
    "utils.middleware.CorrelationIdMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Brackets each request to reset the tenant log-context so a worker thread never leaks the
    # previous request's tenant into SystemLog rows (require_tenant sets it per request in the view).
    "tenants.logctx.TenantLogContextMiddleware",
]

# Release identity (Phase 2, 2K/2M): stamped into images at build time, surfaced in logs,
# Sentry tags, and /api/meta.
RELEASE = env("GIT_SHA", default="")
SERVICE_NAME = env("SERVICE_NAME", default="django")
BUILD_TIME = env("BUILD_TIME", default="")

# P3-04 asks for build SHA, environment, DEPLOYMENT TIME and RELEASE VERSION as four
# distinct facts. Three were one fact wearing three hats (S11): `RELEASE` is the SHA, so
# "release version" and "build SHA" were the same string, and `BUILD_TIME` is when the image
# was built — which can be days before it reaches a host, and is exactly the wrong number to
# read during an incident when the question is "when did this change?".
#
# RELEASE_VERSION is the human tag (v1.4.2) when the release workflow supplies one; it falls
# back to the SHA so the field is never blank.
RELEASE_VERSION = env("RELEASE_VERSION", default="") or RELEASE
# Process start, captured at import. Not the deploy timestamp in the strictest sense — a
# restart resets it — but it answers the operational question honestly ("this process has
# been serving since X") rather than reporting a build time as if it were a deploy.
STARTED_AT = _dt.datetime.now(_dt.timezone.utc).isoformat()

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# Database: SQLite by default; DATABASE_URL (postgres) overrides for prod.
if env("DATABASE_URL", default=""):
    DATABASES = {"default": env.db("DATABASE_URL")}
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

# Production Postgres hardening (SSL, timeouts, persistent connections + health checks) —
# no-op in local dev / CI (DEBUG=True) and for SQLite. See config/db.py (Phase 2, 2B).
from config.db import apply_postgres_hardening  # noqa: E402

apply_postgres_hardening(DATABASES, env, DEBUG)

# Redis — shared voice-session store (Part P2) + Celery broker. Empty = in-memory dev fallback.
REDIS_URL = env("REDIS_URL", default="")

# Two cache aliases on purpose (Phase 3, P3-04). Django had NO CACHES block at all, so it
# silently used LocMemCache — which is PER PROCESS, making any cross-process signal (like a
# Celery Beat heartbeat the web process must read) structurally impossible.
#
# `default` deliberately STAYS LocMem: DRF throttling uses it, and swapping the throttle
# backend inside a health feature would be an unreviewable behaviour change. NOTE that this
# means throttle counters are per-gunicorn-worker, i.e. the effective `login` and
# `public_write` limits are N_workers × the configured value. That is a real pre-existing
# weakness and is tracked separately — do not "fix" it here by accident.
#
# `shared` is the cross-process channel: Redis when configured, LocMem otherwise (in which
# case the beat probe correctly reports `unknown` rather than a false negative).
CACHES = {
    "default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
    "shared": (
        {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
            "TIMEOUT": 300,
        }
        if REDIS_URL
        else {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "shared-fallback",
        }
    ),
}

# Live third-party probes (OpenAI /v1/models, carrier APIs) cost money and quota and can
# rate-limit. Off by default — the health overview reports config presence instead.
HEALTH_LIVE_PROBES = env("HEALTH_LIVE_PROBES", default=False, cast=bool)
HEALTH_CACHE_SECONDS = env("HEALTH_CACHE_SECONDS", default=15, cast=int)
VOICE_SESSION_TTL = env("VOICE_SESSION_TTL", default=3600, cast=int)
# Multi-brain (Phase 2 T2.4): if a call's brain errors mid-call, retry the other configured brain
# once so a provider outage doesn't drop the call. Opt-in — off by default (a Gemini-selected call
# silently completing on OpenAI could surprise; enable per deployment).
MIDCALL_BRAIN_FALLBACK = env("MIDCALL_BRAIN_FALLBACK", default=False, cast=bool)
# Stream the reply token-by-token (agent starts speaking at the first word). OFF by default: while a
# reply streams the relay is busy sending speech and registers a caller talking over it less cleanly,
# which hurt turn-taking on live calls. Whole-reply mode takes cleaner turns; replies are short so
# latency is fine. Re-enable + harden barge-in later.
VOICE_STREAMING = env("VOICE_STREAMING", default=False, cast=bool)

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "America/New_York"  # Jahid serves NY area (spec §1)
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "media/"
# Env-driven since Phase 3 (P3-08): the compose volume happens to mount at /app/media, which
# coincidentally equals BASE_DIR/"media" — but backup-restore drills, the media migration
# command and any non-compose host all need it addressable, and "which storage mode am I in"
# should be answerable from `env` alone.
MEDIA_ROOT = Path(env("MEDIA_ROOT", default=str(BASE_DIR / "media")))

# ─── Call recordings (Part P1.10) ───
RECORDING_MAX_MB = env("RECORDING_MAX_MB", default=100, cast=int)
RECORDING_RETENTION_DAYS = env("RECORDING_RETENTION_DAYS", default=90, cast=int)

# S3-compatible object storage for ALL media (recordings, KB uploads, voice samples).
# Local disk (MEDIA_ROOT) is the dev default; set RECORDINGS_S3_BUCKET to switch.
#
# Phase 3 (P3-08) made django-storages/boto3 a HARD dependency: validate_production_config
# refuses to boot staging/production on local media without an explicit ALLOW_LOCAL_MEDIA
# ack, which makes S3 the supported production path. A production path whose dependency is
# not installed is a production path that never runs in CI.
RECORDINGS_S3_BUCKET = env("RECORDINGS_S3_BUCKET", default="")
RECORDINGS_S3_SIGNED_URLS = env("RECORDINGS_S3_SIGNED_URLS", default=False, cast=bool)
RECORDINGS_S3_SIGNATURE_TTL = env("RECORDINGS_S3_SIGNATURE_TTL", default=300, cast=int)

if RECORDINGS_S3_BUCKET:
    _s3_options = {
        "bucket_name": RECORDINGS_S3_BUCKET,
        # Cloudflare R2 requires the literal "auto"; AWS wants a real region.
        "region_name": env("RECORDINGS_S3_REGION", default=""),
        "endpoint_url": env("RECORDINGS_S3_ENDPOINT", default=None),
        "file_overwrite": False,
        # SigV4 is required by R2 and is the correct default for AWS too.
        "signature_version": env("RECORDINGS_S3_SIGNATURE_VERSION", default="s3v4"),
        # MinIO needs "path"; AWS and R2 use virtual-hosted style.
        "addressing_style": env("RECORDINGS_S3_ADDRESSING_STYLE", default="virtual"),
        "querystring_expire": RECORDINGS_S3_SIGNATURE_TTL,
    }

    # `default_acl` is DELIBERATELY omitted unless explicitly asked for. Any bucket created
    # after April 2023 defaults to Object Ownership = "Bucket owner enforced" and REJECTS
    # ACL headers with AccessControlListNotSupported; R2 has no ACL concept at all. Privacy
    # comes from the bucket policy, not a per-object header — the previous hardcoded
    # `"default_acl": "private"` is why this path had never worked on a modern bucket.
    _acl = env("RECORDINGS_S3_DEFAULT_ACL", default="")
    if _acl:
        _s3_options["default_acl"] = _acl

    # There is no instance profile on a VPS, so credentials must be nameable. Falls through
    # to boto3's ambient chain (env/instance role) when these are blank.
    _key = env("RECORDINGS_S3_ACCESS_KEY_ID", default="")
    _secret = env("RECORDINGS_S3_SECRET_ACCESS_KEY", default="")
    if _key and _secret:
        _s3_options["access_key"] = _key
        _s3_options["secret_key"] = _secret

    STORAGES = {
        "default": {"BACKEND": "storages.backends.s3.S3Storage", "OPTIONS": _s3_options},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }

# Protected media (recordings, KB uploads) on local disk is safe ONLY when nginx serves
# `location /media/` as `internal;` (X-Accel-Redirect only) so it is never publicly
# downloadable — see nginx/nginx.conf. Set ALLOW_LOCAL_MEDIA=True to acknowledge that in a
# staging/production deploy that isn't using private object storage (RECORDINGS_S3_BUCKET).
# validate_production_config() refuses to boot without one of the two (Phase 2, 2A).
ALLOW_LOCAL_MEDIA = env("ALLOW_LOCAL_MEDIA", default=False, cast=bool)

# Accept Twilio webhooks with no/invalid signature (S0-4). Local development only — it opens
# messages_send, sms_status_webhook_twilio and recording_webhook_twilio to anyone who can reach
# the host. This replaces an implicit fail-open on DEBUG, which CI itself ran under (so no test
# ever exercised the real signature path). validate_production_config() refuses it outside local.
ALLOW_UNVERIFIED_TWILIO_WEBHOOKS = env("ALLOW_UNVERIFIED_TWILIO_WEBHOOKS", default=False, cast=bool)

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Frontend base URL (public SPA) — used to build reschedule/manage links in emails.
FRONTEND_BASE_URL = env("FRONTEND_BASE_URL", default="http://localhost:5173")
# Alias used by the team-invite flow (tenants/team_views.py). Same value as FRONTEND_BASE_URL
# unless overridden — the parked module referenced FRONTEND_URL, which didn't exist.
FRONTEND_URL = env("FRONTEND_URL", default=FRONTEND_BASE_URL)

# ─── Email (confirmations / reminders / reschedule links) ───
# Dev default = console backend (prints emails to the terminal, no creds needed).
EMAIL_BACKEND = env(
    "EMAIL_BACKEND", default="django.core.mail.backends.console.EmailBackend"
)
EMAIL_HOST = env("EMAIL_HOST", default="")
EMAIL_PORT = env("EMAIL_PORT", default=587, cast=int)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = env("EMAIL_USE_TLS", default=True, cast=bool)
# Django's SMTP backend blocks indefinitely without this — an unreachable mail server would
# otherwise pin a Celery worker (and, before S0-5, a request thread) until the OS gave up.
EMAIL_TIMEOUT = env("EMAIL_TIMEOUT", default=10, cast=int)
DEFAULT_FROM_EMAIL = env(
    "DEFAULT_FROM_EMAIL", default="Jahid Khan <no-reply@cbamhomes.com>"
)

# Post-call QA: fire a call.quality_alert below this LLM score (or on a hallucination flag).
QUALITY_ALERT_MIN_SCORE = env.int("QUALITY_ALERT_MIN_SCORE", default=60)

# Stripe billing (optional — endpoints refuse cleanly when the secret key is blank).
STRIPE_SECRET_KEY = env("STRIPE_SECRET_KEY", default="")
STRIPE_WEBHOOK_SECRET = env("STRIPE_WEBHOOK_SECRET", default="")
STRIPE_STARTER_PRICE_ID = env("STRIPE_STARTER_PRICE_ID", default="")
STRIPE_PRO_PRICE_ID = env("STRIPE_PRO_PRICE_ID", default="")

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
        "rest_framework.parsers.MultiPartParser",   # KB file uploads
        "rest_framework.parsers.FormParser",
    ],
    # JWT populates request.user when a token is present. Sensitive dashboard views
    # set permission_classes=[IsAuthenticated] explicitly and scope by tenant.
    # AllowAny governs PERMISSIONS ONLY — authentication still runs first, so a view
    # gated by its own bearer token (/api/functions/*) must ALSO set
    # authentication_classes=[] or JWTAuthentication claims the Bearer scheme and 401s
    # the non-JWT token before the view runs. Assuming AllowAny was enough is what let
    # every /api/functions/* call 401 unnoticed.
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ],
    # Default-CLOSED: a new endpoint is authenticated unless it opts out. Genuinely public routes
    # (health, leads_intake, carrier/Stripe webhooks, /api/functions/*, the token-authed manage_*
    # self-serve pages, google_callback, login/signup) set @permission_classes([AllowAny]) explicitly
    # (+ @authentication_classes([]) where a provider may send its own Authorization header).
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    # Structured failure taxonomy (Phase 2, 2F): adds {code, category, retryable,
    # safe_message, correlation_id} to every error response WITHOUT renaming the legacy
    # keys the frontend parses; unhandled exceptions become structured 500s, never raw
    # tracebacks. See api/errors.py.
    "EXCEPTION_HANDLER": "api.errors.drf_exception_handler",
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    # Per-surface rate policies (Phase 2, 2J) — attached via ScopedRateThrottle on the views.
    "DEFAULT_THROTTLE_RATES": {
        "anon": "60/min", "user": "600/min", "public_write": "20/min",
        "login": env("THROTTLE_LOGIN", default="10/min"),          # brute-force guard
        "signup": env("THROTTLE_SIGNUP", default="5/min"),
        "manage_public": env("THROTTLE_MANAGE", default="15/min"),  # last-4 identity checks
        "kb_upload": env("THROTTLE_KB_UPLOAD", default="30/hour"),
        "test_agent": env("THROTTLE_TEST_AGENT", default="60/hour"),
    },
    # Trusted-proxy depth for client-IP resolution: with nginx in front set NUM_PROXIES=1 so
    # throttle keys use the real client IP, not an attacker-rotated X-Forwarded-For.
    "NUM_PROXIES": env("DRF_NUM_PROXIES", default=None, cast=lambda v: int(v) if v else None),
}

# ─── Request/upload size limits (Phase 2, 2J) ───
DATA_UPLOAD_MAX_MEMORY_SIZE = env("DATA_UPLOAD_MAX_MEMORY_SIZE", default=5 * 1024 * 1024, cast=int)
DATA_UPLOAD_MAX_NUMBER_FIELDS = env("DATA_UPLOAD_MAX_NUMBER_FIELDS", default=500, cast=int)
FILE_UPLOAD_MAX_MEMORY_SIZE = env("FILE_UPLOAD_MAX_MEMORY_SIZE", default=5 * 1024 * 1024, cast=int)

# Cross-origin admin/session POSTs (Django 4+ requires the scheme-qualified origin).
CSRF_TRUSTED_ORIGINS = env("CSRF_TRUSTED_ORIGINS", default=[], cast=list)

# Trusted proxy hops for audit-log client IPs (tenants/audit.py). 0 = trust REMOTE_ADDR only.
TRUSTED_PROXY_COUNT = env("TRUSTED_PROXY_COUNT", default=0, cast=int)

from datetime import timedelta  # noqa: E402

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(hours=12),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=14),
}

# CORS — allow the Vite dev server (and any configured origins) to call the API.
CORS_ALLOWED_ORIGINS = env(
    "CORS_ALLOWED_ORIGINS",
    default=["http://localhost:5173", "http://127.0.0.1:5173"],
)

# ─── Production transport/security hardening (active only when DEBUG=False) ───
if not DEBUG:
    SECURE_SSL_REDIRECT = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# ─── Integration config (read by crm/services/*) ───
RETELL = {
    "API_KEY": env("RETELL_API_KEY", default=""),
    "AGENT_ID": env("RETELL_AGENT_ID", default=""),
    "FROM_NUMBER": env("RETELL_FROM_NUMBER", default=""),
    "WEBHOOK_SECRET": env("RETELL_WEBHOOK_SECRET", default=""),
    "FUNCTION_TOKEN": env("RETELL_FUNCTION_TOKEN", default=""),
}

TRANSFER_NUMBER_DEFAULT = env("TRANSFER_NUMBER_DEFAULT", default="+12672410849")
TRANSFER_NUMBER_FALLBACK = env("TRANSFER_NUMBER_FALLBACK", default="+17182061340")

# Native calendar (our own scheduling — no external provider). See crm/services/scheduling.py.
SCHEDULING = {
    "WORKDAYS": [0, 1, 2, 3, 4],        # Mon–Fri (Mon=0 … Sun=6)
    "OPEN_HOUR": env("SCHED_OPEN_HOUR", default=9, cast=int),
    "CLOSE_HOUR": env("SCHED_CLOSE_HOUR", default=18, cast=int),
    "DEFAULT_SLOT_MINUTES": env("SCHED_SLOT_MINUTES", default=30, cast=int),
    "SLOT_STEP_MINUTES": env("SCHED_SLOT_STEP_MINUTES", default=30, cast=int),
    "LEAD_TIME_BUFFER_MINUTES": env("SCHED_BUFFER_MINUTES", default=120, cast=int),
    # Spec: appointments start no earlier than the day after tomorrow (business tz).
    "MIN_LEAD_DAYS": env("SCHED_MIN_LEAD_DAYS", default=2, cast=int),
}

# Pluggable web-search backend (Part P2.1) — see crm/services/web_search.py. No provider
# is wired up yet; setting this alone does not enable live search, it only satisfies
# is_configured() so a future provider integration isn't silently skipped.
WEB_SEARCH_API_KEY = env("WEB_SEARCH_API_KEY", default="")

TWILIO = {
    "ACCOUNT_SID": env("TWILIO_ACCOUNT_SID", default=""),
    "AUTH_TOKEN": env("TWILIO_AUTH_TOKEN", default=""),
    "FROM_NUMBER": env("TWILIO_FROM_NUMBER", default=""),
}

# ─── Telnyx (alternative voice provider — Conversation Relay, same text protocol) ───
# A drop-in second VOICE_PROVIDER: Telnyx dials + does STT/TTS and talks to the SAME
# relay WebSocket as Twilio; our OpenAI brain is unchanged. ~50% cheaper than Twilio.
TELNYX = {
    "API_KEY": env("TELNYX_API_KEY", default=""),
    "FROM_NUMBER": env("TELNYX_FROM_NUMBER", default=""),
    # TeXML Application ID — the {connection_id} path param in POST /v2/texml/calls/{id}.
    "TEXML_APP_ID": env("TELNYX_TEXML_APP_ID", default=""),
    # Telnyx ACCOUNT sid (distinct from TEXML_APP_ID/connection id!) — the {account_sid} path
    # param the Recordings sub-resource needs (POST/GET /v2/texml/Accounts/{account_sid}/
    # Calls/{CallSid}/Recordings.json). Not documented clearly anywhere; the reliable way to
    # get it is the `AccountSid` form field Telnyx sends when it POSTs to fetch your TeXML.
    "ACCOUNT_SID": env("TELNYX_ACCOUNT_SID", default=""),
    # ConversationRelay TTS voice + STT engine (Telnyx-flavored; NOT Twilio voice ids).
    # NaturalHD is Telnyx's premium tier — clearer diction + more natural pacing than Natural.
    # NOTE: Telnyx CR has no speech-rate control — its TTS reads SSML (<prosody>/<break>) aloud
    # (verified live), so pace is governed by the voice choice, not a rate knob.
    "TTS_VOICE": env("TELNYX_TTS_VOICE", default="Telnyx.NaturalHD.astra"),
    "TRANSCRIPTION_PROVIDER": env("TELNYX_TRANSCRIPTION_PROVIDER", default="deepgram"),
    # Deepgram model for ConversationRelay STT — nova-3 is Telnyx's recommended
    # highest-accuracy English model (default without this is a legacy model).
    "SPEECH_MODEL": env("TELNYX_SPEECH_MODEL", default="nova-3"),
    "LANGUAGE": env("TELNYX_LANGUAGE", default="en"),
    # Ed25519 public key (base64) from the Telnyx portal — verifies webhook signatures.
    "PUBLIC_KEY": env("TELNYX_PUBLIC_KEY", default=""),
}

# ─── Test-run carrier lockout (safety) ───
# `settings.py` reads backend/.env unconditionally, including under `manage.py test`. On a
# developer machine that .env holds REAL carrier credentials, so the suite was reaching live
# providers: `crm.services.twilio_sms.send_sms` found Telnyx configured, POSTed to
# api.telnyx.com, and recorded the Message as "sent" — a real, billable send to whatever
# number the fixture used, on every local run.
#
# CI never saw it (no .env there), which is exactly why it survived: the only visible symptom
# was `test_fn_hardening.test_retry_after_failed_send_still_goes_through` failing locally,
# because that test asserts the send FAILS when no provider is configured.
#
# Blank the two credentials that AUTHORISE sending, and nothing else. The numbers and ids
# stay, so configuration-shape assertions (telephony status, go-live checks, TeXML contract)
# are unaffected — but `_twilio_configured()` / `_telnyx_configured()` both return False, so
# send_sms takes its no-provider branch and records "failed" without touching the network.
TESTING = "test" in sys.argv
if TESTING:
    TWILIO = {**TWILIO, "ACCOUNT_SID": "", "AUTH_TOKEN": ""}
    TELNYX = {**TELNYX, "API_KEY": ""}

# ─── Google Calendar (read-only import) — calendar §9 ───
# Empty until you create an OAuth 2.0 "Web application" client in Google Cloud Console,
# enable the Google Calendar API, and add the REDIRECT_URI as an authorized redirect.
# The "Connect Google" button stays inactive until CLIENT_ID/SECRET are set.
GOOGLE_OAUTH = {
    "CLIENT_ID": env("GOOGLE_OAUTH_CLIENT_ID", default=""),
    "CLIENT_SECRET": env("GOOGLE_OAUTH_CLIENT_SECRET", default=""),
    "REDIRECT_URI": env(
        "GOOGLE_OAUTH_REDIRECT_URI",
        default="http://localhost:8000/api/integrations/google/callback",
    ),
}

# ─── Self-hosted AI voice (Twilio ConversationRelay + OpenAI) — Part M ───
VOICE = {
    "PROVIDER": env("VOICE_PROVIDER", default="twilio"),       # twilio | telnyx | retell
    "OPENAI_API_KEY": env("OPENAI_API_KEY", default=""),
    "OPENAI_MODEL": env("OPENAI_MODEL", default="gpt-4o-mini"),
    # Dependency timeout/retry strategy (Phase 2, 2K): every external dependency needs an
    # explicit timeout. Live-call turns can't afford long hangs — fail fast and let the
    # agent recover conversationally.
    "OPENAI_TIMEOUT": env("OPENAI_TIMEOUT", default=30, cast=int),
    "OPENAI_MAX_RETRIES": env("OPENAI_MAX_RETRIES", default=1, cast=int),
    # Public base of the FastAPI relay server (ngrok). https:// for TwiML, wss:// derived.
    "PUBLIC_BASE": env("VOICE_PUBLIC_BASE", default=""),       # e.g. https://abc.ngrok-free.dev
    "TTS_VOICE": env("VOICE_TTS_VOICE", default="en-US-Journey-O"),  # ConversationRelay voice
    "WELCOME": env("VOICE_WELCOME", default="Hi, this is Hailey calling on behalf of Jahid Khan."),
    # ── Barge-in / interruption: caller can talk over the agent; Twilio stops TTS and
    #    we trim the spoken-so-far text back into history. (none|dtmf|speech|any).
    "INTERRUPTIBLE": env("VOICE_INTERRUPTIBLE", default="any"),
    "WELCOME_INTERRUPTIBLE": env("VOICE_WELCOME_INTERRUPTIBLE", default="any"),
    "INTERRUPT_SENSITIVITY": env("VOICE_INTERRUPT_SENSITIVITY", default="high"),  # high|medium|low
}

# Model used for pre-call AI Q&A script generation (voice/script.py). Falls back to OPENAI_MODEL.
SCRIPT_MODEL = env("SCRIPT_MODEL", default="")

# ─── Knowledge base RAG (Part N) ───
KB = {
    "EMBED_MODEL": env("KB_EMBED_MODEL", default="text-embedding-3-small"),
    # Markdown files under knowledge/ ingested by default.
    "FILES": ["faq.md", "compliance.md"],
    # Website pages crawled with `ingest_knowledge --website` (spec §21).
    "WEBSITE_URLS": env("KB_WEBSITE_URLS", default=[
        "https://jahidkhan.cbamhomes.com/",
        "https://jahidkhan.cbamhomes.com/contact/",
        "https://jahidkhan.cbamhomes.com/results/",
    ]),
    "TOP_K": env("KB_TOP_K", default=4, cast=int),
    "MIN_SCORE": env("KB_MIN_SCORE", default=0.25, cast=float),
    # Max same-domain pages to crawl per website source (Part P3).
    "MAX_CRAWL_PAGES": env("KB_MAX_CRAWL_PAGES", default=25, cast=int),
}

CALL_WINDOW_START_HOUR = env("CALL_WINDOW_START_HOUR")
CALL_WINDOW_END_HOUR = env("CALL_WINDOW_END_HOUR")

# ─── Celery (optional in MVP; REQUIRED once DEBUG=False) ───
CELERY_ENABLED = env("CELERY_ENABLED")
CELERY_BROKER_URL = env("CELERY_BROKER_URL", default="redis://localhost:6379/0")
CELERY_RESULT_BACKEND = env("CELERY_RESULT_BACKEND", default="redis://localhost:6379/1")
# When Celery is disabled, tasks execute eagerly (synchronously) — no worker needed. That's
# fine for local dev, but in production it means SMS/email/Google Calendar/recording network
# calls block whatever thread triggered them (the live-call websocket, an HTTP request) —
# refuse to boot rather than silently degrade to that. Broker/worker *reachability* (as
# opposed to this static flag) is a runtime concern, checked continuously by
# /api/health/workers, not a one-time boot check.
if not DEBUG and not CELERY_ENABLED:
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured(
        "CELERY_ENABLED must be true in production (DJANGO_DEBUG=False) — background work "
        "(SMS, email, Google Calendar, call recording) must run on a durable worker queue, "
        "not synchronously on the request/call thread."
    )
CELERY_TASK_ALWAYS_EAGER = not CELERY_ENABLED

# ─── Celery execution safety (Phase 2, 2C) ───
# At-least-once delivery: a worker SIGKILL mid-task requeues the task instead of losing it.
# Every task this enables redelivery for carries its own idempotency guard (SMS/email window
# dedup, usage external_ref, recording_file guard, next_retry_at claim) — guards FIRST, then
# acks_late, or redelivery would duplicate side effects.
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1          # no hoarding: a busy worker doesn't starve others
CELERY_TASK_SOFT_TIME_LIMIT = env("CELERY_TASK_SOFT_TIME_LIMIT", default=300, cast=int)
CELERY_TASK_TIME_LIMIT = env("CELERY_TASK_TIME_LIMIT", default=360, cast=int)
CELERY_RESULT_EXPIRES = env("CELERY_RESULT_EXPIRES", default=24 * 3600, cast=int)
# visibility_timeout MUST exceed the longest countdown/ETA ever scheduled (historically 24h
# no-answer retries) — below it, Redis redelivers the still-waiting task to another worker and
# the retry dials twice (finding #3). Retries now flow through the durable next_retry_at sweep
# (crm/tasks.schedule_retry), so this is defense-in-depth, not the primary guard.
CELERY_BROKER_TRANSPORT_OPTIONS = {
    "visibility_timeout": env("CELERY_VISIBILITY_TIMEOUT", default=90000, cast=int),  # 25h
}

# Logical queues (Phase 2, 2C): route by workload so a slow recording download can't starve
# messaging. One worker consumes them all today (see docker-compose celery_worker -Q) — split
# into per-queue workers only when volume justifies it.
CELERY_TASK_DEFAULT_QUEUE = "default"
CELERY_TASK_ROUTES = {
    "crm.tasks.send_sms_task": {"queue": "messaging"},
    "crm.tasks.send_email_task": {"queue": "messaging"},
    "crm.tasks.notify_booking_task": {"queue": "calendar"},
    "crm.tasks.retry_call_task": {"queue": "calls"},
    "crm.tasks.analyze_call_task": {"queue": "analytics"},
    "crm.tasks.sync_sheets_task": {"queue": "maintenance"},
    "crm.tasks.run_scheduler_tick_task": {"queue": "maintenance"},
    "voice.recording.*": {"queue": "recordings"},
}

# LOG_FORMAT=json switches the console handler to structured JSON (Phase 2, 2K) with the
# full operational field set (environment/service/release/correlation_id/tenant_id/...).
# Plain text stays the default so dev terminals and existing log consumers are unchanged.
_LOG_FORMAT = env("LOG_FORMAT", default="plain")
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        # PII redaction (Part P2.8 + Phase 2 2K): masks phones, emails, bearer tokens, and
        # secret-looking key=value pairs before any log line is emitted.
        "redact_phones": {"()": "crm.utils.log_redaction.PhoneRedactionFilter"},
    },
    "formatters": {
        "json": {"()": "utils.logging.JSONFormatter"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "filters": ["redact_phones"],
            **({"formatter": "json"} if _LOG_FORMAT == "json" else {}),
        },
        # Persist WARNING+ (configurable via SYSTEM_LOG_LEVEL) to the SystemLog table for the in-app
        # Logs viewer (api/log_views.py). Self-guarding + fail-silent (tenants.log_handler); swallows
        # all failures (incl. pre-migrate) so it can never break a request.
        "db": {
            "class": "tenants.log_handler.DBLogHandler",
            "level": env("SYSTEM_LOG_LEVEL", default="WARNING"),
            "filters": ["redact_phones"],
        },
    },
    "root": {"handlers": ["console", "db"], "level": "INFO"},
}

# ─── Sentry (optional, enabled when SENTRY_DSN is set) ───
_SENTRY_DSN = env("SENTRY_DSN", default="")
if _SENTRY_DSN:
    try:
        import sentry_sdk
        from sentry_sdk.integrations.django import DjangoIntegration
        from sentry_sdk.integrations.logging import LoggingIntegration
        import logging as _logging
    except ImportError as exc:
        # sentry-sdk is an optional dependency. Setting SENTRY_DSN without it installed must fail
        # with a clear, actionable message rather than a raw ImportError deep in settings import.
        from django.core.exceptions import ImproperlyConfigured
        raise ImproperlyConfigured(
            "SENTRY_DSN is set but sentry-sdk is not installed — run `pip install sentry-sdk` "
            "(or uncomment the pin in requirements.txt), or unset SENTRY_DSN."
        ) from exc

    try:
        from sentry_sdk.integrations.celery import CeleryIntegration

        _celery_integrations = [CeleryIntegration()]
    except Exception:
        _celery_integrations = []

    sentry_sdk.init(
        dsn=_SENTRY_DSN,
        # environment/release tags so events are filterable by deploy (Phase 2, 2K).
        environment=ENVIRONMENT,
        release=env("SENTRY_RELEASE", default="") or RELEASE or None,
        integrations=[
            DjangoIntegration(transaction_style="url"),
            LoggingIntegration(level=_logging.INFO, event_level=_logging.ERROR),
            *_celery_integrations,
        ],
        traces_sample_rate=env("SENTRY_TRACES_SAMPLE_RATE", default=0.05, cast=float),
        send_default_pii=False,
    )


# ─── Production configuration validation (Phase 2, 2A) ───
# Runs for staging/production (or any DEBUG=False boot); skipped for local dev and the offline
# CI suite (DJANGO_DEBUG=True, DJANGO_ENV unset). Fails fast on unsafe config so a
# misconfigured deploy never silently starts. See config/validation.py.
if ENVIRONMENT in ("staging", "production") or not DEBUG:
    import warnings as _warnings

    from django.core.exceptions import ImproperlyConfigured

    from config.validation import validate_production_config

    _config_problems, _config_warnings = validate_production_config(sys.modules[__name__])
    for _w in _config_warnings:
        _warnings.warn(f"[production-config] {_w}")
    if _config_problems:
        raise ImproperlyConfigured(
            "Unsafe production configuration — fix these before booting:\n  - "
            + "\n  - ".join(_config_problems)
        )
