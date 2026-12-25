"""Passwords, and closing a company."""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

import pytest
from django.apps import apps
from django.core.cache import cache
from django.db import DatabaseError, connections, transaction
from django.test import Client
from django.utils import timezone

from history.models import Entry
from people import closing, passwords, services
from people.forms import TRIES
from people.invitations import invite
from people.models import Company, Person
from people.services import PeopleError
from spending.audit import problems
from spending.services import ask, decide, reply

from .conftest import (
    BOTH,
    PASSWORD,
    bought,
    make_company,
    owner,
    person_of,
    sent,
    signed_in,
    text_of,
)
from .test_sign_up import GOOD, typed

pytestmark = pytest.mark.django_db(databases=BOTH)
MEMORY = "django.core.mail.backends.locmem.EmailBackend"
NEW = {"password": GOOD, "again": GOOD}


def try_sign_in(person, password):
    client = Client()
    client.post("/sign-in", {"username": person.email, "password": password})
    return "_auth_user_id" in client.session


def link(admin, person):
    who, token = passwords.make_link(admin, person)
    return f"/reset/{who}/{token}"


def test_changing_your_own_password(studio):
    here, elsewhere = signed_in(studio.ama), signed_in(studio.ama)
    answer = here.post("/account", NEW | {"current": PASSWORD}, follow=True)
    assert "Your password was changed" in text_of(answer)
    assert here.get("/").status_code == 200
    assert elsewhere.get("/to-decide").url.startswith("/sign-in")
    assert try_sign_in(studio.ama, GOOD)
    assert not try_sign_in(studio.ama, PASSWORD)
    entry = Entry.objects.get(action="password changed")
    assert (entry.actor, entry.details) == (studio.ama, {})


def test_the_current_password_is_needed(studio):
    client = signed_in(studio.ama)
    for _ in range(TRIES):
        answer = client.post("/account", NEW | {"current": "wrong"})
        assert "This is not your password" in text_of(answer)
    answer = client.post("/account", NEW | {"current": PASSWORD})
    assert "Too many wrong passwords" in text_of(answer)
    studio.ama.refresh_from_db()
    assert studio.ama.check_password(PASSWORD)


def test_a_new_password_must_be_a_good_one(studio):
    client = signed_in(studio.ama)
    for weak in ("short", "ama of studio", "password123"):
        form = {"current": PASSWORD, "password": weak, "again": weak}
        assert client.post("/account", form).status_code == 422, weak


def test_an_administrator_makes_a_link(studio):
    old = signed_in(studio.ama)
    page = signed_in(studio.admin).post(f"/people/{studio.ama.pk}/password")
    address = re.search(
        r'value="http://testserver(/reset/.+?)"', text_of(page)
    )
    assert try_sign_in(studio.esi, PASSWORD)
    client = Client()
    address = address[1]
    assert "ama@studio.test" in text_of(client.get(address))
    answer = client.post(address, NEW, follow=True)
    assert "Your password was changed" in text_of(answer)
    assert person_of(client) == studio.ama
    assert old.get("/to-decide").url.startswith("/sign-in")
    actions = Entry.objects.filter(action__startswith="password")
    assert [(e.action, e.actor) for e in actions.order_by("position")] == [
        ("password link made", studio.admin),
        ("password reset", studio.ama),
    ]
    assert GOOD not in str(list(actions.values_list("details")))
    assert problems(studio.company) == []


def test_a_password_link_works_once(studio):
    address = link(studio.admin, studio.ama)
    first, second = Client(), Client()
    first.post(address, NEW)
    assert second.get(address).status_code == 404
    other = {"password": "nine purple ladders", "again": "nine purple ladders"}
    assert second.post(address, other).status_code == 404
    # The same press again, with the password that was just chosen.
    assert second.post(address, NEW).url == "/"
    assert first.get(address).url == "/"


