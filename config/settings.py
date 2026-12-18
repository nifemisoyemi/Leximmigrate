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
    "config.security.SecurityHeadersMiddleware",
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
                "portal.context_processors.back_link",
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

# --- Security --------------------------------------------------------------
# The staff admin lives at an address that isn't guessable. Set ADMIN_URL in
# .env on each server, e.g. ADMIN_URL=office-7f3k2/ (must end with "/").
ADMIN_URL = env("ADMIN_URL", default="admin/")

# Shared counters for rate limits (see config/security.py). Needs a one-time
# `python manage.py createcachetable` on each server.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "lex_cache",
    }
}

# Sessions: you're signed out after 4 hours without activity, and the cookie
# can't be read by scripts or sent from other sites.
SESSION_COOKIE_AGE = 60 * 60 * 4
SESSION_SAVE_EVERY_REQUEST = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"

# Upload and form size limits (documents are capped at 15 MB in the portal).
DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FIELDS = 2000

# Set CSP_REPORT_ONLY=True only to debug a blocked resource; the browser then
# reports problems instead of blocking.
CSP_REPORT_ONLY = env.bool("CSP_REPORT_ONLY", default=False)
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"

# Errors on the server are logged (journalctl -u leximmigrate) and emailed
# to ADMINS. Set ERROR_EMAIL in .env to the developer's address.
ADMINS = [("LexImmigrate", e) for e in env.list("ERROR_EMAIL", default=[])]
SERVER_EMAIL = "LexImmigrate errors <info@leximmigrate.com>"
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {"class": "logging.StreamHandler"},
        "mail_admins": {"class": "django.utils.log.AdminEmailHandler", "level": "ERROR",
                        "include_html": False},
    },
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        "django.request": {"handlers": ["console", "mail_admins"], "level": "ERROR", "propagate": False},
        "django.security": {"handlers": ["console", "mail_admins"], "level": "WARNING", "propagate": False},
    },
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
MEDIA_ROOT = BASE_DIR / "media"      # private: never served directly (see cases/files.py)
# In production nginx sends documents after Django has checked permission:
# Django replies with X-Accel-Redirect pointing into this internal location.
PROTECTED_MEDIA_X_ACCEL = env.bool("PROTECTED_MEDIA_X_ACCEL", default=False)
PROTECTED_MEDIA_INTERNAL_URL = "/protected-media/"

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
    SECURE_HSTS_SECONDS = env.int("HSTS_SECONDS", default=60 * 60 * 24 * 30)  # raise to 31536000 after launch
    SECURE_HSTS_INCLUDE_SUBDOMAINS = False
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"
    # Refuse to start with a weak or missing secret key in production.
    if (len(SECRET_KEY) < 40 or SECRET_KEY.startswith("django-insecure")) and not (len(sys.argv) > 1 and sys.argv[1] == "test"):
        raise RuntimeError("SECRET_KEY is too weak for a server. Generate a new one (see DEPLOY_STAGING.md).")
    # Documents are handed to nginx after the permission check (cases/files.py).
    if not (len(sys.argv) > 1 and sys.argv[1] == "test"):
        PROTECTED_MEDIA_X_ACCEL = env.bool("PROTECTED_MEDIA_X_ACCEL", default=True)