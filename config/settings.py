"""Django settings for the O3 Limited Property Management System."""

import os
from pathlib import Path

import dj_database_url
from celery.schedules import crontab
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


DEBUG = env_bool("DEBUG", False)

SECRET_KEY = os.environ.get("SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("SECRET_KEY must be set when DEBUG is off.")
    SECRET_KEY = "insecure-dev-key-do-not-use-in-production"

ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1" if DEBUG else "")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")
# Used to build the links in portal invitation emails. Set it to the real address in production.
SITE_URL = os.environ.get("SITE_URL", "http://localhost:8000").rstrip("/")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "apps.common",
    "apps.accounts",
    "apps.company",
    "apps.properties",
    "apps.tenants",
    "apps.billing",
    "apps.notifications",
    "apps.letters",
    "apps.expenses",
    "apps.documents",
    "apps.maintenance",
    "apps.reports",
    "apps.portal",
    "apps.audit",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.accounts.middleware.TwoFactorMiddleware",
    "apps.audit.middleware.AuditUserMiddleware",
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
                "apps.billing.context_processors.rent_dashboard_link",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# --- Database: PostgreSQL via DATABASE_URL --------------------------------------------------
if not os.environ.get("DATABASE_URL"):
    raise ImproperlyConfigured(
        "DATABASE_URL is not set. Example: postgres://user:password@db:5432/o3_pms"
    )
DATABASES = {"default": dj_database_url.config(env="DATABASE_URL", conn_max_age=60)}
DATABASES["default"]["ATOMIC_REQUESTS"] = True

# --- Auth -----------------------------------------------------------------------------------
AUTH_USER_MODEL = "accounts.User"
LOGIN_URL = "/admin/login/"
LOGIN_REDIRECT_URL = "/admin/"

AUTHENTICATION_BACKENDS = ["apps.accounts.backends.ThrottledModelBackend"]
# Too many wrong passwords for one username locks sign-in for that name for a while.
LOGIN_MAX_FAILURES = int(os.environ.get("LOGIN_MAX_FAILURES", "10"))
LOGIN_LOCK_MINUTES = int(os.environ.get("LOGIN_LOCK_MINUTES", "15"))

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Two-factor sign-in (authenticator app) is required for the Admin and Accountant roles.
TWO_FACTOR_ENABLED = env_bool("TWO_FACTOR_ENABLED", True)
TWO_FACTOR_ISSUER = "O3 Limited"

# --- Localisation: Lagos, Nigeria, Naira ---------------------------------------------------
LANGUAGE_CODE = "en-gb"
TIME_ZONE = "Africa/Lagos"
USE_I18N = True
USE_TZ = True
CURRENCY_CODE = "NGN"
CURRENCY_SYMBOL = "₦"

# --- Rent rules -------------------------------------------------------------------------------
# Days after the start of a rent period that rent falls due. 0 = rent is due on the first day of
# each period (rent is normally paid in advance in Lagos). Change here if O3 prefers otherwise.
RENT_DUE_OFFSET_DAYS = int(os.environ.get("RENT_DUE_OFFSET_DAYS", "0"))

# --- Email (invoices and reminders) -----------------------------------------------------------
# With no EMAIL_HOST_USER / EMAIL_HOST_PASSWORD the system still runs: emails are not sent, and the
# Message log says "Email is not set up yet". Gmail needs an App Password, not the normal password.
EMAIL_HOST = os.environ.get("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "").strip()
# Google shows App Passwords in four groups of four letters; the spaces are not part of it.
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "").replace(" ", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_TIMEOUT = 20
EMAIL_ENABLED = bool(EMAIL_HOST_USER and EMAIL_HOST_PASSWORD)
EMAIL_BACKEND = (
    "django.core.mail.backends.smtp.EmailBackend"
    if EMAIL_ENABLED
    else "django.core.mail.backends.console.EmailBackend"
)
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL") or (
    f"O3 Limited <{EMAIL_HOST_USER}>" if EMAIL_HOST_USER else "O3 Limited <noreply@localhost>"
)

