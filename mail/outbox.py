"""The queue of emails, and sending them.

An email is saved in the same transaction as the change it is about,
so there is never one without the other. It is sent afterwards, outside
the transaction, because the email service can be slow or away.

If the site stops between sending and writing that down, the email is
sent a second time. The other choice would be to lose it.
"""

import logging
import threading
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.core.mail import EmailMessage
from django.db import connections, transaction
from django.utils import timezone

from .brevo import RefusedError
from .models import Message

log = logging.getLogger("nodslip.mail")
MINUTE = timedelta(minutes=1)
# How long to wait after each try. A site that stopped halfway leaves
# the email to the next try, so the first wait must outlast a slow one.
WAITS = [MINUTE * 2, MINUTE * 10, MINUTE * 60, MINUTE * 240, MINUTE * 720]
# One company must not use up the emails of all the others. The
# requests themselves still show on the site.
MOST_IN_A_DAY = 200
KEPT = timedelta(days=30)  # Then finished ones are deleted.
LOOK_EVERY = 10 * 60  # Seconds.
busy = threading.Lock()


def add(kind, key, company_id, at=None, **more):
    """Queue one email. Does nothing while the site cannot send."""
    if not settings.MAIL_ON:
        return
    now = at or timezone.now()
    today = Message.objects.filter(
        company_id=company_id, created_at__gt=now - timedelta(days=1)
    )
    if today.count() >= MOST_IN_A_DAY:
        log.warning("Company %s had enough emails today.", company_id)
        return
    Message.objects.bulk_create(
        [
            Message(
                kind=kind,
                key=f"{kind}:{key}",
                company_id=company_id,
                created_at=now,
                next_try_at=now,
                **more,
            )
        ],
        ignore_conflicts=True,
    )
    transaction.on_commit(wake)


def wake(first=None):
    """Send what is waiting, without keeping anyone waiting for it."""
    if first is None and busy.locked():
        return  # Whoever is sending now looks again before stopping.
    if not settings.MAIL_IN_BACKGROUND:
        work(first)
        return
    threading.Thread(target=in_background, args=[first], daemon=True).start()


def in_background(first):
    try:
        work(first)
    except Exception:
        log.exception("The emails were not all sent.")
    finally:
        connections.close_all()


def work(first=None):
    if first:
        with busy:
            first()
    # One at a time in this process. Whoever holds the lock looks again
    # until nothing is left, so an email added meanwhile is not missed.
    while waiting().exists() and busy.acquire(blocking=False):
        try:
            send_waiting()
        finally:
            busy.release()


def waiting():
    return Message.objects.filter(
        sent_at=None, dropped_at=None, next_try_at__lte=timezone.now()
    )


def send_waiting():
    sent = 0
    while message := claim():
        sent += deliver(message)
    return sent


@transaction.atomic
def claim():
    """Take the oldest one. Nobody else gets it for a while."""
    message = (
        waiting()
        .select_for_update(skip_locked=True)
        .order_by("next_try_at", "pk")
        .first()
    )
    if message:
        wait = WAITS[min(message.attempts, len(WAITS) - 1)]
        message.attempts += 1
        message.next_try_at = timezone.now() + wait
        message.save(update_fields=["attempts", "next_try_at"])
    return message


def deliver(message):
    """Write and send one email. True when it was sent."""
    from .letters import write  # It needs the rest of the site.

    try:
        letter = write(message)
        if letter is None:
            finish(message, "dropped_at", "no longer needed")
            return False
        to, subject, text = letter
        EmailMessage(subject, text, settings.MAIL_FROM, [to]).send()
    except RefusedError as error:
        finish(message, "dropped_at", f"refused: {error}")
    except Exception as error:
        # One bad email must not hold up the ones behind it.
        problem = f"{type(error).__name__}: {error}"[:200]
        log.warning("Email %s was not sent. %s", message.pk, problem)
        if message.attempts > len(WAITS):
            finish(message, "dropped_at", problem)
        else:
            message.problem = problem
            message.save(update_fields=["problem"])
    else:
        finish(message, "sent_at")
        return True
    return False


def finish(message, field, problem=""):
    setattr(message, field, timezone.now())
    message.problem = problem
    message.save(update_fields=[field, "problem"])


def look_sometimes():
    """Any visit to the site also sends reminders that are due."""
    if settings.MAIL_ON and cache.add("reminders", True, LOOK_EVERY):
        from .reminders import find_reminders

        wake(find_reminders)


def forget_old():
    old = timezone.now() - KEPT
    Message.objects.filter(sent_at__lt=old).delete()
    Message.objects.filter(dropped_at__lt=old).delete()
