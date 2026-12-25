
from pathlib import Path
import os
from email.utils import formataddr
import secrets

BASE_DIR = Path(__file__).resolve().parent.parent


# =========================================================
# SECURITY
# =========================================================

DEBUG = os.environ.get("DJANGO_DEBUG", "true").casefold() == "true"

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY")

if not SECRET_KEY:
    if not DEBUG:
        raise RuntimeError(
            "DJANGO_SECRET_KEY must be configured when DEBUG is disabled."
        )
    SECRET_KEY = secrets.token_urlsafe(50)


def env_list(name, default=""):
    return [
        value.strip()
        for value in os.environ.get(name, default).split(",")
        if value.strip()
    ]


ALLOWED_HOSTS = env_list(
    "DJANGO_ALLOWED_HOSTS",
    "127.0.0.1,localhost" if DEBUG else "",
)

render_hostname = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "").strip()
if render_hostname and render_hostname not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(render_hostname)

if not DEBUG and not ALLOWED_HOSTS:
    raise RuntimeError(
        "DJANGO_ALLOWED_HOSTS must list the production host names."
    )


CSRF_TRUSTED_ORIGINS = env_list(
    "DJANGO_CSRF_TRUSTED_ORIGINS",
    (
        "http://localhost:5173,http://localhost:5174,"
        "http://localhost:5175,http://localhost:5176,"
        "http://localhost:5177,"
        "http://127.0.0.1:5173,http://127.0.0.1:5174,"
        "http://127.0.0.1:5175,http://127.0.0.1:5176,"
        "http://127.0.0.1:5177"
    ) if DEBUG else "",
)


SECURE_SSL_REDIRECT = (
    os.environ.get(
        "DJANGO_SECURE_SSL_REDIRECT",
        str(not DEBUG),
    ).casefold()
    == "true"
)

SECURE_HSTS_SECONDS = int(
    os.environ.get(
        "DJANGO_SECURE_HSTS_SECONDS",
        "0" if DEBUG else "31536000",
    )
)

SECURE_HSTS_INCLUDE_SUBDOMAINS = (
    os.environ.get(
        "DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS",
        "false",
    ).casefold()
    == "true"
)

SECURE_HSTS_PRELOAD = (
    os.environ.get(
        "DJANGO_SECURE_HSTS_PRELOAD",
        "false",
    ).casefold()
    == "true"
)

SESSION_COOKIE_SECURE = (
    os.environ.get(
        "DJANGO_SESSION_COOKIE_SECURE",
        str(not DEBUG),
    ).casefold()
    == "true"
)

CSRF_COOKIE_SECURE = (
    os.environ.get(
        "DJANGO_CSRF_COOKIE_SECURE",
        str(not DEBUG),
    ).casefold()
    == "true"
)

SECURE_CONTENT_TYPE_NOSNIFF = True

SECURE_PROXY_SSL_HEADER = (
    ("HTTP_X_FORWARDED_PROTO", "https")
    if os.environ.get(
        "DJANGO_TRUST_X_FORWARDED_PROTO",
        "false",
    ).casefold() == "true"
    else None
)


# =========================================================
# APPLICATIONS
# =========================================================

INSTALLED_APPS = [
    # CORS
    "corsheaders",

    # Django
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",

    # REST Framework
    "rest_framework",
    "rest_framework_simplejwt",

    # Project apps
    "accounts",
    "students",
    "faculty",
    "locations",
    "examinations",
    "allocation",
    "duty_management",
    "notifications",
    "reports",
    "admin_panel",
    "notices",
]


# =========================================================
# MIDDLEWARE
# =========================================================

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]


# =========================================================
# URLS
# =========================================================

ROOT_URLCONF = "config.urls"


# =========================================================
# TEMPLATES
# =========================================================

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


# =========================================================
# WSGI
# =========================================================

WSGI_APPLICATION = "config.wsgi.application"


# =========================================================
# DATABASE
# =========================================================

DB_ENGINE = os.environ.get("DB_ENGINE", "mysql").casefold()

if DB_ENGINE == "sqlite":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": os.environ.get(
                "DB_SQLITE_PATH",
                str(BASE_DIR / "db.sqlite3"),
            ),
        }
    }

