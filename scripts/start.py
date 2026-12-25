"""Start the live site, on Render or any host that runs containers.

The host needs to know two things: the address of the database, as its
owner (OWNER_DATABASE_URL), and a long random password for the website's
own database user (WEBSITE_DATABASE_PASSWORD). This script creates that
user, updates the tables, and starts the website without the owner's
address, so a fault in the website cannot reveal or use it.
"""

import os
import subprocess  # noqa: S404
import sys
from urllib.parse import quote, urlsplit, urlunsplit

import psycopg
from psycopg import sql

WEBSITE_USER = "nodslip_app"


def direct(address):
    """Neon's address without its connection pool.

    The site keeps a few connections of its own, and updating tables
    needs a real connection.
    """
    return address.replace("-pooler.", ".", 1)


def website_address(owner, password):
    """The same database, signed in as the website's user."""
    parts = urlsplit(owner)
    place = parts.netloc.rpartition("@")[2]
    user = f"{WEBSITE_USER}:{quote(password, safe='')}"
    return urlunsplit(parts._replace(netloc=f"{user}@{place}"))


def can_connect(address):
    try:
        psycopg.connect(address, connect_timeout=30).close()
    except psycopg.OperationalError:
        return False
    return True


def prepare_user(owner, website, password):
    """Create the website's user, or give it the current password.

    On Neon this must be done with SQL. A user made on Neon's own pages
    may write to every table, and could then change the history.
    """
    if can_connect(website):
        return
    with psycopg.connect(owner, connect_timeout=30) as connection:
        found = connection.execute(
            "SELECT 1 FROM pg_roles WHERE rolname = %s", [WEBSITE_USER]
        ).fetchone()
        order = "ALTER ROLE {} " if found else "CREATE ROLE {} "
        connection.execute(
            sql.SQL(order + "LOGIN PASSWORD {}").format(
                sql.Identifier(WEBSITE_USER), sql.Literal(password)
            )
        )


def prepare(environment):
    """Get the database ready. Returns what the website may know."""
    owner = direct(environment["OWNER_DATABASE_URL"])
    password = environment["WEBSITE_DATABASE_PASSWORD"]
    website = website_address(owner, password)
    prepare_user(owner, website, password)

    known = {"DATABASE_KEEP_SECONDS": "60"} | environment
    known["DATABASE_URL"] = website
    manage = [sys.executable, "manage.py"]
    subprocess.run(  # noqa: S603
        [*manage, "migrate", "--database", "owner", "--noinput"],
        env=known | {"OWNER_DATABASE_URL": owner},
        check=True,
    )
    del known["OWNER_DATABASE_URL"], known["WEBSITE_DATABASE_PASSWORD"]
    subprocess.run([*manage, "prepare_live"], env=known, check=True)  # noqa: S603
    return known


def main():
    known = prepare(dict(os.environ))
    # One process, so the limits kept in memory apply to everyone.
    os.execvpe(  # noqa: S606
        "gunicorn",  # noqa: S607
        [
            "gunicorn",
            "config.wsgi",
            f"--bind=0.0.0.0:{known.get('PORT', '10000')}",
            "--workers=1",
            "--threads=8",
            "--timeout=60",
            "--worker-tmp-dir=/dev/shm",  # noqa: S108
            "--access-logfile=-",
        ],
        known,
    )


if __name__ == "__main__":
    main()