def test_password_links_that_do_not_work(studio):
    rival = make_company("Rival")
    services.set_administrator(studio.admin, studio.it, True)
    good = link(studio.admin, studio.ama)
    token = good.rpartition("/")[2]
    from_it = link(studio.it, studio.ama)
    services.set_administrator(studio.admin, studio.it, False)
    left = link(studio.admin, studio.esi)
    services.leave(studio.admin, studio.esi)
    used = link(studio.admin, studio.manager)
    assert try_sign_in(studio.manager, PASSWORD)
    for address in (
        from_it,
        left,
        used,  # They remembered it after all.
        f"/reset/{studio.head.pk}-{studio.admin.pk}/{token}",
        f"/reset/{studio.ama.pk}-{studio.it.pk}/{token}",
        f"/reset/{rival.ama.pk}-{studio.admin.pk}/{token}",
        f"/reset/x/{token}",
        f"/reset/{'9' * 40}-1/{token}",
        good + "x",
    ):
        client = Client()
        assert client.get(address).status_code == 404, address
        assert client.post(address, NEW).status_code == 404, address
    assert Client().get(good).status_code == 200


def test_a_password_link_ends_after_a_day(studio):
    address = link(studio.admin, studio.ama)
    later = timezone.now().replace(tzinfo=None) + timedelta(hours=26)
    with patch.object(passwords.links, "_now", return_value=later):
        assert Client().get(address).status_code == 404


def test_only_administrators_of_the_company_make_links(studio):
    rival = make_company("Rival")
    address = f"/people/{studio.esi.pk}/password"
    for person in (studio.chief, rival.admin):
        assert signed_in(person).post(address).status_code == 404
    with pytest.raises(PeopleError):
        passwords.make_link(rival.admin, studio.esi)
    with pytest.raises(PeopleError, match="your own"):
        passwords.make_link(studio.admin, studio.admin)


def test_a_password_link_while_signed_in(studio):
    address = link(studio.admin, studio.ama)
    admin = signed_in(studio.admin)
    assert "already signed in" in text_of(admin.post(address, NEW))
    studio.ama.refresh_from_db()
    assert studio.ama.check_password(PASSWORD)


def closing_form(name="Studio", current=PASSWORD):
    return {"name": name, "current": current}


def test_closing_takes_two_weeks_and_can_be_stopped(studio):
    admin = signed_in(studio.admin)
    page = admin.post("/company/close", closing_form(), follow=True)
    assert "Until then everything works as usual" in text_of(page)
    first = Company.objects.get().closes_at
    left = first - timezone.now()
    assert timedelta(days=13, hours=23) < left <= timedelta(days=14, hours=1)
    admin.post("/company/close", closing_form())
    assert Company.objects.get().closes_at == first
    ama, chief = signed_in(studio.ama), signed_in(studio.chief)
    assert "everything in it will be deleted" in text_of(ama.get("/"))
    assert ama.get("/company/close").status_code == 200
    assert ama.post("/company/keep").status_code == 404
    assert closing.remove_closed() == 0
    answer = chief.post("/company/keep", follow=True)
    assert "stays open" in text_of(answer)
    assert "will be deleted" not in text_of(ama.get("/"))
    assert problems(studio.company) == []


def test_closing_needs_the_name_and_the_password(studio):
    admin = signed_in(studio.admin)
    for form in (
        closing_form(name="Studios"),
        closing_form(current="wrong"),
        {},
    ):
        assert admin.post("/company/close", form).status_code == 422
    assert Company.objects.get().closes_at is None
    ama = signed_in(studio.ama)
    assert ama.get("/company/close").status_code == 404
    assert ama.post("/company/close", closing_form()).status_code == 404


def test_the_website_cannot_skip_the_two_weeks(studio):
    company = Company.objects.filter(pk=studio.company.pk)
    now = timezone.now()
    for moment in (now, now - timedelta(days=30), now + timedelta(days=13)):
        with (
            pytest.raises(DatabaseError, match="two weeks"),
            transaction.atomic(),
        ):
            company.update(closes_at=moment)
    with pytest.raises(DatabaseError, match="two weeks"), transaction.atomic():
        Company.objects.create(name="New", closes_at=now)
    company.update(closes_at=now + timedelta(days=14))


