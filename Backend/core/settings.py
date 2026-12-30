"""
Endpoint Audit Dashboard – Django settings (Local-Only)

Database: SQLite (local development)
Storage: Filebase S3-compatible (audit reports)
"""
import logging
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from django.core.exceptions import ImproperlyConfigured
from decouple import Config, Csv, RepositoryEnv, config as default_config

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent

env_file = os.getenv("ENDPOINT_SENTINEL_ENV_FILE")
if env_file:
    env_path = Path(env_file)
    if not env_path.is_absolute():
        env_path = BASE_DIR / env_path
    config = Config(RepositoryEnv(str(env_path)))
else:
    config = default_config

SECRET_KEY = config('SECRET_KEY')
DEBUG = config('DEBUG', cast=bool)
ALLOWED_HOSTS = config('ALLOWED_HOSTS', cast=Csv())

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "rest_framework",
    "rest_framework.authtoken",
    "dashboard",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "core.urls"

# ── Templates Configuration ────────────────────────────────────────────────────
# Admin interface needs templates, but API views don't
TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = "core.wsgi.application"

# ── Database Configuration ────────────────────────────────────────────────────
# Support both SQLite (local) and PostgreSQL (Supabase cloud)
DB_ENGINE = config("DB_ENGINE", default="django.db.backends.sqlite3")