# --- WhatsApp (Meta WhatsApp Cloud API) -------------------------------------------------------
# Off until WHATSAPP_ENABLED=true and the token and phone number ID are filled in. Rent reminders
# are template messages, so each template must be created and approved in Meta Business Manager
# first (see docs/WHATSAPP_SETUP.md for the wording to submit).
WHATSAPP_ENABLED = env_bool("WHATSAPP_ENABLED", False)
WHATSAPP_ACCESS_TOKEN = os.environ.get("WHATSAPP_ACCESS_TOKEN", "").strip()
WHATSAPP_PHONE_NUMBER_ID = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "").strip()
WHATSAPP_API_VERSION = os.environ.get("WHATSAPP_API_VERSION", "v26.0").strip()
WHATSAPP_TEMPLATE_REMINDER = os.environ.get("WHATSAPP_TEMPLATE_REMINDER", "rent_reminder")
WHATSAPP_TEMPLATE_OVERDUE = os.environ.get("WHATSAPP_TEMPLATE_OVERDUE", "rent_overdue")
WHATSAPP_TEMPLATE_INCREASE = os.environ.get("WHATSAPP_TEMPLATE_INCREASE", "rent_increase_notice")
WHATSAPP_TEMPLATE_LANGUAGE = os.environ.get("WHATSAPP_TEMPLATE_LANGUAGE", "en")

# --- Reminders and background jobs ------------------------------------------------------------
# Reminders go out 30, 14 and 7 days before rent is due. One "overdue" notice is sent if rent is
# still unpaid within this many days after the due date (0 turns it off). Older arrears are never
# chased automatically, so switching the system on does not message tenants about old debts.
OVERDUE_NOTICE_WINDOW_DAYS = int(os.environ.get("OVERDUE_NOTICE_WINDOW_DAYS", "14"))
REMINDER_HOUR = int(os.environ.get("REMINDER_HOUR", "8"))  # Lagos time, once a day

CELERY_BROKER_URL = os.environ.get("REDIS_URL", "redis://redis:6379/0")
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_IGNORE_RESULT = True
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BEAT_SCHEDULE = {
    "send-rent-reminders": {
        "task": "apps.notifications.tasks.send_due_reminders",
        "schedule": crontab(hour=REMINDER_HOUR, minute=0),
    },
    "send-lease-expiry-alerts": {
        "task": "apps.notifications.tasks.send_lease_expiry_alerts",
        "schedule": crontab(hour=REMINDER_HOUR, minute=15),
    },
}

# A shared cache (Redis) so the sign-in lock counts across all the web workers. Without a
# REDIS_URL (plain local runs, tests) each process keeps its own count.
if os.environ.get("REDIS_URL"):
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": os.environ["REDIS_URL"],
        }
    }

# Where the backup job leaves its files; the admin home page warns if they stop arriving.
BACKUP_DIR = Path(os.environ.get("BACKUP_DIR", BASE_DIR / "backups"))
BACKUP_STALE_HOURS = int(os.environ.get("BACKUP_STALE_HOURS", "36"))

# --- Static and media files -----------------------------------------------------------------
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
MEDIA_URL = "media/"
MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", BASE_DIR / "media"))
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
}

# --- Security -------------------------------------------------------------------------------
SESSION_COOKIE_HTTPONLY = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"

if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", True)
    SECURE_REDIRECT_EXEMPT = [r"^healthz$"]  # the container's own check talks plain http
    SESSION_COOKIE_SECURE = SECURE_SSL_REDIRECT
    CSRF_COOKIE_SECURE = SECURE_SSL_REDIRECT
    SECURE_HSTS_SECONDS = 31536000 if SECURE_SSL_REDIRECT else 0
    SECURE_HSTS_INCLUDE_SUBDOMAINS = SECURE_SSL_REDIRECT

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
