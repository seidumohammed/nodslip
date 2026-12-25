"""The queue of emails: what is sent, to whom, and only once."""

import json
import re
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import BytesIO, StringIO
from threading import Barrier

import pytest
from django.core import mail
from django.core.management import CommandError, call_command
from django.db import connection, transaction
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from mail import brevo, outbox
from mail.letters import LETTERS
from mail.models import Message
from mail.reminders import find_reminders
from people import invitations, passwords
from people.models import Company, Person
from spending import services
from spending.models import SpendRequest
from spending.purchases import check_purchase, record_purchase, version_of
from spending.workdays import after_working_days

from .conftest import (
    BOTH,
    approve_all,
    make_company,
    sent,
    signed_in,
    text_of,
)

pytestmark = pytest.mark.django_db
MEMORY = "django.core.mail.backends.locmem.EmailBackend"


@pytest.fixture(autouse=True)
def mail_on(settings):
    settings.MAIL_ON = True
    settings.MAIL_FROM = "Nodslip <post@nodslip.test>"
    settings.MAIL_IN_BACKGROUND = False
    settings.MAILERS = {"default": {"BACKEND": MEMORY}}
    settings.SITE_URL = "https://nodslip.test"


def confirm_all():
    Person.objects.update(email_confirmed_at=timezone.now())


@pytest.fixture
def studio(db):
    studio = make_company()
    confirm_all()
    return studio


def letters():
    """Send everything, and return what arrived as (to, subject)."""
    mail.outbox.clear()
    outbox.send_waiting()
    return [(m.to[0].split("@")[0], m.subject) for m in mail.outbox]


def test_the_people_of_a_request_are_told(studio):
    request = sent(studio.ama)
    name = request.reference
    assert letters() == [("manager", f"{name} needs your answer")]
    body = mail.outbox[0].body
    assert f"https://nodslip.test/requests/{request.pk}" in body
    assert "Cable covers" in body
    asked = services.ask(studio.manager, request, "Which hall?")
    assert letters() == [("ama", f"A question about {name}")]
    services.reply(studio.ama, request, asked.pk, "The large one.")
    assert letters() == [("manager", f"A reply about {name}")]
    services.decide(studio.manager, request, "approved")
    assert letters() == [("ama", f"{name} was approved")]
    request.refresh_from_db()
    record_purchase(studio.ama, request, 1_00, timezone.localdate())
    request.refresh_from_db()
    check_purchase(studio.finance, request, version_of(request), "Receipt?")
    assert letters() == [("ama", f"Your purchase for {name} was sent back")]
    assert "Receipt?" in mail.outbox[0].body
    assert letters() == []


def test_a_larger_request_tells_each_person_in_turn(studio):
    request = sent(studio.ama, amount_pesewas=30_000_00)
    told = letters()
    approve_all(request)
    assert told[0][0] == "manager"
    names = [name for name, _ in letters()]
    # Everyone has answered by now, so only the result is worth sending.
    assert names == ["ama"]


def test_an_email_that_is_no_longer_true_is_dropped(studio):
    request = sent(studio.ama)
    services.withdraw(studio.ama, request)
    assert letters() == []
    assert Message.objects.get().problem == "no longer needed"


def test_only_confirmed_people_who_want_it(studio):
    Person.objects.filter(pk=studio.manager.pk).update(wants_email=False)
    sent(studio.ama)
    assert letters() == []
    Person.objects.update(wants_email=True, email_confirmed_at=None)
    sent(studio.ama)
    assert letters() == []


def test_nothing_is_queued_while_email_is_off(studio, settings):
    settings.MAIL_ON = False
    approve_all(sent(studio.ama))
    outbox.look_sometimes()
    assert not Message.objects.exists()
    with pytest.raises(CommandError, match="cannot send"):
        call_command("send_mail")


def test_an_undone_change_sends_nothing(studio):
    with pytest.raises(ZeroDivisionError), transaction.atomic():
        sent(studio.ama)
        1 / 0  # noqa: B018
    assert not Message.objects.exists()


def test_a_name_cannot_add_a_header(studio):
    Company.objects.filter(pk=studio.company.pk).update(
        name="Studio\nBcc: all@example.com"
    )
    invited = invitations.invite(
        studio.admin,
        email="new@studio.test",
        name="New",
        job_title="Tester",
        department=studio.department,
        manager=studio.manager,
    )
    invitations.send_by_email(studio.admin, invited)
    assert letters() == [
        ("new", "Join Studio Bcc: all@example.com on Nodslip")
    ]


# Failing and trying again


