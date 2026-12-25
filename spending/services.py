"""Every change to a request happens here, or in purchases.py.

Each function checks the person, locks the request, saves the change
and writes the history, in one transaction. Locks are always taken in
the same order: request, company, budget, history.
"""

from django.db import transaction
from django.utils import timezone

from history.services import record
from mail import news
from people.directory import Directory
from people.models import Role
from people.services import hold_company, lock_company, start_as_admin
from rules.services import current_rules

from .budgets import lock_room, room_for
from .models import (
    Answer,
    Capacity,
    Decision,
    Question,
    SpendRequest,
    Step,
    Supplier,
)
from .routes import (
    actor_for,
    needs_second,
    next_step,
    open_question,
    over_budget_step,
    plan,
    purchase_facts,
    purchase_of,
    route_of,
    second_step,
)

Status = SpendRequest.Status
CONTENTS = [
    "title",
    "reason",
    "supplier",
    "category",
    "amount_pesewas",
    "needed_on",
]


class RequestError(Exception):
    """A change that is not allowed. The message is shown to people."""


def lock_request(request):
    return SpendRequest.objects.select_for_update(no_key=True).get(
        pk=request.pk
    )


def supplier_named(company, name):
    """Find a supplier whatever its capitals, or add a new one."""
    name = " ".join(name.split())
    found = Supplier.objects.filter(company=company, name__iexact=name)
    return found.first() or _add_supplier(company, name, found)


def _add_supplier(company, name, found):
    Supplier.objects.bulk_create(
        [Supplier(company=company, name=name)], ignore_conflicts=True
    )
    return found.get()


@transaction.atomic
def save_draft(person, key, contents, at=None):
    """Create a draft, or change it. Drafts are private to the writer.

    Drafts have no history. It starts when the request is sent, with a
    full copy of what was asked.
    """
    now = at or timezone.now()
    SpendRequest.objects.bulk_create(
        [
            SpendRequest(
                pk=key,
                company_id=person.company_id,
                requester=person,
                department_id=person.department_id,
                title=contents["title"],
                created_at=now,
            )
        ],
        ignore_conflicts=True,
    )
    request = (
        SpendRequest.objects.select_for_update(no_key=True)
        .filter(pk=key, requester=person)
        .first()
    )
    if request is None:
        raise RequestError("This draft could not be saved.")
    if request.status != Status.DRAFT:
        raise RequestError("This request was already sent.")
    for name in CONTENTS:
        setattr(request, name, contents[name])
    request.department_id = person.department_id
    request.save()
    return request


@transaction.atomic
def delete_draft(person, request):
    request = lock_request(request)
    if request.requester_id != person.pk or request.status != Status.DRAFT:
        raise RequestError("Only your own drafts can be deleted.")
    request.delete()


@transaction.atomic
def send(person, request, at=None):
    request = lock_request(request)
    if request.requester_id != person.pk:
        raise RequestError("Only the person asking can send this.")
    if request.status == Status.WAITING:
        return request  # The button was pressed twice.
    if request.status != Status.DRAFT:
        raise RequestError("This request was already sent.")
    now = at or timezone.now()
    check_contents(request, now)
    company = lock_company(request.company_id)
    company.last_request_number += 1
    company.save(update_fields=["last_request_number"])
    request.number = company.last_request_number
    request.status = Status.WAITING
    request.sent_at = now
    _save_as_asked(request, person, "sent", now)
    return request


@transaction.atomic
def change(person, request, contents, revision, at=None):
    """Change a request that is still waiting.

    It becomes a new revision under the current rules. Everyone is
    asked again, because they agreed to something else.
    """
    request = lock_request(request)
    if request.requester_id != person.pk:
        raise RequestError("Only the person asking can change this.")
    if request.status != Status.WAITING:
        raise RequestError("This request is no longer waiting.")
    same = all(getattr(request, name) == contents[name] for name in CONTENTS)
    if same and request.revision == revision + 1:
        return request  # The button was pressed twice.
    if request.revision != revision:
        raise RequestError(
            "This request was changed in another window. Read it again."
        )
    if same:
        raise RequestError("Nothing is different yet.")
    for name in CONTENTS:
        setattr(request, name, contents[name])
    now = at or timezone.now()
    check_contents(request, now)
    lock_company(request.company_id)
    request.revision += 1
    _save_as_asked(request, person, "changed", now)
    return request


@transaction.atomic
def move(actor, request, version, why, at=None):
    """Put a waiting request under the current rules, on purpose.

    Only the rules change. What was asked, and the facts the rules look
    at, stay as they were. Everyone is asked again, because the earlier
    answers belong to another route.
    """
    request = lock_request(request)
    now = at or timezone.now()
    why = why.strip()
    admin = start_as_admin(actor)
    if request.company_id != admin.company_id:
        raise RequestError("There is no such request.")
    if not why:
        raise RequestError("Give a reason, so people know why.")
    if request.status != Status.WAITING:
        raise RequestError("This request is no longer waiting.")
    rule_set = current_rules(request.company_id)
    if rule_set.version != version:
        raise RequestError("Newer rules were published. Look again first.")
    if request.rule_set_id == rule_set.pk:
        return request  # Moved already, or changed by the requester.
    request.revision += 1
    _save_with_route(
        request, admin, "moved", now, purchase_of(request), why=why
    )
    news.tell_moved(request, why, now)
    return request


