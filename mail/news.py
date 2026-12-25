"""Which emails follow from a change to a request.

Called inside the transaction of the change. Everything here is safe
to do twice, because each email has a key of its own.
"""

from django.conf import settings

from people.directory import Directory
from spending.models import Capacity
from spending.routes import next_step, open_question, route_of

from . import outbox


def add(kind, key, request, person_id, at=None, **details):
    outbox.add(
        kind,
        f"{key}:{person_id}",
        request.company_id,
        at,
        request=request,
        person_id=person_id,
        details=details,
    )


def tell_next(request, now):
    """Everyone who may answer the step whose turn it is."""
    if settings.MAIL_ON:
        directory = Directory(request.company_id, now)
        tell(request, next_step(route_of(request, directory)), now)


def tell(request, step, now):
    if step is None or open_question(request):
        return
    turn = {"revision": request.revision, "step": step.position}
    key = f"{request.pk}:{request.revision}:{step.position}"
    late = step.late_from and now >= step.late_from
    for actor in step.actors:
        add("your_turn", key, request, actor.person.pk, now, **turn)
        if late and actor.capacity != Capacity.BACKUP:
            add("late", key, request, actor.person.pk, now, **turn)


def tell_decided(request, outcome, reason, now):
    add(
        "decided",
        request.pk,
        request,
        request.requester_id,
        now,
        outcome=outcome,
        reason=reason,
    )


def tell_question(request, question, now):
    add(
        "question",
        question.pk,
        request,
        request.requester_id,
        now,
        question=question.pk,
    )


def tell_reply(request, question, now):
    if not settings.MAIL_ON:
        return
    step = next_step(route_of(request, Directory(request.company_id, now)))
    add(
        "replied",
        question.pk,
        request,
        question.asked_by_id,
        now,
        question=question.pk,
        revision=request.revision,
        step=step.position,
    )


def tell_moved(request, why, now):
    """The person asking, and everyone whose answer stopped counting."""
    people = set(
        request.decisions.filter(revision=request.revision - 1).values_list(
            "decided_by", flat=True
        )
    )
    for person in people | {request.requester_id}:
        add(
            "moved",
            f"{request.pk}:{request.revision}",
            request,
            person,
            now,
            revision=request.revision,
            why=why,
        )


def tell_sent_back(request, entry, now):
    add(
        "sent_back",
        entry.pk,
        request,
        request.recorded_by_id,
        now,
        why=entry.details["why"],
    )
