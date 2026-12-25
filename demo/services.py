"""Private copies of the sample company, one for each visitor.

The website can start a copy and ask the database to delete the ones
that have ended. It has no right to delete anything else in them.
"""

from datetime import timedelta
from threading import BoundedSemaphore

from django.conf import settings
from django.contrib.auth import login
from django.contrib.sessions.backends.db import SessionStore
from django.core.cache import cache
from django.db import connection, transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from people.models import Person
from people.services import create_company

from .models import Demo
from .sample import COMPANY, fill

LASTS = timedelta(hours=2)
SHARED_LASTS = timedelta(hours=24)
READY_LASTS = timedelta(hours=6)  # Older copies would show old dates.
CLEAN_UP_EVERY = 10 * 60  # Seconds.
FIRST_PERSON = "Ama Owusu"
COPIES_PER_HOUR = 5  # For one address, where the host reports it.
CHANGES_PER_COPY = 300
START_LOCK = 5_608_001  # Any number that nothing else locks.

# Building a copy is the heaviest thing the site does. Two at once
# leaves room for everyone else's pages.
builders = BoundedSemaphore(2)
WAIT_TO_BUILD = 20  # Seconds.


class NoRoomError(Exception):
    """No private copy can be started now."""


def reserve(view_only, lasts, waiting=False):
    """Take a place. Finished before the slow part begins.

    The lock is held while counting, so two visitors cannot both take
    the last place.
    """
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [START_LOCK])
        now = timezone.now()
        private = Demo.objects.filter(view_only=False, ends_at__gt=now)
        if not view_only and private.count() >= settings.DEMO_COPIES:
            raise NoRoomError
        return Demo.objects.create(
            company=create_company(COMPANY),
            started_at=now,
            ends_at=now + lasts,
            view_only=view_only,
            waiting=waiting,
        )


def start(view_only=False, waiting=False):
    """A new copy, filled with people and requests.

    If filling it fails, the empty copy is cleaned up a little later.
    """
    if not builders.acquire(timeout=WAIT_TO_BUILD):
        raise NoRoomError
    try:
        lasts = LASTS
        if view_only:
            lasts = SHARED_LASTS
        elif waiting:
            lasts = READY_LASTS
        demo = reserve(view_only, lasts, waiting)
        fill(demo.company, tag=f".{demo.pk}")
        return demo
    finally:
        builders.release()


def shared():
    """The view-only copy, or a new one when it gets old."""
    people = Person.objects.filter(company_id=OuterRef("pk"))
    ready = Demo.objects.filter(
        Exists(people), view_only=True, ends_at__gt=timezone.now() + LASTS
    )
    return ready.order_by("-ends_at").first() or start(view_only=True)


def visitor_address(request):
    """The visitor's address, if the host is known to report it."""
    header = settings.VISITOR_ADDRESS_HEADER
    return request.headers.get(header, "") if header else ""


def too_many_from(address):
    """Count one more copy for this address. Kept in memory only."""
    if not address:
        return False
    key = f"copies:{address}"
    cache.add(key, 0, 60 * 60)
    return cache.incr(key) > COPIES_PER_HOUR


def changes_left(demo):
    """Count one more change, and say whether it is allowed."""
    key = f"changes:{demo.pk}"
    cache.add(key, 0, LASTS.total_seconds())
    return cache.incr(key) <= CHANGES_PER_COPY


def enter(request, person):
    """Continue as this person.

    The session outlives the copy, so a late visitor can be told what
    happened.
    """
    login(request, person)
    request.session["demo"] = True
    request.session.set_expiry(SHARED_LASTS)


def clean_up():
    """Delete copies that have ended. Returns how many."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT remove_ended_demos()")
        removed = cursor.fetchone()[0]
    SessionStore.clear_expired()
    return removed


def clean_up_sometimes():
    """At most once in ten minutes, however many pages are opened."""
    if cache.add("demo-clean-up", True, CLEAN_UP_EVERY):
        clean_up()
