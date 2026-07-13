"""
Django settings for the Jahid Khan AI Calling System backend.

Env-driven via django-environ. See `.env.example`.
"""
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
CALL_WINDOW_START_HOUR = env("CALL_WINDOW_START_HOUR")
CALL_WINDOW_END_HOUR = env("CALL_WINDOW_END_HOUR")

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
    "django_celery_results",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Clears the per-request tenant log-context so SystemLog attribution never leaks
    # between requests on the same worker thread.
    "tenants.logctx.TenantLogContextMiddleware",
]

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

# Redis — shared voice-session store (Part P2) + Celery broker. Empty = in-memory dev fallback.
REDIS_URL = env("REDIS_URL", default="")
VOICE_SESSION_TTL = env("VOICE_SESSION_TTL", default=3600, cast=int)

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
MEDIA_ROOT = BASE_DIR / "media"          # KB file uploads (PDF/DOCX) — Part P3
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Frontend base URL (public SPA) — used to build reschedule/manage links in emails.
FRONTEND_BASE_URL = env("FRONTEND_BASE_URL", default="http://localhost:5173")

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
DEFAULT_FROM_EMAIL = env(
    "DEFAULT_FROM_EMAIL", default="Jahid Khan <no-reply@cbamhomes.com>"
)

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
        "rest_framework.parsers.MultiPartParser",   # KB file uploads
        "rest_framework.parsers.FormParser",
    ],
    # JWT populates request.user when a token is present. Sensitive dashboard views
    # set permission_classes=[IsAuthenticated] explicitly and scope by tenant; public/
    # token-gated views (webhook, functions, intake, manage) stay AllowAny.
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {"anon": "60/min", "user": "600/min", "public_write": "20/min"},
}

from datetime import timedelta  # noqa: E402

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(hours=12),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=14),
}

# CORS — allow the Vite dev server (and any configured origins) to call the API.
CORS_ALLOWED_ORIGINS = env.list(
    "CORS_ALLOWED_ORIGINS",
    default=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:5123", "http://127.0.0.1:5123"],
)
CORS_ALLOW_ALL_ORIGINS = DEBUG  # Allow all origins in dev mode
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_HEADERS = [
    "accept",
    "authorization",
    "content-type",
    "origin",
    "x-csrftoken",
    "x-requested-with",
]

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

# Webhook signatures (fail closed in prod if missing)

# Stripe Billing
STRIPE_SECRET_KEY = env.str("STRIPE_SECRET_KEY", default="")
STRIPE_WEBHOOK_SECRET = env.str("STRIPE_WEBHOOK_SECRET", default="")
STRIPE_STARTER_PRICE_ID = env.str("STRIPE_STARTER_PRICE_ID", default="")
STRIPE_PRO_PRICE_ID = env.str("STRIPE_PRO_PRICE_ID", default="")

# URL configs
FRONTEND_URL = env.str("FRONTEND_URL", default="http://localhost:3000")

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
}

TWILIO = {
    "ACCOUNT_SID": env("TWILIO_ACCOUNT_SID", default=""),
    "AUTH_TOKEN": env("TWILIO_AUTH_TOKEN", default=""),
    "FROM_NUMBER": env("TWILIO_FROM_NUMBER", default=""),
    "WEBHOOK_SECRET": env("TWILIO_WEBHOOK_SECRET", default=""),
}

