"""Changes to people: deputies, leavers and who holds which post.

An administrator looks after posts but can never give one to
themselves, so the job gives no power to approve. Every change locks
the company first. Decisions do the same, so a decision comes clearly
before or clearly after someone leaves.
"""

from datetime import timedelta

from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from history.models import ChainHead
from history.services import record_about_company

from .models import (
    COMPANY_ROLES,
    Company,
    Department,
    Deputy,
    Person,
    Role,
    RoleHolder,
)

LONGEST_ABSENCE = 90  # Days.


class PeopleError(Exception):
    """A change that is not allowed. The message is shown to people."""


@transaction.atomic
def create_company(name):
    company = Company.objects.create(name=name)
    ChainHead.objects.create(company=company)
    return company


class EmailTakenError(Exception):
    """Someone already signs in with this email."""


def start_company(name, department, email, password, person, job_title):
    """A new company and its first administrator, or nothing at all.

    It starts without rules, so nothing can be sent for approval yet.
    The database allows each email once, so two presses of the button
    at the same moment cannot make two companies.
    """
    try:
        with transaction.atomic():
            company = create_company(name)
            founder = Person.objects.create_user(
                email,
                password,
                company=company,
                department=Department.objects.create(
                    company=company, name=department
                ),
                name=person,
                job_title=job_title,
                is_admin=True,
            )
            record_about_company(founder, "company created", {"name": name})
    except IntegrityError as error:
        if Person.objects.filter(email=email.strip().lower()).exists():
            raise EmailTakenError from error
        raise
    return founder


def lock_company(company_id):
    return Company.objects.select_for_update(no_key=True).get(pk=company_id)