class Broken:
    """Stands in for the email service."""

    def __init__(self, error):
        self.error = error
        self.tries = 0

    def __call__(self, *args, **kwargs):
        self.tries += 1
        raise self.error


def due_again():
    Message.objects.update(next_try_at=timezone.now())


@pytest.fixture
def broken(monkeypatch):
    def put(error):
        found = Broken(error)
        monkeypatch.setattr("mail.outbox.EmailMessage.send", found)
        return found

    return put


def test_a_failed_email_waits_and_is_tried_again(studio, broken, monkeypatch):
    sent(studio.ama)
    service = broken(OSError("away"))
    letters()
    message = Message.objects.get()
    assert service.tries == 1
    assert "away" in message.problem
    assert message.next_try_at > timezone.now() + timedelta(minutes=1)
    letters()
    assert service.tries == 1  # Not yet.
    monkeypatch.undo()
    due_again()
    assert outbox.send_waiting() == 1


def test_trying_ends(studio, broken):
    sent(studio.ama)
    service = broken(OSError("away"))
    for _ in range(10):
        due_again()
        letters()
    assert service.tries == len(outbox.WAITS) + 1
    assert Message.objects.get().dropped_at


def test_a_refused_address_is_not_tried_again(studio, broken):
    sent(studio.ama)
    broken(brevo.RefusedError("invalid_parameter"))
    letters()
    assert Message.objects.get().dropped_at


def test_one_bad_email_does_not_stop_the_next(studio, monkeypatch):
    sent(studio.ama)
    sent(studio.other)
    first = Message.objects.order_by("pk").first()
    monkeypatch.setitem(
        LETTERS,
        "your_turn",
        lambda message: (
            1 / 0 if message.pk == first.pk else ("Subject", "Text")
        ),
    )
    assert len(letters()) == 1


def test_a_company_has_a_daily_limit(studio, monkeypatch):
    monkeypatch.setattr(outbox, "MOST_IN_A_DAY", 1)
    sent(studio.ama)
    sent(studio.ama)
    assert Message.objects.count() == 1


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_two_senders_never_take_the_same_email(saved):
    studio = make_company()
    confirm_all()
    now = timezone.now()
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    Message.objects.bulk_create(
        Message(
            company=studio.company,
            kind="confirm",
            key=f"test:{n}",
            person=studio.ama,
            created_at=now,
            next_try_at=now,
        )
        for n in range(20)
    )
    start = Barrier(4)

    def take():
        try:
            connection.ensure_connection()
            start.wait(timeout=10)
            taken = []
            while message := outbox.claim():
                taken.append(message.pk)
            return taken
        finally:
            connection.close()

    with ThreadPoolExecutor(4) as pool:
        jobs = [pool.submit(take) for _ in range(4)]
        taken = [key for job in jobs for key in job.result()]
    assert len(taken) == len(set(taken)) == 20


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_a_saved_change_sends_by_itself(saved):
    studio = make_company()
    confirm_all()
    mail.outbox.clear()
    sent(studio.ama)
    assert [m.to for m in mail.outbox] == [["manager@studio.test"]]


# Brevo


class Answer(BytesIO):
    pass


@pytest.fixture
def message():
    return mail.EmailMessage(
        "Hello", "Text", "Nodslip <post@nodslip.test>", ["a@b.test"]
    )


def test_what_brevo_is_asked(message, monkeypatch):
    seen = []

    def urlopen(request, timeout):
        seen.append(request)
        return Answer()

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    brevo.Brevo(alias="default", key="secret").send_messages([message])
    [request] = seen
    assert request.full_url == "https://api.brevo.com/v3/smtp/email"
    assert request.get_header("Api-key") == "secret"
    assert json.loads(request.data) == {
        "sender": {"name": "Nodslip", "email": "post@nodslip.test"},
        "to": [{"email": "a@b.test"}],
        "subject": "Hello",
        "textContent": "Text",
    }


@pytest.mark.parametrize(
    "status, code, error",
    [
        (400, "invalid_parameter", brevo.RefusedError),
        (400, "not_enough_credits", OSError),
        (401, "unauthorized", OSError),
        (500, None, OSError),
    ],
)
def test_what_brevo_answers(message, monkeypatch, status, code, error):
    body = json.dumps({"code": code}).encode() if code else b"<html>"

    def urlopen(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, status, "", {}, BytesIO(body)
        )

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    with pytest.raises(error):
        brevo.Brevo(alias="default", key="k").send_messages([message])


# Reminders


def age(request, **changes):
    SpendRequest.objects.filter(pk=request.pk).update(**changes)


