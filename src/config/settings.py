from pathlib import Path
import os
from urllib.parse import parse_qs, urlparse

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BASE_DIR.parent

load_dotenv(PROJECT_DIR / ".env")
load_dotenv(PROJECT_DIR / ".env.local", override=True)
load_dotenv(PROJECT_DIR / ".env.development.local", override=True)

DEFAULT_RUNTIME_DIR = Path("/tmp/ClinicaEspiro") if os.getenv("VERCEL") else Path.home() / "AppData" / "Local" / "ClinicaEspiro"
RUNTIME_DIR = Path(os.getenv("APP_RUNTIME_DIR", DEFAULT_RUNTIME_DIR))
RUNTIME_DIR.mkdir(parents=True, exist_ok=True)


def env_value(name, default=""):
    return os.getenv(name, default).strip()


def sqlite_database_config():
    return {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": RUNTIME_DIR / "dev.sqlite3",
    }


def postgres_url_config(database_url):
    parsed = urlparse(database_url)
    query = parse_qs(parsed.query)
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": parsed.path.lstrip("/") or env_value("DB_NAME", "postgres"),
        "USER": parsed.username or env_value("DB_USER"),
        "PASSWORD": parsed.password or env_value("DB_PASSWORD"),
        "HOST": parsed.hostname or env_value("DB_HOST", "127.0.0.1"),
        "PORT": str(parsed.port or env_value("DB_PORT", "5432")),
        "OPTIONS": {
            "sslmode": query.get("sslmode", [env_value("DB_SSLMODE", "require")])[0],
        },
    }


IS_PRODUCTION = (
    os.getenv("VERCEL", "").lower() in {"1", "true"}
    or os.getenv("RENDER", "").lower() in {"1", "true"}
    or os.getenv("APP_ENV", "").lower() == "production"
)


def env_flag(name, default=False):
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return bool(default)
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def build_database_config():
    if env_flag("FORCE_LOCAL_QA"):
        return sqlite_database_config()
    require_database = env_flag("REQUIRE_DATABASE", IS_PRODUCTION)
    database_url = env_value("DATABASE_URL") or env_value("POSTGRES_URL") or env_value("POSTGRES_URL_NON_POOLING")
    if database_url:
        return postgres_url_config(database_url)

    db_name = env_value("DB_NAME") or env_value("POSTGRES_DATABASE")
    db_user = env_value("DB_USER") or env_value("POSTGRES_USER")
    db_password = env_value("DB_PASSWORD") or env_value("POSTGRES_PASSWORD")
    db_host = env_value("DB_HOST") or env_value("POSTGRES_HOST")

    if any([db_name, db_user, db_password, db_host]):
        missing = [
            name
            for name, value in {
                "DB_NAME/POSTGRES_DATABASE": db_name,
                "DB_USER/POSTGRES_USER": db_user,
                "DB_PASSWORD/POSTGRES_PASSWORD": db_password,
                "DB_HOST/POSTGRES_HOST": db_host,
            }.items()
            if not value
        ]
        if missing:
            if require_database:
                raise ImproperlyConfigured(
                    "PostgreSQL environment variables are incomplete. "
                    f"Missing: {', '.join(missing)}. "
                    "For Supabase, set DATABASE_URL to the IPv4-compatible Session Pooler connection string."
                )
            return sqlite_database_config()

        return {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": db_name,
            "USER": db_user,
            "PASSWORD": db_password,
            "HOST": db_host,
            "PORT": env_value("DB_PORT", "5432"),
            "OPTIONS": {
                "sslmode": env_value("DB_SSLMODE", "require"),
            },
        }

    if require_database:
        raise ImproperlyConfigured(
            "REQUIRE_DATABASE is enabled but no PostgreSQL configuration was provided. "
            "Set DATABASE_URL (Supabase Session Pooler recommended) or DB_NAME/DB_USER/DB_PASSWORD/DB_HOST."
        )
    return sqlite_database_config()

SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-key-change-me")
DEBUG = os.getenv("DEBUG", "True").lower() == "true"
ALLOWED_HOSTS = [
    host.strip() for host in os.getenv("ALLOWED_HOSTS", "127.0.0.1,localhost,testserver").split(",") if host.strip()
]
render_external_hostname = env_value("RENDER_EXTERNAL_HOSTNAME")
if render_external_hostname and render_external_hostname not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(render_external_hostname)
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.getenv("CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "clinic",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.gzip.GZipMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "clinic.realtime.ClinicRealtimeInvalidationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "clinic.middleware.SecurityHeadersMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [PROJECT_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "clinic.context_processors.current_work_mode",
                "clinic.context_processors.clinic_realtime",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DATABASES = {"default": build_database_config()}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "es-ar"
TIME_ZONE = "America/Argentina/Buenos_Aires"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [PROJECT_DIR / "static"] if (PROJECT_DIR / "static").exists() else []
STATIC_ROOT = RUNTIME_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = RUNTIME_DIR / "media"
SUPABASE_URL = env_value("SUPABASE_URL")
SUPABASE_STORAGE_API_KEY = env_value("SUPABASE_SECRET_KEY") or env_value("SUPABASE_SERVICE_ROLE_KEY")
SUPABASE_REALTIME_PUBLISHABLE_KEY = (
    env_value("SUPABASE_PUBLISHABLE_KEY")
    or env_value("SUPABASE_ANON_KEY")
    or env_value("NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY")
    or env_value("NEXT_PUBLIC_SUPABASE_ANON_KEY")
)
SUPABASE_REALTIME_PUBLISH_KEY = SUPABASE_STORAGE_API_KEY
SUPABASE_STORAGE_BUCKET = env_value("SUPABASE_STORAGE_BUCKET", "attachments")
SUPABASE_STORAGE_SIGNED_URL_TTL = int(env_value("SUPABASE_STORAGE_SIGNED_URL_TTL", "3600") or "3600")
CLINIC_REALTIME_ENABLED = env_value("CLINIC_REALTIME_ENABLED", "false").lower() == "true"
CLINIC_REALTIME_ISSUER_URL = env_value("CLINIC_REALTIME_ISSUER_URL").rstrip("/")
CLINIC_REALTIME_JWT_PRIVATE_KEY = env_value("CLINIC_REALTIME_JWT_PRIVATE_KEY").replace("\\n", "\n")
CLINIC_REALTIME_JWT_KEY_ID = env_value("CLINIC_REALTIME_JWT_KEY_ID")
CLINIC_CLIENT_VERSION = (
    env_value("VERCEL_GIT_COMMIT_SHA")
    or env_value("CLINIC_CLIENT_VERSION", "local-dev")
)
CLINIC_SPECULATION_RULES = env_flag("CLINIC_SPECULATION_RULES", False)
# Telegram Bot API: envia resultados al medico y guarda el codigo elegido.
TELEGRAM_BOT_TOKEN = env_value("TELEGRAM_BOT_TOKEN")
TELEGRAM_WEBHOOK_SECRET = env_value("TELEGRAM_WEBHOOK_SECRET")
TELEGRAM_BOT_USERNAME = env_value("TELEGRAM_BOT_USERNAME").lstrip("@")
TELEGRAM_API_BASE_URL = env_value("TELEGRAM_API_BASE_URL", "https://api.telegram.org")
try:
    TELEGRAM_LINK_CODE_MINUTES = max(1, int(env_value("TELEGRAM_LINK_CODE_MINUTES", "15") or "15"))
except ValueError:
    TELEGRAM_LINK_CODE_MINUTES = 15
LOCAL_QA = env_flag("FORCE_LOCAL_QA")
USE_SUPABASE_STORAGE_REQUESTED = env_flag("USE_SUPABASE_STORAGE", True)
REQUIRE_SUPABASE_STORAGE = env_flag("REQUIRE_SUPABASE_STORAGE", bool(os.getenv("VERCEL")))
if not LOCAL_QA and env_flag("USE_SUPABASE_STORAGE", False) and (
    not SUPABASE_URL or not SUPABASE_STORAGE_API_KEY
):
    raise ImproperlyConfigured(
        "USE_SUPABASE_STORAGE is enabled but SUPABASE_URL or SUPABASE_SECRET_KEY is missing."
    )
if REQUIRE_SUPABASE_STORAGE and not LOCAL_QA:
    if not SUPABASE_URL or not SUPABASE_STORAGE_API_KEY:
        raise ImproperlyConfigured(
            "REQUIRE_SUPABASE_STORAGE is enabled but Supabase Storage credentials are missing "
            "(SUPABASE_URL + SUPABASE_SECRET_KEY/SUPABASE_SERVICE_ROLE_KEY)."
        )
    if not USE_SUPABASE_STORAGE_REQUESTED:
        raise ImproperlyConfigured(
            "REQUIRE_SUPABASE_STORAGE is enabled but USE_SUPABASE_STORAGE is disabled."
        )
USE_SUPABASE_STORAGE = (
    not LOCAL_QA
    and USE_SUPABASE_STORAGE_REQUESTED
    and bool(SUPABASE_URL)
    and bool(SUPABASE_STORAGE_API_KEY)
)

if USE_SUPABASE_STORAGE:
    STORAGES = {
        "default": {"BACKEND": "config.storage.SupabaseStorage"},
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
    }
else:
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
    }