def one_of_everything(studio, settings):
    """Every kind of row, so that deleting cannot forget one."""
    settings.MAIL_ON, settings.MAIL_IN_BACKGROUND = True, False
    settings.MAILERS = {"default": {"BACKEND": MEMORY}}
    bought(studio.ama)
    request = sent(studio.ama)
    ask(studio.manager, request, "Which hall?", 1)
    question = request.questions.get()
    reply(studio.ama, request, question.pk, "The small one.")
    decide(studio.manager, request, "approved")
    today = timezone.localdate()
    services.name_deputy(studio.head, studio.head, studio.it, today, today)
    invite(
        studio.admin,
        "new@studio.test",
        "New Person",
        "Assistant",
        studio.department,
    )
    names = ("people", "rules", "spending", "history", "mail")
    ours = [m for m in apps.get_models() if m._meta.app_label in names]
    assert [m for m in ours if not m.objects.exists()] == []


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_when_the_time_comes_only_that_company_is_deleted(saved, settings):
    studio, rival = make_company(), make_company("Rival")
    one_of_everything(studio, settings)
    request = bought(rival.ama)
    ama, other = signed_in(studio.ama), signed_in(rival.ama)
    closing.close(studio.admin)
    owner(
        "ALTER TABLE people_company DISABLE TRIGGER company_closes_with_notice"
    )
    try:
        Company.objects.filter(pk=studio.company.pk).update(
            closes_at=timezone.now() - timedelta(minutes=1)
        )
    finally:
        owner(
            "ALTER TABLE people_company"
            " ENABLE TRIGGER company_closes_with_notice"
        )
    with pytest.raises(PeopleError, match="closed"):
        closing.keep(studio.chief)
    cache.set("closed-companies", True)  # Not looked for yet.
    answer = ama.get("/", follow=True)
    assert "closed and its data was deleted" in text_of(answer)
    assert list(Company.objects.all()) == [rival.company]
    assert not Person.objects.filter(email__endswith="@studio.test").exists()
    assert not Entry.objects.filter(company_id=studio.company.pk).exists()
    assert other.get(f"/requests/{request.pk}").status_code == 200
    assert problems(rival.company) == []
    assert not try_sign_in(studio.ama, PASSWORD)


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_someone_alone_can_close_at_once(saved):
    client = Client()
    client.post("/sign-up", typed())
    assert "it happens at once" in text_of(client.get("/company/close"))
    form = closing_form("brass lantern", GOOD)
    answer = client.post("/company/close", form, follow=True)
    assert "closed and its data was deleted" in text_of(answer)
    assert not Company.objects.exists()
    assert not Person.objects.exists()
    assert Client().post("/sign-up", typed()).url == "/"


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_any_visit_deletes_what_has_closed(saved):
    client = Client()
    client.post("/sign-up", typed())
    closing.close(person_of(client))
    cache.delete("closed-companies")
    Client().get("/sign-in")
    assert not Company.objects.exists()


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_one_link_used_twice_at_the_same_moment(saved):
    studio = make_company()
    address = link(studio.admin, studio.ama)
    ready = Barrier(2)
    real = passwords.reset

    def together(*args):
        ready.wait(20)
        return real(*args)

    def press(password):
        client = Client()
        try:
            client.post(address, {"password": password, "again": password})
            return "_auth_user_id" in client.session
        finally:
            connections.close_all()

    choices = [GOOD, "nine purple ladders"]
    with (
        patch.object(passwords, "reset", together),
        ThreadPoolExecutor(2) as pool,
    ):
        got_in = list(pool.map(press, choices))
    assert sorted(got_in) == [False, True]
    assert [try_sign_in(studio.ama, p) for p in choices] == got_in
    assert Entry.objects.filter(action="password reset").count() == 1