def test_a_late_answer_reminds_the_person_and_their_manager(
    studio, monkeypatch
):
    request = sent(studio.ama)
    letters()
    find_reminders()
    assert letters() == []
    late = after_working_days(timezone.now(), 3) + timedelta(hours=1)
    monkeypatch.setattr("django.utils.timezone.now", lambda: late)
    for _ in range(2):  # Safe to run twice.
        find_reminders()
    assert Message.objects.filter(kind="late").count() == 1
    told = letters()
    assert ("manager", f"{request.reference} is still waiting for you") in told
    assert ("head", f"{request.reference} needs your answer") in told
    assert len(told) == 2


def test_an_approval_that_ends_soon(studio, monkeypatch):
    request = sent(studio.ama)
    approve_all(request)
    letters()
    for days, expected in [(50, 0), (54, 1), (55, 0), (61, 0)]:
        later = timezone.now() + timedelta(days=days)
        with monkeypatch.context() as patch:
            patch.setattr("django.utils.timezone.now", lambda at=later: at)
            find_reminders()
            told = letters()
        assert len(told) == expected, days


def test_a_visit_sends_what_is_due(studio):
    sent(studio.ama)
    mail.outbox.clear()
    signed_in(studio.ama).get(reverse("requests"))
    assert len(mail.outbox) == 1


def test_the_command(studio):
    sent(studio.ama)
    out = StringIO()
    call_command("send_mail", stdout=out)
    assert "1 emails sent" in out.getvalue()
    old = timezone.now() - timedelta(days=31)
    Message.objects.update(sent_at=old)
    find_reminders()
    assert not Message.objects.filter(sent_at=old).exists()


# Confirming, forgotten passwords and invitations


def link_in(body):
    return re.search(r"https://nodslip.test(/\S+)", body)[1]


def test_confirming_an_address(studio, client):
    Person.objects.update(email_confirmed_at=None)
    signed_in(studio.ama).post(reverse("send-confirm"))
    assert letters() == [("ama", "Confirm your email for Nodslip")]
    link = link_in(mail.outbox[0].body)
    assert client.get(link).status_code == 200
    studio.ama.refresh_from_db()
    assert studio.ama.email_confirmed_at is None  # Opening is not enough.
    for _ in range(2):
        assert client.post(link).status_code == 302
    studio.ama.refresh_from_db()
    assert studio.ama.email_confirmed_at
    assert client.get(link[:-2] + "xx").status_code == 404


def test_a_forgotten_password(studio, client):
    address = reverse("forgot")
    known = client.post(address, {"email": "AMA@studio.test"})
    unknown = client.post(address, {"email": "nobody@studio.test"})
    assert "Look in your email" in text_of(known)
    assert text_of(known).replace("AMA", "nobody") == text_of(unknown)
    assert [name for name, _ in letters()] == ["ama"]
    link = link_in(mail.outbox[0].body)
    new = "another-long-password"
    data = {"password": new, "again": new}
    assert client.get(link).status_code == 200
    assert client.post(link, data).status_code == 302
    studio.ama.refresh_from_db()
    assert studio.ama.check_password(new)
    assert Client().get(link).status_code == 404  # It works once.


def test_asking_again_and_again_sends_a_few(studio, client):
    for _ in range(6):
        client.post(reverse("forgot"), {"email": "ama@studio.test"})
    assert len(letters()) == 3


def test_without_email_there_is_no_such_page(client, db, settings):
    settings.MAIL_ON = False
    assert client.get(reverse("forgot")).status_code == 404
    assert "Ask an administrator" in text_of(client.get(reverse("sign-in")))


def test_an_emailed_invitation_confirms_the_address(studio):
    invited = invitations.invite(
        studio.admin,
        email="new@studio.test",
        name="New",
        job_title="Tester",
        department=studio.department,
        manager=studio.manager,
    )
    for _ in range(2):
        invitations.send_by_email(studio.admin, invited)
    assert letters() == [("new", "Join Studio on Nodslip")]
    token = link_in(mail.outbox[0].body).rpartition("/")[2]
    assert invitations.was_emailed(token)
    assert not invitations.was_emailed(invitations.token_of(invited))
    # What the administrator can see never counts as confirmed.
    assert token not in text_of(
        signed_in(studio.admin).get(reverse("invitation", args=[invited.pk]))
    )


def test_turning_emails_off(studio):
    signed_in(studio.ama).post(reverse("emails"), {})
    studio.ama.refresh_from_db()
    assert not studio.ama.wants_email


def test_the_link_of_an_email_is_nobody_elses(studio):
    who, token = passwords.own_link(studio.ama)
    assert passwords.person_for(who, token) == studio.ama
    swapped = f"{studio.ama.pk}-{studio.admin.pk}"
    assert passwords.person_for(swapped, token) is None