def check_contents(request, now):
    if any(getattr(request, name) in (None, "") for name in CONTENTS):
        raise RequestError("Fill in every field before sending.")
    if request.needed_on < timezone.localdate(now):
        raise RequestError(
            "The date it is needed has passed. Choose a later one."
        )


def _save_as_asked(request, person, action, now):
    """The company must be locked already.

    Otherwise two halves of one purchase, sent together, could miss
    each other.
    """
    request.requester = person
    request.department = person.department
    purchase = purchase_facts(
        person,
        request.supplier,
        request.category,
        request.amount_pesewas,
        now,
        itself=request.pk,
    )
    _save_with_route(request, person, action, now, purchase)


def _save_with_route(request, actor, action, now, purchase, **more):
    """Work out the route, then save everything with its history."""
    rule_set = current_rules(request.company_id)
    if rule_set is None:
        raise RequestError("Your company has no approval rules yet.")
    directory = Directory(request.company_id, now)
    room = room_for(request.department, request.needed_on, now)
    route = plan(
        rule_set,
        purchase,
        directory.people[request.requester_id],
        directory,
        room,
        request.amount_pesewas,
    )
    check_route(route)
    request.rule_set = rule_set
    request.counted_pesewas = purchase.counted
    request.new_supplier = purchase.new_supplier
    request.save()
    for step in route:
        save_step(request, step, now)
    record(
        request,
        actor,
        action,
        facts(request)
        | {
            "asked": route[0].person.pk,
            "route": [[step.role, step.reasons] for step in route],
        }
        | more,
        now,
    )
    news.tell_next(request, now)


def check_route(route):
    """Refuse to send something that nobody could finish."""
    if not route:
        raise RequestError("No rule says who should agree to this.")
    for step in route:
        if step.person is None:
            role = Role(step.role).in_words
            raise RequestError(
                f"Nobody can answer as {role} at the moment, so this cannot"
                " be sent."
            )


def save_step(request, step, now):
    step.saved = Step.objects.create(
        request=request,
        revision=request.revision,
        position=step.position,
        role=step.role,
        reasons=step.reasons,
        created_at=now,
    )


def facts(request):
    """What was asked for, in a form that history can keep."""
    return {
        "number": request.number,
        "revision": request.revision,
        "requester": request.requester_id,
        "department": request.department_id,
        "title": request.title,
        "reason": request.reason,
        "supplier": request.supplier_id,
        "category": request.category,
        "amount_pesewas": request.amount_pesewas,
        "needed_on": request.needed_on.isoformat(),
        "rules": request.rule_set.version,
        "counted_pesewas": request.counted_pesewas,
        "new_supplier": request.new_supplier,
    }


@transaction.atomic
def withdraw(person, request, at=None):
    request = lock_request(request)
    if request.requester_id != person.pk:
        raise RequestError("Only the person asking can withdraw this.")
    if request.status == Status.WITHDRAWN:
        return request
    if request.status not in (Status.WAITING, Status.APPROVED):
        raise RequestError("This request is no longer waiting.")
    request.status = Status.WITHDRAWN
    request.approved_at = None  # Gives the money back at once.
    request.save()
    record(request, person, "withdrawn", at=at)
    return request


@transaction.atomic
def decide(person, request, outcome, reason="", step=1, revision=1, at=None):
    """Say yes or no to the step and revision the person was shown.

    Someone who holds several steps answers for all of them at once.
    """
    request = lock_request(request)
    reason = reason.strip()
    if request.requester_id == person.pk:
        raise RequestError("You cannot decide your own request.")
    now = at or timezone.now()
    current, actor, route = _turn(
        person, request, revision, step, outcome, now
    )
    if current is None:
        return request  # The button was pressed twice.
    if outcome == Decision.Outcome.REFUSED and not reason:
        raise RequestError("Give a reason, so they know what to change.")
    for_someone = actor.capacity != Capacity.HOLDER
    if outcome == Decision.Outcome.REFUSED:
        answered = [current]
    else:
        answered = steps_answered(route, actor)
    for mine in answered:
        mine.decision = Decision.objects.create(
            request=request,
            step=mine.saved,
            requester_id=request.requester_id,
            decided_by=person,
            on_behalf_of=actor.holder if for_someone else None,
            capacity=actor.capacity,
            revision=revision,
            outcome=outcome,
            reason=reason,
            created_at=now,
        )
        mine.person = person
    finished = outcome == Decision.Outcome.REFUSED
    added = over_by = None
    if not finished and next_step(route) is None:
        added, over_by = extra_step(request, route, answered, now)
        finished = added is None
    if finished:
        request.status = outcome
        if outcome == Decision.Outcome.APPROVED:
            request.approved_at = now
        request.save()
    request.added = added
    record(
        request,
        person,
        outcome,
        {
            "revision": revision,
            "steps": [mine.position for mine in answered],
            "reason": reason,
            "final": finished,
            "for": actor.holder.pk if for_someone else None,
            "as": actor.capacity,
            "added": added and [added.role, added.reasons],
            "over_by": over_by or None,
        },
        now,
    )
    if finished:
        news.tell_decided(request, outcome, reason, now)
    else:
        news.tell_next(request, now)
    return request


