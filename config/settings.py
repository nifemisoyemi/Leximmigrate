"""
Django settings for LexImmigrate (config project).

Env-driven: secrets and per-environment values are read from environment
variables (loaded from .env locally via django-environ). No secrets in code.

Later we'll split this into settings/dev.py, settings/staging.py, settings/prod.py.
One env-driven file is enough while we scaffold.
"""

from pathlib import Path
import environ

# BASE_DIR is the repo root (folder containing manage.py).
BASE_DIR = Path(__file__).resolve().parent.parent

# --- Environment ---------------------------------------------------------
env = environ.Env(
    DEBUG=(bool, False),
)
environ.Env.read_env(BASE_DIR / ".env")

SECRET_KEY = env("SECRET_KEY")
DEBUG = env("DEBUG")
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["127.0.0.1", "localhost"])
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])
MONDAY_API_TOKEN = env("MONDAY_API_TOKEN", default="")
MONDAY_BOARD_ID = env("MONDAY_BOARD_ID", default="")
STRIPE_PUBLISHABLE_KEY = env("STRIPE_PUBLISHABLE_KEY", default="")
STRIPE_SECRET_KEY = env("STRIPE_SECRET_KEY", default="")
STRIPE_WEBHOOK_SECRET = env("STRIPE_WEBHOOK_SECRET", default="")
ACUITY_OWNER_ID = env("ACUITY_OWNER_ID", default="40327942")
# Optional: lets the portal show a client's upcoming appointments.
# Acuity -> Integrations -> API shows both values. Keep them in .env only.
ACUITY_USER_ID = env("ACUITY_USER_ID", default="").strip()   # .strip(): a space after "=" in .env breaks the login
ACUITY_API_KEY = env("ACUITY_API_KEY", default="").strip()
# Optional: only these Acuity appointment type IDs count as attorney meetings
# (comma-separated). Empty = every appointment the client books counts.
ACUITY_MEETING_TYPE_IDS = env("ACUITY_MEETING_TYPE_IDS", default="")

# AI assistant (see assistant/brain.py).
#   off     = hidden from everyone
#   staff   = only staff can try it, from the staff screen (the default)
#   clients = clients see "Ask a question" in their portal
# Only on the staging server: allows "python manage.py clear_test_data".
ALLOW_TEST_DATA_RESET = env.bool("ALLOW_TEST_DATA_RESET", default=False)

ASSISTANT_MODE = env("ASSISTANT_MODE", default="staff")
ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY", default="")
ASSISTANT_MODEL = env("ASSISTANT_MODEL", default="claude-haiku-5-5")
# --- Email (Resend via django-anymail) --------------------------------------
# All outbound email (receipts, review updates, password resets) goes through
# Resend. The API key lives in .env as RESEND_API_KEY.
RESEND_API_KEY = env("RESEND_API_KEY", default="")

if RESEND_API_KEY:
    EMAIL_BACKEND = "anymail.backends.resend.EmailBackend"
    ANYMAIL = {"RESEND_API_KEY": RESEND_API_KEY}
else:
    # No key configured (e.g. a fresh clone) — fall back to the console
    # backend so the app still runs; emails print to the terminal instead
    # of sending.
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

# Sent "from" the real info@ mailbox, so a client who replies reaches a person.
DEFAULT_FROM_EMAIL = "LexImmigrate <info@leximmigrate.com>"

# The address of this site, used for the buttons and logo in emails.
# Set SITE_URL in .env on each server, for example https://staging.leximmigrate.com
SITE_URL = env("SITE_URL", default="http://localhost:8000").rstrip("/")

# --- Applications --------------------------------------------------------
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Local apps
    "accounts",
    "catalog",
    "cases",
    "quiz",
    "checkout",
    "portal",
    "study",
    "staff",
    "assistant",
    "anymail",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "portal.context_processors.packet_status",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# --- Database ------------------------------------------------------------
# Parses DATABASE_URL from the environment (e.g. postgres://user:pass@host:port/db).
DATABASES = {
    "default": env.db("DATABASE_URL"),
}

# --- Custom user model ---------------------------------------------------
# MUST be set before the first migration. Do not change after migrating.
AUTH_USER_MODEL = "accounts.User"

# --- Password validation -------------------------------------------------
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
     "OPTIONS": {"min_length": 8}},
    {"NAME": "accounts.validators.ComplexityValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# --- Internationalization ------------------------------------------------
LANGUAGE_CODE = "en-us"
TIME_ZONE = "America/Chicago"   # firm is based in Texas
USE_I18N = True
USE_TZ = True

# --- Static & media ------------------------------------------------------
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
STATICFILES_DIRS = [BASE_DIR / "static"]

# When running "python manage.py test", serve static files by their plain names,
# so tests never depend on a "collectstatic" run. Real servers are unaffected.
import sys
if len(sys.argv) > 1 and sys.argv[1] == "test":
    STORAGES["staticfiles"] = {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    }
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"      # local only; DO Spaces takes over in Milestone 2

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Login redirects -----------------------------------------------------
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "accounts:home"
LOGOUT_REDIRECT_URL = "/"

# --- Email config --------------------------------------------------------
# (DEFAULT_FROM_EMAIL is set once, in the Email block near the top.)
# Where "New lead" notices go. Set FIRM_NOTIFICATION_EMAIL in .env to a real
# inbox the firm reads. Left empty, no lead notice is sent (nothing is ever
# sent to a made-up address, because bounces hurt the sending reputation).
FIRM_NOTIFICATION_EMAIL = env("FIRM_NOTIFICATION_EMAIL", default="")
# Tests never use the real inbox or AI key from .env; tests that need them
# turn them on with override_settings.
if len(sys.argv) > 1 and sys.argv[1] == "test":
    FIRM_NOTIFICATION_EMAIL = ""
    ACUITY_USER_ID = ""
    ACUITY_API_KEY = ""

# --- Production hardening (active only when DEBUG=False) -------------------
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = True
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30
    SECURE_HSTS_INCLUDE_SUBDOMAINS = False
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"