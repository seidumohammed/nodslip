"""Run the site with live settings, on http://localhost:8082.

    python scripts/live_check.py

It goes through the same steps as the live server, with a database of
its own, nodslip_live. Gunicorn does not run on Windows, so Django's
built-in server takes its place.
"""

import os
import subprocess  # noqa: S404
import sys
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from scripts.start import prepare  # noqa: E402

SERVER = os.environ.get(
    "LIVE_CHECK_SERVER", "postgres://nodslip:dev_nodslip@127.0.0.1:5441/"
)
with psycopg.connect(f"{SERVER}postgres", autocommit=True) as connection:
    if not connection.execute(
        "SELECT 1 FROM pg_database WHERE datname = 'nodslip_live'"
    ).fetchone():
        connection.execute("CREATE DATABASE nodslip_live")

known = prepare(
    dict(os.environ)
    | {
        "DEBUG": "false",
        "DEMO": "true",
        "SECRET_KEY": "local-check-only-" * 4,
        "ALLOWED_HOSTS": "localhost",
        # Set here so that .env cannot supply another one.
        "OWNER_DATABASE_URL": f"{SERVER}nodslip_live",
        "WEBSITE_DATABASE_PASSWORD": "dev_nodslip_app",
        "SECURE_SSL_REDIRECT": "false",
    }
)
# On this computer .env has an owner's address. A live server has none.
known["OWNER_DATABASE_URL"] = known["DATABASE_URL"]
manage = [sys.executable, "-B", "manage.py"]
subprocess.run(  # noqa: S603
    [*manage, "collectstatic", "--noinput", "-v0"], env=known, check=True
)
subprocess.run(  # noqa: S603
    [*manage, "runserver", "--noreload", "127.0.0.1:8082"], env=known
)
