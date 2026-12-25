"""Changes to people: deputies, leavers and who holds which post.

An administrator looks after posts but cannot give one to themselves,
so the job gives no power to approve. The exception is a company that
is still being set up: without approval rules there is nothing to
approve, and a small company may have nobody else. Every change locks
the company first. Decisions do the same, so a decision comes clearly
before or clearly after someone leaves.
"""

from datetime import timedelta

from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from history.models import ChainHead
from history.services import record_about_company
from rules.models import RuleSet

from .models import (
    COMPANY_ROLES,
    Company,
    Department,
    Deputy,
    Invitation,
    Person,
    Role,
    RoleHolder,
)

LONGEST_ABSENCE = 90  # Days.
MOST_DEPARTMENTS = 100
NO_POWER = "You cannot give yourself power to approve."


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


def fresh(actor, person):
    """Read someone again after the lock. They may have just left."""
    return Person.objects.filter(
        pk=person.pk, company_id=actor.company_id, is_active=True
    ).first()


def check_open(company):
    """Nothing new may begin once a company's time has come."""
    if company.closes_at and company.closes_at <= timezone.now():
        raise PeopleError("This company was closed.")


def start(actor):
    check_open(lock_company(actor.company_id))
    found = fresh(actor, actor)
    if found is None:
        raise PeopleError("Your account is switched off.")
    return found


def start_as_admin(actor):
    admin = start(actor)
    if not admin.is_admin:
        raise PeopleError("Only an administrator can do this.")
    return admin


def setting_up(company_id):
    """True until the company publishes its first approval rules."""
    return not RuleSet.objects.filter(company_id=company_id).exists()


def check_colleague(admin, person):
    """Refuse people who left, and an administrator's own name."""
    if person.pk == admin.pk and not setting_up(admin.company_id):
        raise PeopleError(NO_POWER)
    if fresh(admin, person) is None:
        raise PeopleError("Choose someone who still works here.")


def check_department(admin, department):
    if department.company_id != admin.company_id:
        raise PeopleError("There is no such department.")


def _check_name(admin, name, itself=None):
    same = Department.objects.filter(
        company_id=admin.company_id, name__iexact=name
    ).exclude(pk=itself)
    if same.exists():
        raise PeopleError("There is already a department with this name.")


@transaction.atomic
def add_department(actor, name, at=None):
    admin = start_as_admin(actor)
    _check_name(admin, name)
    here = Department.objects.filter(company_id=admin.company_id)
    if here.count() >= MOST_DEPARTMENTS:
        raise PeopleError(f"A company can have {MOST_DEPARTMENTS}.")
    department = Department.objects.create(
        company_id=admin.company_id, name=name
    )
    record_about_company(
        admin,
        "department added",
        {"department": department.pk, "name": name},
        at,
    )
    return department


@transaction.atomic
def rename_department(actor, department, name, at=None):
    admin = start_as_admin(actor)
    check_department(admin, department)
    _check_name(admin, name, itself=department.pk)
    found = Department.objects.get(pk=department.pk)
    if found.name == name:
        return
    details = {"department": found.pk, "from": found.name, "to": name}
    found.name = name
    found.save(update_fields=["name"])
    record_about_company(admin, "department renamed", details, at)


@transaction.atomic
def change_details(actor, person, name, job_title, department, at=None):
    admin = start_as_admin(actor)
    check_department(admin, department)
    found = fresh(admin, person)
    if found is None:
        raise PeopleError("Choose someone who still works here.")
    new = {
        "name": name,
        "job_title": job_title,
        "department_id": department.pk,
    }
    old = {field: getattr(found, field) for field in new}
    if new == old:
        return
    for field, value in new.items():
        setattr(found, field, value)
    found.save(update_fields=list(new))
    record_about_company(
        admin,
        "details changed",
        {"person": found.pk, "from": old, "to": new},
        at,
    )


@transaction.atomic
def set_administrator(actor, person, on, at=None):
    """Nobody changes their own, so there is always one left."""
    now = at or timezone.now()
    admin = start_as_admin(actor)
    if person.pk == admin.pk:
        raise PeopleError("Ask another administrator to do this for you.")
    found = fresh(admin, person)
    if found is None:
        raise PeopleError("Choose someone who still works here.")
    if found.is_admin == on:
        return
    found.is_admin = on
    found.save(update_fields=["is_admin"])
    if not on:
        _stop_invitations(admin, now)
    record_about_company(
        admin, "administrator", {"person": found.pk, "on": on}, now
    )


def _stop_invitations(admin, now):
    """After an administrator goes. They may have kept the links."""
    Invitation.objects.open().filter(company_id=admin.company_id).update(
        cancelled_at=now
    )


@transaction.atomic
def name_deputy(actor, person, deputy, starts_on, ends_on, at=None):
    """People name their own deputy.

    An administrator can do it too, for someone who is suddenly ill,
    but cannot name themselves.
    """
    now = at or timezone.now()
    actor = start(actor)
    if actor.pk != person.pk:
        if not actor.is_admin:
            raise PeopleError("You can only name a deputy for yourself.")
        if deputy.pk == actor.pk:
            raise PeopleError(NO_POWER)
    if fresh(actor, person) is None or fresh(actor, deputy) is None:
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
    actor = start(actor)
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
            company_id=company_id, is_active=True
        )
        .order_by("name")
        .values_list("pk", "name", "manager_id")
    ]
    return posts


@transaction.atomic
def appoint(actor, post, person, at=None):
    """Give a post to someone. Waiting requests follow at once."""
    admin = start_as_admin(actor)
    check_colleague(admin, person)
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
    now = at or timezone.now()
    admin = start_as_admin(actor)
    if person.pk == admin.pk:
        raise PeopleError("Ask another administrator to do this for you.")
    leaver = fresh(admin, person)
    if leaver is None:
        return
    if successor:
        check_colleague(admin, successor)
        if successor.pk == leaver.pk:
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
    if leaver.is_admin:
        _stop_invitations(admin, now)
    leaver.is_active = False
    leaver.save()
    record_about_company(
        admin,
        "left",
        {"person": leaver.pk, "successor": successor and successor.pk},
        now,
    )