def _turn(person, request, revision, step, outcome, now):
    """Check that it is this person's turn. Returns their step.

    The company is held still, so nobody can leave, or stop being a
    deputy, halfway through a decision. Other decisions can go on.
    """
    if request.status == Status.WAITING and request.revision != revision:
        raise RequestError(
            "This request changed after you opened it. Read it again."
        )
    earlier = request.decisions.filter(
        step__revision=revision, step__position=step
    ).first()
    if earlier:
        if (earlier.decided_by_id, earlier.outcome) == (person.pk, outcome):
            return None, None, []
        raise RequestError("Someone has already answered this step.")
    if request.status != Status.WAITING:
        raise RequestError("This request is no longer waiting.")
    hold_company(request.company_id)
    route = route_of(request, Directory(request.company_id, now))
    current = next_step(route)
    actor = actor_for(person, current)
    if actor is None or current.position != step:
        raise RequestError("This request is not waiting for you.")
    return current, actor, route


@transaction.atomic
def ask(person, request, text, revision=1, at=None):
    """Ask the requester something before deciding."""
    request = lock_request(request)
    text = text.strip()
    if request.requester_id == person.pk:
        raise RequestError("You cannot decide your own request.")
    if request.status != Status.WAITING:
        raise RequestError("This request is no longer waiting.")
    if request.revision != revision:
        raise RequestError(
            "This request changed after you opened it. Read it again."
        )
    if not text:
        raise RequestError("Write your question first.")
    now = at or timezone.now()
    hold_company(request.company_id)
    route = route_of(request, Directory(request.company_id, now))
    if actor_for(person, next_step(route)) is None:
        raise RequestError("This request is not waiting for you.")
    waiting = open_question(request)
    if waiting:
        if (waiting.asked_by_id, waiting.text) == (person.pk, text):
            return waiting  # The button was pressed twice.
        raise RequestError("Another question is still waiting for a reply.")
    question = Question.objects.create(
        request=request,
        revision=revision,
        asked_by=person,
        text=text,
        created_at=now,
    )
    details = {"question": question.pk, "text": text, "revision": revision}
    record(request, person, "asked", details, now)
    news.tell_question(request, question, now)
    return question


@transaction.atomic
def reply(person, request, question, text, at=None):
    """Answer a question. `question` is its number."""
    request = lock_request(request)
    text = text.strip()
    if request.requester_id != person.pk:
        raise RequestError("Only the person asking can reply.")
    asked = request.questions.filter(pk=question).first()
    if asked is None:
        raise RequestError("There is no such question.")
    if hasattr(asked, "answer"):
        if asked.answer.text == text:
            return request  # The button was pressed twice.
        raise RequestError("You have already replied to this question.")
    if request.status != Status.WAITING or asked.revision != request.revision:
        raise RequestError("This question no longer needs a reply.")
    if not text:
        raise RequestError("Write your reply first.")
    now = at or timezone.now()
    Answer.objects.create(question=asked, text=text, created_at=now)
    details = {"question": asked.pk, "text": text}
    record(request, person, "replied", details, now)
    news.tell_reply(request, asked, now)
    return request


def steps_answered(route, actor):
    """Every open step this yes is for.

    Someone who holds several steps answers once for all of them. A
    deputy answers for one person. The over-budget step is only
    included when nobody else is left to ask, because by then the
    answer is about money that is really about to be promised.
    """
    waiting = [step for step in route if not step.decision]
    mine = [
        step
        for step in waiting
        if step.person and step.person.pk == actor.holder.pk
    ]
    others = [step for step in waiting if step not in mine]
    if others:
        return [step for step in mine if step.role != Role.OVER_BUDGET]
    return mine


def extra_step(request, route, answered, now):
    """Everyone has said yes. Find out whether that is enough.

    Returns the step that is still needed, or None, and how far over
    budget the request goes. From here until the end of the
    transaction nobody else can use this budget.
    """
    limit = request.rule_set.two_people_above
    # Two people were planned, but one changed job and held every role.
    if needs_second(route, request.counted_pesewas, limit):
        step = second_step(route, limit)
        save_step(request, step, now)
        return step, None
    room = lock_room(request.department, request.needed_on, now)
    over_by = room.over_by(request.amount_pesewas)
    if not over_by:
        return None, 0
    asked = [step for step in route if step.role == Role.OVER_BUDGET]
    if any(step.decision.reason for step in asked):
        return None, over_by
    if any(step in answered for step in asked):
        raise RequestError("Give a reason for going over the budget.")
    step = over_budget_step(route, room)
    save_step(request, step, now)
    return step, None
