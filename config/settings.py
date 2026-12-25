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

# The public demo: a private copy for each visitor and no passwords.
DEMO = env.bool("DEMO", default=False)
DEMO_COPIES = env.int("DEMO_COPIES", default=30)
# How many of those are made in advance, for the next visitors.
DEMO_READY = env.int("DEMO_READY", default=2)
# The header in which the host puts a visitor's address. Leave it empty
# unless the host always sets it, because visitors can invent headers.
VISITOR_ADDRESS_HEADER = env("VISITOR_ADDRESS_HEADER", default="")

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
    "demo",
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
    "demo.middleware.DemoMiddleware",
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
                "demo.context.demo_bar",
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

AUTH_USER_MODEL = "people.Person"
AUTHENTICATION_BACKENDS = ["people.backend.PersonBackend"]
PASSWORD_RESET_TIMEOUT = 60 * 60 * 24  # A link works for one day.
LOGIN_URL = "demo" if DEMO else "sign-in"
LOGIN_REDIRECT_URL = "requests"
LOGOUT_REDIRECT_URL = LOGIN_URL

LANGUAGE_CODE = "en-gb"
TIME_ZONE = "Africa/Accra"
USE_TZ = True
STATIC_URL = "static/"
# Nothing is uploaded yet. Without this, the test server looks for a
# file at every address.
MEDIA_URL = "media/"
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
