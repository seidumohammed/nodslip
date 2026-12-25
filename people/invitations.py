"""Inviting colleagues with a link that works once.

The link holds a random code and a signature made with the site's
secret key. Only the code is saved, so someone who reads the database
cannot build a working link from it.
"""

from datetime import timedelta
from uuid import UUID, uuid4

from django.core.signing import BadSignature, Signer
from django.db import IntegrityError, transaction
from django.utils import timezone

from history.services import record_about_company
from mail import outbox
from mail.models import Message

from .models import Invitation, Person
from .services import (
    EmailTakenError,
    PeopleError,
    check_colleague,
    check_department,
    check_open,
    lock_company,
    start_as_admin,
)

LASTS = timedelta(days=7)
MOST_OPEN = 200  # For each company.
MOST_EMAILS = 50  # For each company, in a day.
signer = Signer(sep=".", salt="invitation")
# The administrator never sees this kind of link. Whoever opens it must
# have received the email, so the address is confirmed.
email_signer = Signer(sep=".", salt="invitation by email")


def token_of(invitation, by_email=False):
    made_by = email_signer if by_email else signer
    return made_by.sign(str(invitation.code))


def was_emailed(token):
    try:
        email_signer.unsign(token)
    except BadSignature:
        return False
    return True


def find(token):
    """The invitation a link belongs to, used or not."""
    try:
        used = email_signer if was_emailed(token) else signer
        code = UUID(used.unsign(token))
    except (BadSignature, ValueError):
        return None
    return (
        Invitation.objects.select_related(
            "company", "department", "invited_by", "person"
        )
        .filter(code=code)
        .first()
    )


@transaction.atomic
def invite(actor, email, name, job_title, department, manager=None, at=None):
    now = at or timezone.now()
    admin = start_as_admin(actor)
    email = email.strip().lower()
    check_department(admin, department)
    if manager:
        check_colleague(admin, manager)
    if Person.objects.filter(email=email).exists():
        raise PeopleError("This email already has an account.")
    waiting = Invitation.objects.open().filter(company_id=admin.company_id)
    same = waiting.filter(email=email).first()
    if same:
        if (same.name, same.job_title, same.department_id) == (
            name,
            job_title,
            department.pk,
        ) and same.manager_id == (manager and manager.pk):
            return same  # The button was pressed twice.
        raise PeopleError(
            "This email is already invited. Cancel that invitation first."
        )
    if waiting.count() >= MOST_OPEN:
        raise PeopleError(f"{MOST_OPEN} invitations are already waiting.")
    invitation = Invitation.objects.create(
        company_id=admin.company_id,
        email=email,
        name=name,
        job_title=job_title,
        department=department,
        manager=manager,
        invited_by=admin,
        ends_at=now + LASTS,
    )
    record_about_company(
        admin,
        "invited",
        {
            "invitation": invitation.pk,
            "name": name,
            "department": department.pk,
            "manager": manager and manager.pk,
        },
        now,
    )
    return invitation


def _open(admin, invitation):
    found = (
        Invitation.objects.open()
        .filter(pk=invitation.pk, company_id=admin.company_id)
        .first()
    )
    if found is None:
        raise PeopleError("This invitation was already used or cancelled.")
    return found


@transaction.atomic
def renew(actor, invitation, at=None):
    """A new link for another week. The old link stops working."""
    now = at or timezone.now()
    admin = start_as_admin(actor)
    found = _open(admin, invitation)
    found.code = uuid4()
    found.ends_at = now + LASTS
    found.save()
    record_about_company(
        admin, "invitation renewed", {"invitation": found.pk}, now
    )
    return found


@transaction.atomic
def send_by_email(actor, invitation, at=None):
    """Email the link. A second press does not send a second one."""
    now = at or timezone.now()
    admin = start_as_admin(actor)
    found = _open(admin, invitation)
    if found.ends_at <= now:
        raise PeopleError("This link has ended. Make a new one first.")
    today = Message.objects.filter(
        company_id=admin.company_id,
        kind="invitation",
        created_at__gt=now - timedelta(days=1),
    )
    if today.filter(invitation=found, details__code=str(found.code)).exists():
        return
    if today.count() >= MOST_EMAILS:
        raise PeopleError(
            f"{MOST_EMAILS} invitations were emailed today. Send this link"
            " yourself, or try again tomorrow."
        )
    outbox.add(
        "invitation",
        found.code,
        found.company_id,
        now,
        invitation=found,
        details={"code": str(found.code)},
    )
    record_about_company(
        admin, "invitation emailed", {"invitation": found.pk}, now
    )


@transaction.atomic
def cancel(actor, invitation, at=None):
    now = at or timezone.now()
    admin = start_as_admin(actor)
    found = _open(admin, invitation)
    found.cancelled_at = now
    found.save()
    record_about_company(
        admin, "invitation cancelled", {"invitation": found.pk}, now
    )


def join(invitation, password, at=None, by_email=False):
    """Make the account. The same link never makes a second one."""
    now = at or timezone.now()
    try:
        with transaction.atomic():
            check_open(lock_company(invitation.company_id))
            found = (
                Invitation.objects.open()
                .filter(code=invitation.code)
                .select_related("manager")
                .first()
            )
            if found is None or found.ends_at <= now:
                raise PeopleError("This invitation no longer works.")
            manager = found.manager
            person = Person.objects.create_user(
                found.email,
                password,
                company_id=found.company_id,
                department_id=found.department_id,
                manager=manager if manager and manager.is_active else None,
                name=found.name,
                job_title=found.job_title,
                email_confirmed_at=now if by_email else None,
            )
            found.person = person
            found.save()
            record_about_company(
                person,
                "joined",
                {"invitation": found.pk, "person": person.pk},
                now,
            )
    except IntegrityError as error:
        if Person.objects.filter(email=invitation.email).exists():
            raise EmailTakenError from error
        raise
    return person
