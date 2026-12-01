import json
import os
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DEBUG = os.environ.get("DJANGO_DEBUG", "True").lower() == "true"
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY")
if not SECRET_KEY:
    if not DEBUG:
        raise RuntimeError("DJANGO_SECRET_KEY must be configured when DEBUG is disabled.")
    SECRET_KEY = "development-only-change-before-deploying"
allowed_hosts = [
    host.strip()
    for host in os.environ.get(
        "DJANGO_ALLOWED_HOSTS",
        "127.0.0.1,localhost" if DEBUG else "",
    ).split(",")
    if host.strip()
]
if not DEBUG and not allowed_hosts:
    raise RuntimeError("DJANGO_ALLOWED_HOSTS must be configured when DEBUG is disabled.")
ALLOWED_HOSTS = allowed_hosts

DATABASE_URL = os.environ.get("DATABASE_URL", "")
REDIS_URL = os.environ.get("REDIS_URL", "")
CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", REDIS_URL)
CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", "") or None
CELERY_TASK_IGNORE_RESULT = True
CELERY_TASK_PUBLISH_RETRY = False
RAZORPAY_KEY_ID = os.environ.get("RAZORPAY_KEY_ID", "")
RAZORPAY_KEY_SECRET = os.environ.get("RAZORPAY_KEY_SECRET", "")
RAZORPAY_WEBHOOK_SECRET = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "")
RAZORPAY_TEST_MODE = os.environ.get("RAZORPAY_TEST_MODE", "False").lower() == "true"
if not DEBUG and not DATABASE_URL:
    raise RuntimeError("DATABASE_URL must be configured when DEBUG is disabled.")
if not DEBUG and urlparse(DATABASE_URL).scheme not in {"postgres", "postgresql"}:
    raise RuntimeError("Production DATABASE_URL must use PostgreSQL.")
if not DEBUG and not REDIS_URL:
    raise RuntimeError("REDIS_URL must be configured when DEBUG is disabled.")


def _database_config(database_url):
    if not database_url:
        return {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}
    parsed = urlparse(database_url)
    if parsed.scheme in {"postgres", "postgresql"}:
        if not parsed.path.strip("/"):
            raise RuntimeError("DATABASE_URL must include a PostgreSQL database name.")
        query = parse_qs(parsed.query)
        options = {"connect_timeout": 10}
        if query.get("sslmode"):
            options["sslmode"] = query["sslmode"][-1]
        config = {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": unquote(parsed.path.lstrip("/")),
            "USER": unquote(parsed.username or ""),
            "PASSWORD": unquote(parsed.password or ""),
            "HOST": parsed.hostname or "",
            "PORT": str(parsed.port or 5432),
            "CONN_MAX_AGE": int(os.environ.get("DATABASE_CONN_MAX_AGE", "60")),
            "OPTIONS": options,
        }
        return config
    if parsed.scheme == "sqlite":
        path = unquote(parsed.path)
        if parsed.netloc and parsed.netloc != "localhost":
            path = f"//{parsed.netloc}{path}"
        elif os.name == "nt" and len(path) >= 3 and path[0] == "/" and path[2] == ":":
            path = path[1:]
        if not path:
            raise RuntimeError("DATABASE_URL must include a SQLite database path.")
        return {"ENGINE": "django.db.backends.sqlite3", "NAME": path}
    raise RuntimeError("DATABASE_URL must use PostgreSQL or SQLite.")
INSTALLED_APPS = [
    "daphne",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "channels",
    "user.apps.UserConfig",
    "admin.apps.AdminConfig",
    "developer.apps.DeveloperConfig",
    "payments.apps.PaymentsConfig",
    "community.apps.CommunityConfig",
    "engagement.apps.EngagementConfig",
    "events.apps.EventsConfig",
    "lfg.apps.LFGConfig",
    "parties.apps.PartiesConfig",
    "shorts.apps.ShortsConfig",
    "social.apps.SocialConfig",
    "streams.apps.StreamsConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "user.middleware.AdminConsoleOnlyMiddleware",
    "social.middleware.PresenceMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "admin" / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "user.context_processors.unread_notification_count",
                "streams.context_processors.creator_channels",
            ],
        },
    },
]
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DATABASES = {"default": _database_config(DATABASE_URL)}

AUTH_USER_MODEL = "user.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "user:login"
LOGIN_REDIRECT_URL = "user:dashboard"
LOGOUT_REDIRECT_URL = "user:store"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
}

if REDIS_URL:
    CHANNEL_LAYERS = {
        "default": {
            "BACKEND": "channels_redis.core.RedisChannelLayer",
            "CONFIG": {"hosts": [REDIS_URL]},
        }
    }
else:
    CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}
    if not DEBUG:
        raise RuntimeError("REDIS_URL must be configured for production Channels.")
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


def _email_backend_config(debug, backend_override, configured_host):
    if backend_override:
        return backend_override
    if configured_host or not debug:
        return "django.core.mail.backends.smtp.EmailBackend"
    return "django.core.mail.backends.console.EmailBackend"


def _validate_email_transport(use_tls, use_ssl):
    if use_tls and use_ssl:
        raise RuntimeError("EMAIL_USE_TLS and EMAIL_USE_SSL cannot both be enabled.")


