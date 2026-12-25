"""Who must agree to a request, in what order, and why."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from django.utils import timezone

from people.directory import Directory
from people.models import Person, Role
from rules.matching import Purchase, matching_roles

from .models import Capacity, Decision, SpendRequest
from .money import short
from .workdays import after_working_days

SPLIT_DAYS = 30
LATE_DAYS = 3  # Working days.
Status = SpendRequest.Status
AGREED = [Status.APPROVED, Status.BOUGHT]


@dataclass
class Actor:
    """Someone who may answer a step now, and whose step it is."""

    person: Person
    capacity: str
    holder: Person
    why: str = ""


@dataclass
class RouteStep:
    """One step, with the person who holds it at this moment."""

    position: int
    role: str
    reasons: list = field(default_factory=list)
    person: Person | None = None
    decision: Decision | None = None
    saved: object = None  # The Step row, once the request is sent.
    deputy: Person | None = None  # Stands in for `person` today.
    # Only for the step whose turn it is:
    actors: list = field(default_factory=list)
    late_from: datetime | None = None

    @property
    def label(self):
        return Role(self.role).label

    @property
    def why(self):
        return "; ".join(self.reasons)


def assign(steps, requester, department_id, directory):
    """Work out who holds each step now.

    A finished step keeps the person who decided it, whatever happens
    to the role afterwards.
    """
    for step in steps:
        if step.decision:
            step.person = directory.people[step.decision.decided_by_id]
        elif step.role != Role.SECOND_PERSON:
            step.person = directory.holder(step.role, requester, department_id)
    for step in steps:
        if step.role == Role.SECOND_PERSON and not step.decision:
            others = [
                s.person
                for s in steps
                if s is not step
                and s.person
                and (s.decision or s.role != Role.OVER_BUDGET)
            ]
            step.person = second_person(others, requester, directory)
        if step.person and not step.decision:
            step.deputy = directory.deputy_of(step.person, {requester.pk})
    return steps


def who_may_answer(step, route, requester, directory):
    """The holder, their deputy, and in some cases their manager.

    The manager joins in when the holder is late, or named a deputy
    who cannot act, for example because it is their own request.
    """
    holder = step.person
    if holder is None:
        return []
    avoid = {holder.pk, requester.pk}
    if step.role == Role.SECOND_PERSON:
        # A deputy who already said yes is not a second person.
        avoid |= {s.person.pk for s in route if s.decision}
    actors = [Actor(holder, Capacity.HOLDER, holder)]
    deputy = directory.deputy_of(holder, avoid)
    if deputy:
        why = f"for {holder.name}, who is away"
        actors.append(Actor(deputy, Capacity.DEPUTY, holder, why))
    late = step.late_from and directory.now >= step.late_from
    away = holder.pk in directory.deputies
    if late or (away and not deputy):
        manager = directory.next_up(holder, avoid)
        if manager and (deputy is None or manager.pk != deputy.pk):
            why = f"for {holder.name}, who is away and has no deputy for this"
            if late:
                why = (
                    f"for {holder.name}, who has not answered in"
                    f" {LATE_DAYS} working days"
                )
            actors.append(Actor(manager, Capacity.BACKUP, holder, why))
    return actors


def open_question(request):
    """The question the requester has to answer, if there is one."""
    for question in request.questions.all():
        if question.revision == request.revision and not hasattr(
            question, "answer"
        ):
            return question
    return None


def late_from(request, step, route):
    """When the holder's manager may answer too.

    Counts from the moment it became this step's turn. Time spent
    waiting for the requester to answer a question does not count.
    """
    if open_question(request):
        return None
    moments = [step.saved.created_at]
    moments += [s.decision.created_at for s in route if s.decision]
    moments += [
        question.answer.created_at
        for question in request.questions.all()
        if question.revision == request.revision
    ]
    return after_working_days(max(moments), LATE_DAYS)


def second_person(others, requester, directory):
    if not others:
        return None
    avoid = {person.pk for person in others} | {requester.pk}
    return directory.next_up(others[-1], avoid)


def needs_second(steps, counted, limit):
    """A large request needs two different people."""
    return (
        limit is not None
        and counted > limit
        and all(step.person for step in steps)
        and len({step.person.pk for step in steps}) == 1
    )


def second_step(steps, limit):
    return RouteStep(
        position=len(steps) + 1,
        role=Role.SECOND_PERSON,
        reasons=[f"two people must agree above {short(limit)}"],
    )


def over_budget_step(steps, room):
    return RouteStep(
        position=len(steps) + 1, role=Role.OVER_BUDGET, reasons=[room.why]
    )


def plan(rule_set, purchase, requester, directory, room=None, amount=0):
    """The route a request would have if it were sent now.

    `room` is the budget it would use. It is checked again before any
    money is promised, because others may use it first.
    """
    steps = [
        RouteStep(position, role, reasons)
        for position, (role, reasons) in enumerate(
            matching_roles(rule_set.parsed(), purchase), start=1
        )
    ]
    assign(steps, requester, purchase.department, directory)
    limit = rule_set.two_people_above
    if needs_second(steps, purchase.counted, limit):
        steps.append(second_step(steps, limit))
    if steps and room and room.over_by(amount):
        steps.append(over_budget_step(steps, room))
    return assign(steps, requester, purchase.department, directory)


def purchase_facts(
    requester, supplier, category, amount, now=None, itself=None
):
    """What the rules look at, including recent related requests.

    `itself` is the key of the request being changed, which must not
    be counted a second time.
    """
    now = now or timezone.now()
    earlier = 0
    used = False
    if supplier:
        sent = SpendRequest.objects.filter(supplier=supplier).exclude(
            pk=itself
        )
        used = sent.filter(status__in=AGREED).exists()
        earlier = sum(
            sent.filter(
                requester=requester,
                status__in=[Status.WAITING, *AGREED],
                sent_at__gt=now - timedelta(days=SPLIT_DAYS),
            ).values_list("amount_pesewas", flat=True)
        )
    return Purchase(
        counted=(amount or 0) + earlier,
        category=category,
        department=requester.department_id,
        new_supplier=not used,
    )


def purchase_of(request):
    """What the rules looked at when this was sent or last changed.

    An unknown supplier counts as new, which asks more people.
    """
    return Purchase(
        counted=request.counted_pesewas,
        category=request.category,
        department=request.department_id,
        new_supplier=request.new_supplier is not False,
    )


def route_of(request, directory):
    """The saved route of a request, with who may answer now.

    Reads everything in FOR_ROUTES, which lists should prefetch.
    """
    decisions = {d.step_id: d for d in request.decisions.all()}
    steps = [
        RouteStep(
            position=step.position,
            role=step.role,
            reasons=step.reasons,
            decision=decisions.get(step.pk),
            saved=step,
        )
        for step in request.steps.all()
        if step.revision == request.revision
    ]
    requester = directory.people[request.requester_id]
    assign(steps, requester, request.department_id, directory)
    current = next_step(steps)
    if current and request.status == Status.WAITING:
        current.late_from = late_from(request, current, steps)
        current.actors = who_may_answer(current, steps, requester, directory)
    return steps


FOR_ROUTES = ["steps", "decisions", "questions__answer"]


def next_step(steps):
    return next((step for step in steps if not step.decision), None)


def actor_for(person, step):
    """In what capacity this person may answer, or None."""
    actors = step.actors if step else []
    return next((a for a in actors if a.person.pk == person.pk), None)


def can_see(person, request, steps):
    """The person asking, their manager, and everyone involved."""
    if request.company_id != person.company_id:
        return False
    if request.requester_id == person.pk:
        return True
    if request.status == Status.DRAFT:
        return False
    return (
        request.requester.manager_id == person.pk
        or any(s.person and s.person.pk == person.pk for s in steps)
        or any(actor_for(person, step) for step in steps)
        or any(
            person.pk in (d.decided_by_id, d.on_behalf_of_id)
            for d in request.decisions.all()
        )
        or any(q.asked_by_id == person.pk for q in request.questions.all())
    )


@dataclass
class Board:
    """All of a company's waiting requests, seen by one person."""

    mine: list = field(default_factory=list)
    asked: list = field(default_factory=list)  # Waiting for a reply.
    stuck: list = field(default_factory=list)  # Nobody can answer.


def waiting_steps(company_id):
    """Every waiting request and the step whose turn it is.

    Who may answer is worked out here, not stored, so the whole
    company's waiting requests are read. That is right for hundreds.
    For many thousands, the person would be stored with the step.
    """
    waiting = list(
        SpendRequest.objects.filter(
            company_id=company_id, status=Status.WAITING
        )
        .select_related("supplier", "department", "requester")
        .prefetch_related(*FOR_ROUTES)
        .order_by("sent_at")
    )
    if not waiting:
        return []
    directory = Directory(company_id)
    return [
        (request, next_step(route_of(request, directory)))
        for request in waiting
    ]


def board(person, waiting=None):
    """What needs this person, oldest first."""
    if waiting is None:
        waiting = waiting_steps(person.company_id)
    found = Board()
    for request, step in waiting:
        if step is None or not step.actors:
            request.missing = Role(step.role).in_words if step else ""
            found.stuck.append(request)
            continue
        request.actor = actor_for(person, step)
        if request.actor:
            waits = open_question(request)
            (found.asked if waits else found.mine).append(request)
    return found
