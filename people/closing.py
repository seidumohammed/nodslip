"""Closing a company and deleting everything it has.

Deleting also removes the approval history, so one administrator must
not be able to do it quietly. Everyone sees that the company will
close, and other senior people have two weeks to stop it. A trigger
in the database holds the website to the same two weeks. Someone who
is alone in a company may close it at once.
"""

from datetime import timedelta

from django.contrib.sessions.backends.db import SessionStore
from django.core.cache import cache
from django.db import connection, transaction
from django.db.models.functions import Now

from history.services import record_about_company

from .models import Company, Person, RoleHolder
from .services import PeopleError, lock_company, start, start_as_admin

NOTICE = timedelta(days=14)
LOOK_EVERY = 10 * 60  # Seconds.


@transaction.atomic
def close(actor):
    """Returns the company with the moment it will be deleted."""
    admin = start_as_admin(actor)
    company = Company.objects.get(pk=admin.company_id)
    if company.closes_at:
        return company  # The button was pressed twice.
    alone = Person.objects.filter(company=company).count() == 1
    # The database's own clock, because its trigger compares with it.
    Company.objects.filter(pk=company.pk).update(
        closes_at=Now() if alone else Now() + NOTICE
    )
    company.refresh_from_db()
    record_about_company(
        admin, "closing", {"closes_at": company.closes_at.isoformat()}
    )
    return company


def may_stop(person):
    """Administrators, and everyone who holds a company role."""
    return (
        person.is_admin
        or RoleHolder.objects.filter(
            company_id=person.company_id, person=person
        ).exists()
    )


@transaction.atomic
def keep(actor):
    person = start(actor)
    if not may_stop(person):
        raise PeopleError("Ask an administrator to stop this.")
    company = lock_company(person.company_id)
    if company.closes_at is None:
        return
    company.closes_at = None
    company.save(update_fields=["closes_at"])
    record_about_company(person, "not closing", {})


def remove_closed():
    """Delete companies whose time has come. Returns how many."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT remove_closed_companies()")
        return cursor.fetchone()[0]


def remove_closed_sometimes():
    """Also forgets sessions that have ended."""
    if cache.add("closed-companies", True, LOOK_EVERY):
        remove_closed()
        SessionStore.clear_expired()
