"""Changing a password, and links for people who forgot theirs.

The link comes by email, or from an administrator when the site cannot
send any. Nothing about the link is saved. It is a signature over things
that change when it should stop working: the password, the last
sign-in, and whether the administrator still has the job.
"""

from datetime import timedelta
from uuid import uuid4

from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core.cache import cache
from django.core.signing import BadSignature, TimestampSigner
from django.db import transaction
from django.utils import timezone

from history.services import record_about_company
from mail import outbox

from .models import Person
from .services import (
    PeopleError,
    check_open,
    fresh,
    lock_company,
    start_as_admin,
)


class LinkMaker(PasswordResetTokenGenerator):
    key_salt = "people.passwords"

    def _make_hash_value(self, pair, timestamp):
        person, admin = pair
        return (
            super()._make_hash_value(person, timestamp)
            + f"{admin.pk}{admin.is_active}{admin.is_admin}"
        )


links = LinkMaker()
CONFIRM_WITHIN = timedelta(days=3)
confirm_signer = TimestampSigner(salt="confirm an email address")


@transaction.atomic
def make_link(actor, person, at=None):
    """The end of an address, such as "12-3/abc-def"."""
    admin = start_as_admin(actor)
    if person.pk == admin.pk:
        raise PeopleError("Change your own password on your account page.")
    found = fresh(admin, person)
    if found is None:
        raise PeopleError("Choose someone who still works here.")
    record_about_company(admin, "password link made", {"person": found.pk}, at)
    return f"{found.pk}-{admin.pk}", links.make_token((found, admin))


def own_link(person):
    """For an email to the person. Nobody else sees it.

    An administrator can never make this one, because they cannot make
    a link for themselves.
    """
    return f"{person.pk}-{person.pk}", links.make_token((person, person))


def ask_for_link(email):
    """Says nothing about whether the address has an account."""
    person = Person.objects.filter(
        email=email.strip().lower(), is_active=True
    ).first()
    if person and allowed(f"password:{person.pk}"):
        outbox.add("password", uuid4(), person.company_id, person=person)


def allowed(name, most=3):
    """A few emails in an hour, so nobody's inbox can be filled."""
    key = f"emails:{name}"
    cache.add(key, 0, 60 * 60)
    return cache.incr(key) <= most


def confirm_token(person):
    """Only the number, because addresses of pages end up in logs.

    An email address in Nodslip never changes.
    """
    return confirm_signer.sign(str(person.pk))


def ask_to_confirm(person):
    """True when an email is on its way."""
    if person.email_confirmed_at or not allowed(f"confirm:{person.pk}"):
        return False
    outbox.add("confirm", uuid4(), person.company_id, person=person)
    return True


def to_confirm(token):
    """Whose address a link is about, or None if it does not work."""
    try:
        key = confirm_signer.unsign(token, max_age=CONFIRM_WITHIN)
    except BadSignature:
        return None
    return (
        Person.objects.select_related("company")
        .filter(pk=key, is_active=True)
        .first()
    )


@transaction.atomic
def confirm(person, at=None):
    now = at or timezone.now()
    check_open(lock_company(person.company_id))
    if not Person.objects.filter(pk=person.pk, email_confirmed_at=None).update(
        email_confirmed_at=now
    ):
        return
    record_about_company(person, "email confirmed", {}, now)


def person_for(who, token):
    """Whose password a link changes, or None if it does not work."""
    pair = _pair(who)
    return pair[0] if pair and links.check_token(pair, token) else None


def _pair(who):
    """The person and the administrator who made the link."""
    try:
        person, admin = map(int, who.split("-"))
        found = Person.objects.select_related("company").in_bulk(
            [person, admin]
        )
        pair = found[person], found[admin]
    except (KeyError, ValueError, OverflowError):
        return None
    same = pair[0].company_id == pair[1].company_id
    return pair if same and pair[0].is_active else None


@transaction.atomic
def reset(who, token, password, at=None):
    """Use the link. It is checked again after the lock."""
    pair = _pair(who)
    if pair is None:
        raise PeopleError("This link does not work.")
    check_open(lock_company(pair[0].company_id))
    person = person_for(who, token)
    if person is None:
        raise PeopleError("This link does not work.")
    person.set_password(password)
    if pair[0].pk == pair[1].pk and person.email_confirmed_at is None:
        person.email_confirmed_at = at or timezone.now()
    person.save(update_fields=["password", "email_confirmed_at"])
    record_about_company(
        person, "password reset", {"link_from": pair[1].pk}, at
    )
    return person


@transaction.atomic
def change(person, password, at=None):
    """Every other browser is signed out by the change itself."""
    lock_company(person.company_id)
    person.set_password(password)
    person.save(update_fields=["password"])
    record_about_company(person, "password changed", {}, at)
