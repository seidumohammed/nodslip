"""Settings come from the environment.

The defaults are the safe ones for a live server.
"""

from pathlib import Path

import environ
from django.utils.csp import CSP

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env()
env.read_env(BASE_DIR / ".env")

DEBUG = env.bool("DEBUG", default=False)
SECRET_KEY = env("SECRET_KEY")
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[])
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])
# Render sets this to the site's address.
if host := env("RENDER_EXTERNAL_HOSTNAME", default=""):
    ALLOWED_HOSTS.append(host)
    CSRF_TRUSTED_ORIGINS.append(f"https://{host}")

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "people",
    "django.contrib.postgres",
    "history",
    "rules",
    "spending",
    "mail",
    "demo",  # Only old migrations. See demo/apps.py.
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Every page needs a signed-in person unless it says otherwise, so a
    # new page cannot forget the check.
    "django.contrib.auth.middleware.LoginRequiredMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "people.middleware.ClosingMiddleware",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{name}"} | options
    for name, options in [
        (
            "UserAttributeSimilarityValidator",
            {"OPTIONS": {"user_attributes": ["email", "name"]}},
        ),
        ("MinimumLengthValidator", {"OPTIONS": {"min_length": 10}}),
        ("CommonPasswordValidator", {}),
        ("NumericPasswordValidator", {}),
    ]
]
CSRF_FAILURE_VIEW = "config.out_of_date.out_of_date"
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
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
                "spending.context.waiting_for_me",
                "config.pages.about_the_site",
            ]
        },
    }
]

# One database, two database users. The website uses "default", which
# can add history but never change it. "owner" owns the tables and is
# only for migrations and clean-up commands.
DATABASES = {
    "default": env.db("DATABASE_URL"),
    "owner": env.db("OWNER_DATABASE_URL", default=env("DATABASE_URL")),
}
# Reuse connections on a live server, after checking they still work.
# Neon closes them when it goes to sleep.
DATABASES["default"]["CONN_MAX_AGE"] = env.int(
    "DATABASE_KEEP_SECONDS", default=0
)
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True
# In tests, the owner creates the database and "default" joins it.
# Two test runs at the same time need different names.
DATABASES["default"]["TEST"] = {"MIRROR": "owner"}
DATABASES["owner"]["TEST"] = {
    "NAME": env("TEST_DATABASE", default="test_nodslip"),
    "DEPENDENCIES": [],
}

# Email goes through Brevo when both values are there. Without them the
# site works as before, and says that it cannot send email.
SITE_URL = env(
    "SITE_URL", default=f"https://{host}" if host else "http://localhost:8080"
)
BREVO_API_KEY = env("BREVO_API_KEY", default="")
MAIL_FROM = env("EMAIL_FROM", default="")
# For development: shows each email in the server's own window.
MAIL_TO_SCREEN = DEBUG and env.bool("MAIL_TO_SCREEN", default=False)
MAIL_ON = MAIL_TO_SCREEN or bool(BREVO_API_KEY and MAIL_FROM)
MAIL_IN_BACKGROUND = True
MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.console.EmailBackend",
    }
    if MAIL_TO_SCREEN
    else {"BACKEND": "mail.brevo.Brevo", "OPTIONS": {"key": BREVO_API_KEY}}
}
# Shown on the privacy page.
CONTACT_EMAIL = env("CONTACT_EMAIL", default="")

AUTH_USER_MODEL = "people.Person"
AUTHENTICATION_BACKENDS = ["people.backend.PersonBackend"]
PASSWORD_RESET_TIMEOUT = 60 * 60 * 24  # A link works for one day.
LOGIN_URL = "sign-in"
LOGIN_REDIRECT_URL = "requests"
LOGOUT_REDIRECT_URL = LOGIN_URL

LANGUAGE_CODE = "en-gb"
TIME_ZONE = "Africa/Accra"
USE_TZ = True
STATIC_URL = "static/"
# Receipts are kept in the database. Without this, the test server
# looks for a file at every address.
MEDIA_URL = "media/"
FILE_UPLOAD_HANDLERS = ["config.uploads.SmallFiles"]
DATA_UPLOAD_MAX_NUMBER_FILES = 2
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
if not DEBUG:
    # Each file gets a name made from its contents, so browsers can
    # keep it for a year and still notice a change.
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {
            "BACKEND": (
                "whitenoise.storage.CompressedManifestStaticFilesStorage"
            )
        },
    }

# The browser runs only our own scripts and talks only to our own
# server.
SECURE_CSP = {
    "default-src": [CSP.SELF],
    "object-src": [CSP.NONE],
    "base-uri": [CSP.NONE],
    "form-action": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
}

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
if not DEBUG:
    SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=True)
    if env.bool("BEHIND_PROXY", default=False):
        SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