# The Vercel Python function bundles the source tree; finders let WhiteNoise
# serve project and Django admin assets without relying on an ephemeral build directory.
WHITENOISE_USE_FINDERS = True

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = True
SECURE_SSL_REDIRECT = os.getenv("SECURE_SSL_REDIRECT", str(IS_PRODUCTION)).lower() == "true"
SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", str(IS_PRODUCTION)).lower() == "true"
CSRF_COOKIE_SECURE = os.getenv("CSRF_COOKIE_SECURE", str(IS_PRODUCTION)).lower() == "true"
SECURE_HSTS_SECONDS = int(env_value("SECURE_HSTS_SECONDS", "3600" if IS_PRODUCTION else "0") or "0")
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = False
AUTO_PURGE_RECYCLE_BIN = os.getenv("AUTO_PURGE_RECYCLE_BIN", "False").lower() == "true"
try:
    RECYCLE_BIN_RETENTION_DAYS = max(1, int(env_value("RECYCLE_BIN_RETENTION_DAYS", "30") or "30"))
except ValueError:
    RECYCLE_BIN_RETENTION_DAYS = 30
CLINIC_ANALYSIS_MODE = env_value("CLINIC_ANALYSIS_MODE", "sync").lower()
if CLINIC_ANALYSIS_MODE not in {"sync", "queue"}:
    CLINIC_ANALYSIS_MODE = "sync"
try:
    CLINIC_ANALYSIS_STALE_MINUTES = max(1, int(env_value("CLINIC_ANALYSIS_STALE_MINUTES", "15") or "15"))
except ValueError:
    CLINIC_ANALYSIS_STALE_MINUTES = 15
REDIS_URL = env_value("REDIS_URL") or env_value("UPSTASH_REDIS_URL")
if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "clinic-rate-limit",
        }
    }

if IS_PRODUCTION and (DEBUG or SECRET_KEY == "dev-secret-key-change-me"):
    raise RuntimeError("Produccion requiere DEBUG=False y un SECRET_KEY seguro.")

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "clinic:dashboard"
LOGOUT_REDIRECT_URL = "login"
# Temporary shared access code for the three clinic work-station accounts.
# It is intentionally fixed while the Render environment still has the legacy
# value, so a login cannot silently restore the previous password.
ROLE_SESSION_PASSWORD = "123"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