# ─── Telnyx (alternative voice provider — Conversation Relay, same text protocol) ───
# A drop-in second VOICE_PROVIDER: Telnyx dials + does STT/TTS and talks to the SAME
# relay WebSocket as Twilio; our OpenAI brain is unchanged. ~50% cheaper than Twilio.
TELNYX = {
    "API_KEY": env("TELNYX_API_KEY", default=""),
    "FROM_NUMBER": env("TELNYX_FROM_NUMBER", default=""),
    # TeXML Application ID — the {connection_id} path param in POST /v2/texml/calls/{id}.
    "TEXML_APP_ID": env("TELNYX_TEXML_APP_ID", default=""),
    # TeXML Account SID (stable per-account UUID) — required in the Twilio-compatible
    # update-call endpoint POST /v2/texml/Accounts/{account_sid}/Calls/{call_sid} used for
    # in-flight transfers. Find it in the Telnyx portal (Voice → TeXML) or a create-call response.
    "ACCOUNT_SID": env("TELNYX_ACCOUNT_SID", default=""),
    # ConversationRelay TTS voice + STT engine (Telnyx-flavored; NOT Twilio voice ids).
    "TTS_VOICE": env("TELNYX_TTS_VOICE", default="Telnyx.Natural.abbie"),
    "TRANSCRIPTION_PROVIDER": env("TELNYX_TRANSCRIPTION_PROVIDER", default="deepgram"),
    "LANGUAGE": env("TELNYX_LANGUAGE", default="en"),
    # Ed25519 public key (base64) from the Telnyx portal — verifies webhook signatures.
    "PUBLIC_KEY": env("TELNYX_PUBLIC_KEY", default=""),
}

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
    "MODE": env("VOICE_MODE", default="text"),                 # text | realtime
    # Master switch for the raw-audio Realtime (speech-to-speech) path. OFF by default: this
    # product uses only Telnyx ConversationRelay (text). Realtime depends on codec negotiation we
    # don't control and produced noisy/dead-air calls. Set VOICE_ALLOW_REALTIME=true to re-enable.
    "ALLOW_REALTIME": env("VOICE_ALLOW_REALTIME", default="false").lower() in ("1", "true", "yes"),
    "OPENAI_API_KEY": env("OPENAI_API_KEY", default=""),
    "OPENAI_MODEL": env("OPENAI_MODEL", default="gpt-4o-mini"),
    "OPENAI_REALTIME_MODEL": env("OPENAI_REALTIME_MODEL", default="gpt-realtime-2.1"),
    "REALTIME_VOICE": env("OPENAI_REALTIME_VOICE", default="marin"),  # GA voices: marin, cedar, alloy, ash, ballad, coral, echo, sage, shimmer, verse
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
    # Vision model for reading uploaded website screenshots into business facts. Must be a
    # vision-capable, non-reasoning model (takes an image_url part + temperature): gpt-4.1 fits.
    "VISION_MODEL": env("KB_VISION_MODEL", default="gpt-4.1"),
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

# Post-call QA: fire a `call.quality_alert` (webhook + Logs warning) when a call scores below this.
QUALITY_ALERT_MIN_SCORE = env.int("QUALITY_ALERT_MIN_SCORE", default=50)

# ─── Celery (optional in MVP) ───
CELERY_ENABLED = env("CELERY_ENABLED")
CELERY_BROKER_URL = env("CELERY_BROKER_URL", default="redis://localhost:6379/0")
CELERY_RESULT_BACKEND = "django-db"
# When Celery is disabled, tasks execute eagerly (synchronously) — no worker needed.
CELERY_TASK_ALWAYS_EAGER = not CELERY_ENABLED

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "json": {
            "()": "utils.logging.JSONFormatter",
        },
        "simple": {
            "format": "%(levelname)s %(message)s"
        }
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "json" if not DEBUG else "simple",
        },
        # Persist WARNING+ (configurable) to the SystemLog table for the in-app Logs viewer.
        "db": {
            "class": "tenants.log_handler.DBLogHandler",
            "level": env("SYSTEM_LOG_LEVEL", default="WARNING"),
        },
    },
    "root": {"handlers": ["console", "db"], "level": "INFO"},
}

# ─── Sentry (optional, enabled when SENTRY_DSN is set) ───
_SENTRY_DSN = env("SENTRY_DSN", default="")
if _SENTRY_DSN:
    import sentry_sdk
    from sentry_sdk.integrations.django import DjangoIntegration
    from sentry_sdk.integrations.logging import LoggingIntegration
    import logging as _logging

    sentry_sdk.init(
        dsn=_SENTRY_DSN,
        integrations=[
            DjangoIntegration(transaction_style="url"),
            LoggingIntegration(level=_logging.INFO, event_level=_logging.ERROR),
        ],
        traces_sample_rate=0.05,
        send_default_pii=False,
    )