elif DB_ENGINE == "mysql":
    DB_USER = os.environ.get("DB_USER", "root")
    DB_PASSWORD = os.environ.get("DB_PASSWORD", "")
    DB_NAME = os.environ.get(
        "DB_NAME",
        "smart_exam_management",
    )
    DB_HOST = os.environ.get("DB_HOST", "127.0.0.1")
    DB_PORT = os.environ.get("DB_PORT", "3306")

    if not DEBUG and (
        DB_USER.casefold() == "root" or not DB_PASSWORD
    ):
        raise RuntimeError(
            "Production MySQL requires a non-root DB_USER "
            "and a non-empty DB_PASSWORD."
        )

    ssl_ca_path = os.environ.get("DB_SSL_CA_PATH", "").strip()
    if not DEBUG and not ssl_ca_path:
        raise RuntimeError(
            "DB_SSL_CA_PATH must point to the Aiven CA certificate "
            "when using MySQL in production."
        )

    database_options = {"charset": "utf8mb4"}
    if ssl_ca_path:
        database_options["ssl"] = {"ca": ssl_ca_path}

    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.mysql",
            "NAME": DB_NAME,
            "USER": DB_USER,
            "PASSWORD": DB_PASSWORD,
            "HOST": DB_HOST,
            "PORT": DB_PORT,
            "OPTIONS": database_options,
            "TEST": {
                "NAME": os.environ.get(
                    "TEST_DB_NAME",
                    "test_smart_exam_management_coordinator_isolated",
                ),
            },
        }
    }

else:
    raise RuntimeError(
        "DB_ENGINE must be either 'mysql' or 'sqlite'."
    )


# =========================================================
# PASSWORD VALIDATION
# =========================================================

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "UserAttributeSimilarityValidator"
        ),
    },
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "MinimumLengthValidator"
        ),
    },
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "CommonPasswordValidator"
        ),
    },
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "NumericPasswordValidator"
        ),
    },
]


# =========================================================
# INTERNATIONALIZATION
# =========================================================

LANGUAGE_CODE = "en-us"

TIME_ZONE = "Asia/Kolkata"

USE_I18N = True

USE_TZ = True


# =========================================================
# STATIC FILES
# =========================================================

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"


# =========================================================
# DEFAULT PRIMARY KEY
# =========================================================

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# =========================================================
# DJANGO REST FRAMEWORK
# =========================================================

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": (
        "rest_framework.permissions.IsAuthenticated",
    ),
}


# =========================================================
# CORS
# =========================================================

CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS")

CORS_ALLOWED_ORIGIN_REGEXES = (
    [
        r"^http://localhost:\d+$",
        r"^http://127\.0\.0\.1:\d+$",
    ]
    if DEBUG
    else []
)

CORS_ALLOW_CREDENTIALS = True

CORS_ALLOW_HEADERS = [
    "accept",
    "authorization",
    "content-type",
    "user-agent",
    "x-csrftoken",
    "x-requested-with",
]


# =========================================================
# CSRF
# =========================================================

# CSRF_TRUSTED_ORIGINS is configured in the SECURITY section above.


# =========================================================
# FACULTY LOGIN CONFIGURATION
# =========================================================

FACULTY_USERNAME_TEMPLATE = "{employee_id}"


# =========================================================
# EMAIL CONFIGURATION
# =========================================================

EMAIL_BACKEND = os.environ.get(
    "EMAIL_BACKEND",
    "django.core.mail.backends.smtp.EmailBackend",
)

EMAIL_HOST = os.environ.get(
    "EMAIL_HOST",
    "smtp.gmail.com",
)

EMAIL_PORT = int(
    os.environ.get("EMAIL_PORT", "587")
)

EMAIL_USE_TLS = True

EMAIL_HOST_USER = os.environ.get(
    "EMAIL_HOST_USER",
    "",
)

EMAIL_HOST_PASSWORD = os.environ.get(
    "EMAIL_HOST_PASSWORD",
    "",
)

DEFAULT_FROM_EMAIL = (
    formataddr(("Smart Exam Management", EMAIL_HOST_USER))
    if EMAIL_HOST_USER
    else ""
)
EMAIL_TIMEOUT = int(os.environ.get("EMAIL_TIMEOUT", "15"))
