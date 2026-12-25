"""Changing a password, and links for people who forgot theirs.

Nodslip sends no email, so an administrator makes the link and sends
it. Nothing about the link is saved. It is a signature over things
that change when it should stop working: the password, the last
sign-in, and whether the administrator still has the job.
"""

from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.db import transaction

from history.services import record_about_company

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
    person.save(update_fields=["password"])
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