if DB_ENGINE == "django.db.backends.postgresql":
    DATABASES = {
        "default": {
            "ENGINE": DB_ENGINE,
            "NAME": config("DB_NAME"),
            "USER": config("DB_USER"),
            "PASSWORD": config("DB_PASSWORD"),
            "HOST": config("DB_HOST"),
            "PORT": config("DB_PORT", cast=int),
            # CONN_MAX_AGE must be 0 when using Supabase shared pooler (PgBouncer
            # transaction mode). Persistent connections cause stale cursor errors
            # because PgBouncer routes each transaction to a potentially different
            # backend connection, invalidating any server-side cursor opened earlier.
            "CONN_MAX_AGE": 0,
            # Disable server-side cursors entirely — PgBouncer transaction mode
            # does not support them (raises InvalidCursorName in Django admin).
            "DISABLE_SERVER_SIDE_CURSORS": True,
            "OPTIONS": {
                "connect_timeout": 10,
            },
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": DB_ENGINE,
            "NAME": config("DB_NAME", default=str(BASE_DIR / "db.sqlite3")),
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = config('TIME_ZONE', default='Asia/Kolkata')
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

DASHBOARD_EMAIL_CODE_ENABLED = config('DASHBOARD_EMAIL_CODE_ENABLED', default=False, cast=bool)
DASHBOARD_EMAIL_CODE_RECIPIENT = config('DASHBOARD_EMAIL_CODE_RECIPIENT', default='helpdesk@pyleusa.com')
DASHBOARD_MAIL_TRANSPORT = config('DASHBOARD_MAIL_TRANSPORT', default='smtp')
DASHBOARD_SMTP_TENANT_ID = config('DASHBOARD_SMTP_TENANT_ID', default='')
DASHBOARD_SMTP_CLIENT_ID = config('DASHBOARD_SMTP_CLIENT_ID', default='')
DASHBOARD_SMTP_CLIENT_SECRET = config('DASHBOARD_SMTP_CLIENT_SECRET', default='')
EMAIL_HOST = config('EMAIL_HOST', default='localhost')
EMAIL_PORT = config('EMAIL_PORT', default=587, cast=int)
EMAIL_HOST_USER = config('EMAIL_HOST_USER', default='')
EMAIL_HOST_PASSWORD = config('EMAIL_HOST_PASSWORD', default='')
EMAIL_USE_TLS = config('EMAIL_USE_TLS', default=True, cast=bool)
EMAIL_USE_SSL = config('EMAIL_USE_SSL', default=False, cast=bool)
EMAIL_TIMEOUT = 10
DEFAULT_FROM_EMAIL = config('DEFAULT_FROM_EMAIL', default='')

# ── Report Storage ────────────────────────────────────────────────────────
GEOIP_CITY_DATABASE = config("GEOIP_CITY_DATABASE", default="")
AGENT_EGRESS_TRUSTED_PROXY_CIDRS = config("AGENT_EGRESS_TRUSTED_PROXY_CIDRS", default="", cast=Csv())

REPORT_STORAGE = config('REPORT_STORAGE', default='local').lower()

# ── Filebase S3-Compatible Storage ─────────────────────────────────────────────
# For storing audit reports
FILEBASE_ENDPOINT = config('FILEBASE_ENDPOINT', default='https://s3.filebase.com')
FILEBASE_BUCKET = config('FILEBASE_BUCKET', default='endpoint-dashboard-reports')
FILEBASE_ACCESS_KEY = config('FILEBASE_ACCESS_KEY', default='')
FILEBASE_SECRET_KEY = config('FILEBASE_SECRET_KEY', default='')

# ── Backblaze B2 Storage ───────────────────────────────────────────────────────
# For storing and retrieving audit reports from anywhere
B2_APPLICATION_KEY_ID = config('B2_APPLICATION_KEY_ID', default='')
B2_APPLICATION_KEY = config('B2_APPLICATION_KEY', default='')
B2_BUCKET = config('B2_BUCKET', default='Endpoint-Dashboard')
B2_ENDPOINT = config('B2_ENDPOINT', default='https://s3.us-east-005.backblazeb2.com')
B2_REGION = config('B2_REGION', default='us-east-005')
WINDOWS_LOCAL_AUDIT_MACS = config("WINDOWS_LOCAL_AUDIT_MACS", default="", cast=Csv())

# Local reports directory (fallback if Filebase unavailable)
REPORTS_BASE_DIR = BASE_DIR / "Reports"
REPORTS_BASE_DIR.mkdir(exist_ok=True)

# ── Heartbeat API Key ──────────────────────────────────────────────────────────
# REQUIRED: All agents must send: Authorization: Bearer <this value>
HEARTBEAT_API_KEY = config('HEARTBEAT_API_KEY')
WINDOWS_ENROLLMENT_KEY = config('WINDOWS_ENROLLMENT_KEY', default='')
AWS_REPORTS_BUCKET = config('AWS_REPORTS_BUCKET', default='')

# ── CSRF & Security ────────────────────────────────────────────────────────────
# REQUIRED: Trusted origins for CSRF protection
CSRF_TRUSTED_ORIGINS = config('CSRF_TRUSTED_ORIGINS', cast=Csv())

# ── Agent Configuration ────────────────────────────────────────────────────────
# Wake-on-LAN
WOL_BROADCAST_IP = config('WOL_BROADCAST_IP', default='255.255.255.255')
WOL_PORT = config('WOL_PORT', default=9, cast=int)

# Current agent version — bump this when new scripts are deployed
AGENT_PUBLIC_ORIGIN = config("AGENT_PUBLIC_ORIGIN", default="https://47.21.197.149")
AGENT_CURRENT_VERSION = config('AGENT_CURRENT_VERSION', default='2.0')

# Command polling
COMMAND_POLL_INTERVAL = config('COMMAND_POLL_INTERVAL', default=60, cast=int)
COMMAND_EXPIRATION_SECONDS = config('COMMAND_EXPIRATION_SECONDS', default=3600, cast=int)

# ── CORS Configuration ─────────────────────────────────────────────────────────
# Allow TypeScript frontend to call Django REST API
CORS_ALLOWED_ORIGINS = config('CORS_ALLOWED_ORIGINS', cast=Csv(), default='http://localhost:3000,http://localhost:5173')
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_METHODS = [
    'DELETE',
    'GET',
    'OPTIONS',
    'PATCH',
    'POST',
    'PUT',
]
CORS_ALLOW_HEADERS = [
    'accept',
    'accept-encoding',
    'authorization',
    'content-type',
    'dnt',
    'origin',
    'user-agent',
    'x-csrftoken',
    'x-requested-with',
    'x-account-type',
]

# ── REST Framework Configuration ───────────────────────────────────────────────
REST_FRAMEWORK = {
    'DEFAULT_RENDERER_CLASSES': [
        'rest_framework.renderers.JSONRenderer',
    ],
}

# ── Django Admin Configuration ──────────────────────────────────────────────────
# Use atomic requests to prevent cursor timeout issues with Supabase pooler
ATOMIC_REQUESTS = True

# ── WatchGuard Cloud Integration ──────────────────────────────────────────────
WG_API_BASE    = config('WG_API_BASE',    default='')
WG_ACCOUNT_ID  = config('WG_ACCOUNT_ID',  default='')
WG_ACCESS_ID   = config('WG_ACCESS_ID',   default='')
WG_PASSWORD    = config('WG_PASSWORD',    default='')
WG_API_KEY     = config('WG_API_KEY',     default='')


# Image/runtime settings. Only the production Compose service sets this flag.
ENDPOINT_SENTINEL_PRODUCTION = config("ENDPOINT_SENTINEL_PRODUCTION", default=False, cast=bool)
B2_IMPORT_ENABLED = config(
    "B2_IMPORT_ENABLED",
    default=ENDPOINT_SENTINEL_PRODUCTION and all(
        (B2_APPLICATION_KEY_ID, B2_APPLICATION_KEY, B2_BUCKET, B2_REGION)
    ) and urlsplit(B2_ENDPOINT).scheme == "https",
    cast=bool,
)
B2_IMPORT_INTERVAL_SECONDS = config("B2_IMPORT_INTERVAL_SECONDS", default=1800, cast=int)
METRICS_RETENTION_DAYS = config("METRICS_RETENTION_DAYS", default=0, cast=int)
METRICS_CLEANUP_BATCH_SIZE = config("METRICS_CLEANUP_BATCH_SIZE", default=1000, cast=int)
WINDOWS_PACKAGE_SIGNER_THUMBPRINT = config("WINDOWS_PACKAGE_SIGNER_THUMBPRINT", default="").upper()
WINDOWS_PILOT_DEVICE_ID = config("WINDOWS_PILOT_DEVICE_ID", default="")
WINDOWS_PILOT_ACTIVATION_ID = config("WINDOWS_PILOT_ACTIVATION_ID", default=0, cast=int)
WINDOWS_PILOT_CATALOG_SHA256 = config("WINDOWS_PILOT_CATALOG_SHA256", default="").lower()
WINDOWS_ROLLOUT_COMPANY_ID = config("WINDOWS_ROLLOUT_COMPANY_ID", default=0, cast=int)
# The authorized Sound Around host shares the existing company restriction.
WINDOWS_STANDALONE_COMPANY_ID = config(
    "WINDOWS_STANDALONE_COMPANY_ID", cast=int,
    default=WINDOWS_ROLLOUT_COMPANY_ID if (
        ENDPOINT_SENTINEL_PRODUCTION and AGENT_PUBLIC_ORIGIN.rstrip("/") == "https://47.21.197.149"
    ) else 0,
)
# The production API still requires an enrollment grant issued for this tenant.
MACOS_STANDALONE_ENROLLMENT_ENABLED = config(
    "MACOS_STANDALONE_ENROLLMENT_ENABLED",
    default=bool(
        ENDPOINT_SENTINEL_PRODUCTION and WINDOWS_STANDALONE_COMPANY_ID
        and AGENT_PUBLIC_ORIGIN.rstrip("/") == "https://47.21.197.149"
    ),
    cast=bool,
)
WINDOWS_LOCAL_AUDIT_PILOT_ENABLED = config(
    "WINDOWS_LOCAL_AUDIT_PILOT_ENABLED",
    default=bool(
        ENDPOINT_SENTINEL_PRODUCTION and WINDOWS_STANDALONE_COMPANY_ID
        and AGENT_PUBLIC_ORIGIN.rstrip("/") == "https://47.21.197.149"
    ),
    cast=bool,
)
# Sound Around temporarily opted out for this exact signed installer batch.
# Set WINDOWS_BATCH_APPROVAL_EXEMPT_DIGEST to an empty value to restore approval.
WINDOWS_BATCH_APPROVAL_EXEMPT_DIGEST = config(
    "WINDOWS_BATCH_APPROVAL_EXEMPT_DIGEST",
    default="7c0df41d3dd77d001f48ca81c1f97b1136c7407dc18fa41a9458e8925300c190"
    if ENDPOINT_SENTINEL_PRODUCTION and AGENT_PUBLIC_ORIGIN.rstrip("/") == "https://47.21.197.149" else "",
).strip().lower()
WINDOWS_ROLLOUT_ACTIVATIONS = config("WINDOWS_ROLLOUT_ACTIVATIONS", default="{}", cast=json.loads)
WINDOWS_AGENT_UPDATES_ENABLED = config("WINDOWS_AGENT_UPDATES_ENABLED", default=False, cast=bool)
ENDPOINT_SENTINEL_BACKEND_VERSION = config("ENDPOINT_SENTINEL_BACKEND_VERSION", default="development")

if WINDOWS_PACKAGE_SIGNER_THUMBPRINT and not re.fullmatch(r"[0-9A-F]{40}", WINDOWS_PACKAGE_SIGNER_THUMBPRINT):
    raise ImproperlyConfigured("Invalid Windows package publisher certificate pin")
if any((WINDOWS_PILOT_DEVICE_ID, WINDOWS_PILOT_ACTIVATION_ID, WINDOWS_PILOT_CATALOG_SHA256)):
    try:
        WINDOWS_PILOT_DEVICE_ID = str(UUID(WINDOWS_PILOT_DEVICE_ID))
    except ValueError as exc:
        raise ImproperlyConfigured("Windows pilot requires a valid device UUID") from exc
    if (not 0 < WINDOWS_PILOT_ACTIVATION_ID <= 2**63 - 1
            or not re.fullmatch(r"[0-9a-f]{64}", WINDOWS_PILOT_CATALOG_SHA256)
            or not WINDOWS_PACKAGE_SIGNER_THUMBPRINT):
        raise ImproperlyConfigured("Windows pilot requires an activation, approved catalog digest and publisher pin")
if WINDOWS_ROLLOUT_COMPANY_ID or WINDOWS_ROLLOUT_ACTIVATIONS != {}:
    if (not WINDOWS_PILOT_DEVICE_ID or not 0 < WINDOWS_ROLLOUT_COMPANY_ID <= 2**63 - 1
            or not isinstance(WINDOWS_ROLLOUT_ACTIVATIONS, dict)
            or not 1 <= len(WINDOWS_ROLLOUT_ACTIVATIONS) <= 4):
        raise ImproperlyConfigured("Windows rollout requires the existing pilot and one to four company device assignments")
    try:
        canonical_ids = {str(UUID(device_id)) for device_id in WINDOWS_ROLLOUT_ACTIVATIONS}
    except ValueError as exc:
        raise ImproperlyConfigured("Invalid Windows rollout device UUID") from exc
    activation_ids = set()
    for activation_id in WINDOWS_ROLLOUT_ACTIVATIONS.values():
        if type(activation_id) is not int or not 0 < activation_id <= 2**63 - 1:
            raise ImproperlyConfigured("Invalid Windows rollout activation ID")
        activation_ids.add(activation_id)
    if (canonical_ids != set(WINDOWS_ROLLOUT_ACTIVATIONS)
            or WINDOWS_PILOT_DEVICE_ID in canonical_ids
            or WINDOWS_PILOT_ACTIVATION_ID in activation_ids
            or len(activation_ids) != len(canonical_ids)):
        raise ImproperlyConfigured("Windows rollout identities must be canonical and distinct from each other and the pilot")
if not 30 <= B2_IMPORT_INTERVAL_SECONDS <= 86400:
    raise ImproperlyConfigured("B2_IMPORT_INTERVAL_SECONDS must be between 30 and 86400")
if not 0 <= METRICS_RETENTION_DAYS <= 3650 or not 1 <= METRICS_CLEANUP_BATCH_SIZE <= 5000:
    raise ImproperlyConfigured("Invalid metrics retention or cleanup batch configuration")
if B2_IMPORT_ENABLED and not all((B2_APPLICATION_KEY_ID, B2_APPLICATION_KEY, B2_BUCKET, B2_REGION)):
    raise ImproperlyConfigured("B2 import requires configured bucket, region, and B2 credentials")
if B2_IMPORT_ENABLED and urlsplit(B2_ENDPOINT).scheme != "https":
    raise ImproperlyConfigured("B2 import requires an HTTPS endpoint")

if ENDPOINT_SENTINEL_PRODUCTION:
    if DEBUG or DB_ENGINE != "django.db.backends.postgresql":
        raise ImproperlyConfigured("Production requires DEBUG=False and PostgreSQL")
    database = DATABASES["default"]
    if not all((database["NAME"], database["HOST"], database["USER"], database["PASSWORD"])):
        raise ImproperlyConfigured("Production PostgreSQL settings must be explicitly configured")
    if database["HOST"].lower() in {"localhost", "127.0.0.1", "::1"}:
        raise ImproperlyConfigured("Production PostgreSQL must use the approved separate database service")
    origin = urlsplit(AGENT_PUBLIC_ORIGIN)
    if (origin.scheme != "https" or not origin.hostname or origin.username or origin.password
            or origin.path not in ("", "/") or origin.query or origin.fragment
            or origin.hostname not in ALLOWED_HOSTS or AGENT_PUBLIC_ORIGIN.rstrip("/") not in CSRF_TRUSTED_ORIGINS):
        raise ImproperlyConfigured("Configure the production HTTPS agent origin, allowed host, and CSRF origin")
    if "*" in ALLOWED_HOSTS or not SECRET_KEY or not HEARTBEAT_API_KEY:
        raise ImproperlyConfigured("Production requires scoped hosts and nonempty signing and heartbeat keys")
    if WINDOWS_ENROLLMENT_KEY and WINDOWS_ENROLLMENT_KEY == HEARTBEAT_API_KEY:
        raise ImproperlyConfigured("Windows enrollment requires a separate key")
    if WINDOWS_ENROLLMENT_KEY and not WINDOWS_PACKAGE_SIGNER_THUMBPRINT:
        raise ImproperlyConfigured("Production Windows enrollment requires an independently pinned publisher certificate")
