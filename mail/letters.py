"""What each email says. All of them are plain text.

Each function returns a subject and the lines, or None when the email
is no longer true, for example because someone has already answered.
"""

from datetime import timedelta

from django.conf import settings
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

from people import invitations, passwords
from people.directory import Directory
from spending.models import Capacity, SpendRequest
from spending.money import cedis
from spending.routes import actor_for, next_step, open_question, route_of

Status = SpendRequest.Status
SECRET = ["confirm", "password", "invitation"]


def address_of(name, *args):
    return settings.SITE_URL + reverse(name, args=args)


def write(message):
    """Returns (to, subject, text), or None to drop it."""
    age = timezone.now() - message.created_at
    if message.company.closes_at and (
        message.company.closes_at <= timezone.now()
    ):
        return None
    if message.kind in SECRET:
        if age > timedelta(days=1):
            return None
    elif age > timedelta(days=3) or not wants(message.person):
        return None
    written = LETTERS[message.kind](message)
    if written is None:
        return None
    subject, *lines = written
    to = (message.person or message.invitation).email
    if message.kind not in SECRET:
        lines += [
            "You get this because your work at"
            f" {message.company.name} goes through Nodslip. You can turn"
            f" these emails off here:\n{address_of('account')}"
        ]
    # A name with a line break must not add a header of its own.
    return to, " ".join(subject.split()), "\n\n".join(lines) + "\n"


def wants(person):
    """Never write to an address that nobody has confirmed."""
    return bool(
        person.is_active and person.email_confirmed_at and person.wants_email
    )


def about(request):
    return (
        f"{request.reference}: {request.title}\n"
        f"{cedis(request.amount_pesewas)}, {request.supplier}\n"
        f"Asked by {request.requester.name}"
    )


def open_it(request):
    return f"Open it:\n{address_of('request', request.pk)}"


def turn_of(message):
    """How this person may answer now, or None if it is not theirs."""
    request = message.request
    if (
        request.status != Status.WAITING
        or request.revision != message.details["revision"]
        or open_question(request)
    ):
        return None
    step = next_step(route_of(request, Directory(request.company_id)))
    if step is None or step.position != message.details["step"]:
        return None
    return actor_for(message.person, step)


def your_turn(message):
    actor = turn_of(message)
    if actor is None:
        return None
    request = message.request
    whose = (
        "It is waiting for your answer."
        if actor.capacity == Capacity.HOLDER
        else f"You can answer {actor.why}."
    )
    return (
        f"{request.reference} needs your answer",
        about(request),
        whose,
        open_it(request),
    )


def late(message):
    if turn_of(message) is None:
        return None
    request = message.request
    return (
        f"{request.reference} is still waiting for you",
        about(request),
        "It has waited for three working days. Your manager can answer it"
        " now too.",
        open_it(request),
    )


def decided(message):
    request = message.request
    outcome = message.details["outcome"]
    if request.status != outcome:
        return None
    said = message.details["reason"]
    lines = [about(request)]
    if said:
        lines.append(f"Reason given: {said}")
    if outcome == Status.APPROVED:
        until = date_format(timezone.localtime(request.runs_out_at), "j F Y")
        lines.append(
            f"You can buy it until {until}. Record the purchase and add the"
            " receipt when you have it."
        )
    return f"{request.reference} was {outcome}", *lines, open_it(request)


def question(message):
    asked = open_question(message.request)
    if asked is None or asked.pk != message.details["question"]:
        return None
    if message.request.status != Status.WAITING:
        return None
    return (
        f"A question about {message.request.reference}",
        f"{asked.asked_by.name} asks: {asked.text}",
        "Your request waits until you reply.",
        open_it(message.request),
    )


def replied(message):
    if turn_of(message) is None:
        return None
    request = message.request
    asked = request.questions.get(pk=message.details["question"])
    return (
        f"A reply about {request.reference}",
        f"You asked: {asked.text}",
        f"{request.requester.name} replied: {asked.answer.text}",
        "It is waiting for your answer again.",
        open_it(request),
    )


def moved(message):
    request = message.request
    if (request.status, request.revision) != (
        Status.WAITING,
        message.details["revision"],
    ):
        return None
    return (
        f"{request.reference} follows newer rules now",
        about(request),
        "An administrator moved it to newer rules. Everyone is asked again,"
        " and earlier answers no longer count.",
        f"Reason given: {message.details['why']}",
        open_it(request),
    )


def sent_back(message):
    request = message.request
    if request.review != SpendRequest.Review.SENT_BACK:
        return None
    return (
        f"Your purchase for {request.reference} was sent back",
        f"Finance says: {message.details['why']}",
        "Correct the purchase or add a receipt, and it goes back to them.",
        open_it(request),
    )


def ending(message):
    request = message.request
    if request.status != Status.APPROVED or request.expired:
        return None
    until = date_format(timezone.localtime(request.runs_out_at), "j F Y")
    return (
        f"The approval of {request.reference} ends soon",
        about(request),
        f"It ends on {until}. If you have bought it, record the purchase."
        " If you no longer need it, say so and the money goes back.",
        open_it(request),
    )


def confirm(message):
    person = message.person
    if person.email_confirmed_at or not person.is_active:
        return None
    link = address_of("confirm-email", passwords.confirm_token(person))
    return (
        "Confirm your email for Nodslip",
        "Someone created a Nodslip account with this email address.",
        f"If it was you, open this link within three days:\n{link}",
        "If it was not you, do nothing. Nodslip will not write to you"
        " about anyone's work.",
    )


def password(message):
    person = message.person
    if not person.is_active:
        return None
    link = address_of("reset", *passwords.own_link(person))
    return (
        "Choose a new Nodslip password",
        "Someone asked for a new password for your Nodslip account.",
        f"To choose one, open this link within a day:\n{link}",
        "If it was not you, do nothing. Your password stays the same.",
    )


def invitation(message):
    found = message.invitation
    if (
        found.person_id
        or found.cancelled_at
        or found.ends_at <= timezone.now()
        or str(found.code) != message.details["code"]
    ):
        return None
    link = address_of("join", invitations.token_of(found, by_email=True))
    until = date_format(timezone.localtime(found.ends_at), "j F Y")
    return (
        f"Join {found.company.name} on Nodslip",
        f"{found.invited_by.name} invited you to {found.company.name} on"
        " Nodslip, where staff ask to spend company money.",
        f"To join, open this link and choose a password:\n{link}",
        f"It works once, until {until}. If you do not know"
        f" {found.invited_by.name}, do nothing.",
    )


LETTERS = {
    "your_turn": your_turn,
    "late": late,
    "decided": decided,
    "question": question,
    "replied": replied,
    "moved": moved,
    "sent_back": sent_back,
    "ending": ending,
    "confirm": confirm,
    "password": password,
    "invitation": invitation,
}