def hold_company(company_id):
    """Keep the company as it is until this transaction ends.

    Many decisions can hold it together. Someone who wants to change
    it, with `lock_company`, waits until all of them have finished.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT 1 FROM people_company WHERE id = %s FOR SHARE",
            [company_id],
        )


def _fresh(actor, person):
    """Read someone again after the lock. They may have just left."""
    return Person.objects.filter(
        pk=person.pk, company_id=actor.company_id, is_active=True
    ).first()


def _start(actor):
    lock_company(actor.company_id)
    fresh = _fresh(actor, actor)
    if fresh is None:
        raise PeopleError("Your account is switched off.")
    return fresh


def _start_as_admin(actor):
    admin = _start(actor)
    if not admin.is_admin:
        raise PeopleError("Only an administrator can do this.")
    return admin


@transaction.atomic
def name_deputy(actor, person, deputy, starts_on, ends_on, at=None):
    """People name their own deputy.

    An administrator can do it too, for someone who is suddenly ill,
    but cannot name themselves.
    """
    now = at or timezone.now()
    actor = _start(actor)
    if actor.pk != person.pk:
        if not actor.is_admin:
            raise PeopleError("You can only name a deputy for yourself.")
        if deputy.pk == actor.pk:
            raise PeopleError("You cannot give yourself power to approve.")
    if _fresh(actor, person) is None or _fresh(actor, deputy) is None:
        raise PeopleError("Choose someone who still works here.")
    if deputy.pk == person.pk:
        raise PeopleError("Choose someone else as the deputy.")
    if starts_on < timezone.localdate(now):
        raise PeopleError("The first day cannot be in the past.")
    if ends_on < starts_on:
        raise PeopleError("The last day is before the first day.")
    if ends_on - starts_on >= timedelta(days=LONGEST_ABSENCE):
        raise PeopleError(f"Choose {LONGEST_ABSENCE} days or fewer.")
    same_time = person.deputies.filter(
        cancelled_at__isnull=True,
        starts_on__lte=ends_on,
        ends_on__gte=starts_on,
    ).first()
    if same_time:
        if (same_time.deputy_id, same_time.starts_on, same_time.ends_on) == (
            deputy.pk,
            starts_on,
            ends_on,
        ):
            return same_time  # The button was pressed twice.
        raise PeopleError("There is already a deputy on some of those days.")
    period = Deputy.objects.create(
        company_id=actor.company_id,
        person=person,
        deputy=deputy,
        starts_on=starts_on,
        ends_on=ends_on,
    )
    record_about_company(actor, "deputy named", deputy_facts(period), now)
    return period


def deputy_facts(period):
    return {
        "period": period.pk,
        "person": period.person_id,
        "deputy": period.deputy_id,
        "starts_on": period.starts_on.isoformat(),
        "ends_on": period.ends_on.isoformat(),
    }


@transaction.atomic
def cancel_deputy(actor, period, at=None):
    now = at or timezone.now()
    actor = _start(actor)
    period = Deputy.objects.get(pk=period.pk, company_id=actor.company_id)
    if period.person_id != actor.pk and not actor.is_admin:
        raise PeopleError("You can only change your own deputy.")
    if period.cancelled_at:
        return period
    period.cancelled_at = now
    period.save()
    record_about_company(actor, "deputy cancelled", {"period": period.pk}, now)
    return period


def posts_of(company_id):
    """Every post and who holds it: company roles, heads, managers.

    A post is a short text such as "role:it_lead" or "head:3".
    """
    holders = dict(
        RoleHolder.objects.filter(company_id=company_id).values_list(
            "role", "person_id"
        )
    )
    posts = [
        (f"role:{role}", role.label, holders.get(role))
        for role in COMPANY_ROLES
    ]
    posts += [
        (f"head:{pk}", f"Head of {name}", head)
        for pk, name, head in Department.objects.filter(company_id=company_id)
        .order_by("name")
        .values_list("pk", "name", "head_id")
    ]
    posts += [
        (f"manager:{pk}", f"Manager of {name}", manager)
        for pk, name, manager in Person.objects.filter(
            company_id=company_id, is_active=True, manager__isnull=False
        )
        .order_by("name")
        .values_list("pk", "name", "manager_id")
    ]
    return posts


@transaction.atomic
def appoint(actor, post, person, at=None):
    """Give a post to someone. Waiting requests follow at once."""
    admin = _start_as_admin(actor)
    if person.pk == admin.pk:
        raise PeopleError("You cannot give yourself power to approve.")
    if _fresh(admin, person) is None:
        raise PeopleError("Choose someone who still works here.")
    held = {key: holder for key, _, holder in posts_of(admin.company_id)}
    if post not in held:
        raise PeopleError("There is no such post.")
    if held[post] == person.pk:
        return
    _give(admin.company_id, post, person)
    record_about_company(
        admin, "appointed", {"post": post, "person": person.pk}, at
    )


def _give(company_id, post, person):
    kind, _, key = post.partition(":")
    if kind == "role":
        RoleHolder.objects.update_or_create(
            company_id=company_id,
            role=Role(key),
            defaults={"person": person},
        )
    elif kind == "head":
        Department.objects.filter(pk=key).update(head=person)
    else:
        if int(key) in _chain_above(person):
            raise PeopleError(
                f"{person.name} works for them, so cannot be their manager."
            )
        Person.objects.filter(pk=key).update(manager=person)


def _chain_above(person):
    """This person, their manager, and so on to the top."""
    managers = dict(
        Person.objects.filter(company_id=person.company_id).values_list(
            "pk", "manager_id"
        )
    )
    chain = []
    current = person.pk
    while current and current not in chain:
        chain.append(current)
        current = managers.get(current)
    return chain


@transaction.atomic
def leave(actor, person, successor=None, at=None):
    """Switch off someone who left, and hand over all their posts.

    Without a successor the posts stay empty. Requests that need them
    are then shown as stuck, and are never skipped.
    """
    admin = _start_as_admin(actor)
    if person.pk == admin.pk:
        raise PeopleError("Ask another administrator to do this for you.")
    leaver = _fresh(admin, person)
    if leaver is None:
        return
    if successor:
        if successor.pk == admin.pk:
            raise PeopleError("You cannot give yourself power to approve.")
        if successor.pk == leaver.pk or _fresh(admin, successor) is None:
            raise PeopleError("Choose someone who still works here.")
        if leaver.pk in _chain_above(successor):
            # They worked for the leaver, so they take that place.
            Person.objects.filter(pk=successor.pk).update(
                manager=leaver.manager_id
            )
        Person.objects.filter(manager=leaver).exclude(pk=successor.pk).update(
            manager=successor
        )
        Department.objects.filter(head=leaver).update(head=successor)
        RoleHolder.objects.filter(person=leaver).update(person=successor)
    leaver.is_active = False
    leaver.save()
    record_about_company(
        admin,
        "left",
        {"person": leaver.pk, "successor": successor and successor.pk},
        at,
    )