EMAIL_BACKEND = _email_backend_config(
    DEBUG,
    os.environ.get("EMAIL_BACKEND", ""),
    os.environ.get("EMAIL_HOST", "").strip(),
)
EMAIL_HOST = os.environ.get("EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "25"))
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "False").lower() == "true"
EMAIL_USE_SSL = os.environ.get("EMAIL_USE_SSL", "False").lower() == "true"
EMAIL_TIMEOUT = int(os.environ.get("EMAIL_TIMEOUT", "10"))
_validate_email_transport(EMAIL_USE_TLS, EMAIL_USE_SSL)
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "PlayTrace <noreply@playtrace.local>")
PASSWORD_RESET_TIMEOUT = 3600  # 1 hour
PLAYTRACE_AI_API_URL = os.environ.get("PLAYTRACE_AI_API_URL", "")
PLAYTRACE_AI_API_KEY = os.environ.get("PLAYTRACE_AI_API_KEY", "")
PLAYTRACE_AI_MODEL = os.environ.get("PLAYTRACE_AI_MODEL", "")
PLAYTRACE_STREAM_MTX_API_URL = os.environ.get("PLAYTRACE_STREAM_MTX_API_URL", "")
PLAYTRACE_STREAM_MTX_API_USERNAME = os.environ.get("PLAYTRACE_STREAM_MTX_API_USERNAME", "")
PLAYTRACE_STREAM_MTX_API_PASSWORD = os.environ.get("PLAYTRACE_STREAM_MTX_API_PASSWORD", "")
PLAYTRACE_STREAM_RTMP_BASE_URL = os.environ.get("PLAYTRACE_STREAM_RTMP_BASE_URL", "")
PLAYTRACE_STREAM_WHEP_BASE_URL = os.environ.get("PLAYTRACE_STREAM_WHEP_BASE_URL", "")
PLAYTRACE_STREAM_HLS_BASE_URL = os.environ.get("PLAYTRACE_STREAM_HLS_BASE_URL", "")
PLAYTRACE_STREAM_START_TIMEOUT_SECONDS = int(
    os.environ.get("PLAYTRACE_STREAM_START_TIMEOUT_SECONDS", "120"),
)
if PLAYTRACE_STREAM_START_TIMEOUT_SECONDS < 1:
    raise RuntimeError("PLAYTRACE_STREAM_START_TIMEOUT_SECONDS must be at least one second.")
def _packaged_ffmpeg_binary():
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
        return get_ffmpeg_exe()
    except ImportError:
        return "ffmpeg"


PLAYTRACE_FFMPEG_BINARY = os.environ.get(
    "PLAYTRACE_FFMPEG_BINARY",
    _packaged_ffmpeg_binary(),
)
PLAYTRACE_FFPROBE_BINARY = os.environ.get("PLAYTRACE_FFPROBE_BINARY", "ffprobe")
PLAYTRACE_SHORT_PROCESSING_TIMEOUT_SECONDS = int(
    os.environ.get("PLAYTRACE_SHORT_PROCESSING_TIMEOUT_SECONDS", "180"),
)
if PLAYTRACE_SHORT_PROCESSING_TIMEOUT_SECONDS < 1:
    raise RuntimeError("PLAYTRACE_SHORT_PROCESSING_TIMEOUT_SECONDS must be at least one second.")
try:
    PLAYTRACE_WEBRTC_ICE_SERVERS = json.loads(
        os.environ.get("PLAYTRACE_WEBRTC_ICE_SERVERS", "[]"),
    )
except json.JSONDecodeError as exc:
    raise RuntimeError("PLAYTRACE_WEBRTC_ICE_SERVERS must be a JSON array.") from exc
if not isinstance(PLAYTRACE_WEBRTC_ICE_SERVERS, list):
    raise RuntimeError("PLAYTRACE_WEBRTC_ICE_SERVERS must be a JSON array.")
for ice_server in PLAYTRACE_WEBRTC_ICE_SERVERS:
    urls = ice_server.get("urls") if isinstance(ice_server, dict) else None
    if not (
        isinstance(urls, str) and urls
        or isinstance(urls, list) and urls and all(isinstance(url, str) and url for url in urls)
    ):
        raise RuntimeError(
            "Each PLAYTRACE_WEBRTC_ICE_SERVERS entry must have a non-empty string or string-list 'urls'."
        )

if not DEBUG:
    SECURE_SSL_REDIRECT = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    CSRF_COOKIE_SAMESITE = "Lax"
    SECURE_HSTS_SECONDS = 31_536_000
    SECURE_HSTS_PRELOAD = True
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_REFERRER_POLICY = "same-origin"
    CSRF_TRUSTED_ORIGINS = [
        origin.strip()
        for origin in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",")
        if origin.strip()
    ]

if os.environ.get("AWS_STORAGE_BUCKET_NAME"):
    STORAGES = {
        "default": {"BACKEND": "storages.backends.s3.S3Storage"},
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }
    AWS_STORAGE_BUCKET_NAME = os.environ["AWS_STORAGE_BUCKET_NAME"]
    AWS_S3_REGION_NAME = os.environ.get("AWS_S3_REGION_NAME", "")
    AWS_S3_ENDPOINT_URL = os.environ.get("AWS_S3_ENDPOINT_URL", "") or None
    AWS_DEFAULT_ACL = None
    AWS_S3_FILE_OVERWRITE = False
    AWS_QUERYSTRING_AUTH = True
