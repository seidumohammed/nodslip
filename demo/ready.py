"""Copies made in advance, so a visitor does not wait for one.

One thread at a time makes them, inside the website's own process. If
the server stops halfway, the unfinished copy is cleaned up later.
"""

import logging
from threading import Condition, Thread

from django.conf import settings
from django.db import close_old_connections, connection
from django.db.models import Exists, OuterRef
from django.utils import timezone

from people.models import Person

from . import services
from .models import Demo

log = logging.getLogger(__name__)
changed = Condition()  # Guards the two values below.
working = False
finished = 0  # Copies made since the server started.


def take():
    """One finished copy that nobody has used, or None."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT take_ready_demo()")
        company = cursor.fetchone()[0]
    return Demo.objects.get(pk=company) if company else None


def take_or_wait():
    """Wait for a copy that is being made. Quicker than a new one."""
    before = finished
    if demo := take():
        return demo
    with changed:
        if not working:
            return None
        changed.wait_for(
            lambda: finished > before or not working,
            timeout=services.WAIT_TO_BUILD,
        )
    return take()


def start_for(address):
    """A private copy if there is room, and the shared one if not."""
    if services.too_many_from(address):
        return services.shared()
    try:
        return take_or_wait() or services.start()
    except services.NoRoomError:
        return services.shared()


def count():
    people = Person.objects.filter(company_id=OuterRef("pk"))
    return Demo.objects.filter(
        Exists(people), waiting=True, ends_at__gt=timezone.now()
    ).count()


def make():
    """Make copies until enough are waiting."""
    global finished, working
    try:
        close_old_connections()
        while count() < settings.DEMO_READY:
            services.start(waiting=True)
            with changed:
                finished += 1
                changed.notify_all()
    except services.NoRoomError:
        pass  # Every place is taken. Tried again with the next visitor.
    except Exception:
        # Visitors still get a copy, only more slowly.
        log.exception("A copy could not be made in advance.")
    finally:
        connection.close()
        with changed:
            working = False
            changed.notify_all()


def refill():
    """Make sure copies are waiting, without keeping anyone waiting."""
    global working
    if not settings.DEMO_READY:
        return
    with changed:
        if working:
            return
        working = True
    Thread(target=make, name="demo-copies", daemon=True).start()
