"""Creating a company."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.db import connections
from django.test import Client

from history.models import Entry
from people import services, views
from people.forms import TRIES
from people.models import Company, Department, Person
from spending.audit import problems
from spending.models import SpendRequest

from .conftest import BOTH, signed_in
from .test_demo import person_of, text_of

pytestmark = pytest.mark.django_db(databases=BOTH)
GOOD = "seven green kettles"


def typed(**changes):
    return {
        "company": "Brass Lantern",
        "department": "Office",
        "person": "Adwoa Sika",
        "job_title": "Owner",
        "email": "Adwoa@Lantern.test",
        "password": GOOD,
        "again": GOOD,
    } | changes


def test_creating_a_company(client):
    answer = client.post("/sign-up", typed(), follow=True)
    text = text_of(answer)
    assert "Brass Lantern was created." in text
    assert "Brass Lantern is almost ready" in text
    founder = person_of(client)
    assert founder.email == "adwoa@lantern.test"
    assert founder.check_password(GOOD)
    assert founder.is_admin
    assert founder.department.name == "Office"
    entry = Entry.objects.get()
    assert (entry.action, entry.actor) == ("company created", founder)
    assert problems(founder.company) == []


def test_signing_in_again_later(client):
    client.post("/sign-up", typed())
    later = Client()
    who = {"username": "adwoa@lantern.test", "password": GOOD}
    assert later.post("/sign-in", who).url == "/"


def test_a_new_company_can_be_opened_but_not_ask_for_money(client):
    client.post("/sign-up", typed())
    for address in (
        "/",
        "/to-decide",
        "/budgets",
        "/rules",
        "/away",
        "/people",
        "/requests/new",
    ):
        assert client.get(address).status_code == 200, address
    form = {
        "key": uuid4(),
        "title": "Shelves",
        "supplier": "Oakline",
        "category": "equipment",
        "amount_pesewas": "50",
        "needed_on": "2099-01-01",
        "reason": "To store things.",
    }
    answer = client.post("/requests/new", form | {"send": "1"})
    assert answer.status_code == 422
    assert not SpendRequest.objects.exists()
    assert client.post("/requests/new", form).status_code == 302


def test_companies_do_not_see_each_other(client, studio):
    client.post("/sign-up", typed())
    assert client.get(f"/people/{studio.ama.pk}").status_code == 404
    assert "Ama of Studio" not in text_of(client.get("/people"))
    assert "Adwoa" not in text_of(signed_in(studio.admin).get("/people"))


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"company": " "}, "Fill this in."),
        ({"email": "adwoa"}, "valid email"),
        ({"password": "short", "again": "short"}, "at least 10"),
        ({"password": "password123", "again": "password123"}, "too common"),
        ({"password": "9182736455", "again": "9182736455"}, "numeric"),
        (
            {"password": "adwoa@lantern", "again": "adwoa@lantern"},
            "too similar",
        ),
        ({"password": "adwoa sika 1", "again": "adwoa sika 1"}, "too similar"),
        ({"again": GOOD.upper()}, "not the same password"),
    ],
)
def test_mistakes_are_explained_and_create_nothing(client, change, problem):
    answer = client.post("/sign-up", typed(**change))
    assert answer.status_code == 422
    assert problem in text_of(answer)
    assert GOOD not in text_of(answer)  # Never sent back.
    assert not Company.objects.exists()


def test_nothing_is_left_when_it_fails_halfway(client):
    with (
        patch.object(
            services, "record_about_company", side_effect=RuntimeError
        ),
        pytest.raises(RuntimeError),
    ):
        client.post("/sign-up", typed())
    for model in (Company, Department, Person):
        assert not model.objects.exists()


def test_pressing_the_button_twice_makes_one_company():
    first, second = Client(), Client()
    first.post("/sign-up", typed())
    answer = second.post("/sign-up", typed(), follow=True)
    assert person_of(second) == person_of(first)
    assert "already had an account" not in text_of(answer)
    assert Company.objects.count() == 1


def test_a_second_company_with_the_same_email(client):
    Client().post("/sign-up", typed())
    answer = client.post("/sign-up", typed(company="Other"), follow=True)
    assert "No new company was created." in text_of(answer)
    assert Company.objects.count() == 1


def test_sign_up_does_not_help_to_guess_a_password(studio):
    def guess(password):
        form = typed(
            email="ama@studio.test", password=password, again=password
        )
        client = Client()
        answer = client.post("/sign-up", form)
        assert "_auth_user_id" not in client.session
        assert "already has an account" in text_of(answer)

    for _ in range(TRIES):
        guess("a wrong password")
    guess("a-long-test-password")  # The right one, but too late.


def test_signed_in_people_do_not_see_the_form(studio):
    client = signed_in(studio.ama)
    assert client.get("/sign-up").url == "/"
    assert client.post("/sign-up", typed()).url == "/"
    assert Company.objects.count() == 1


def test_only_so_many_companies_in_an_hour(client):
    with patch.object(views, "COMPANIES_PER_HOUR", 1):
        Client().post("/sign-up", typed())
        answer = client.post("/sign-up", typed(email="b@lantern.test"))
    assert "Try again later" in text_of(answer)
    assert Company.objects.count() == 1


def test_there_is_no_sign_up_while_the_site_is_a_demo(client, settings):
    settings.DEMO = True
    assert client.get("/sign-up").status_code == 404
    assert client.post("/sign-up", typed()).status_code == 404
    assert not Company.objects.exists()


def test_a_second_press_with_an_old_token(settings):
    client = Client(enforce_csrf_checks=True)
    client.get("/sign-up")
    old = client.cookies["csrftoken"].value
    form = typed(csrfmiddlewaretoken=old)
    client.post("/sign-up", form)
    answer = client.post("/sign-up", form, follow=True)
    assert "out of date" not in text_of(answer)
    assert "Brass Lantern was created." in text_of(answer)


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_two_presses_at_the_same_moment(saved):
    """Both find the email free, and the database accepts one."""
    ready = Barrier(2)
    start = services.start_company

    def together(**values):
        ready.wait(20)
        return start(**values)

    def press(_):
        client = Client()
        try:
            answer = client.post("/sign-up", typed())
            return answer.status_code, person_of(client).pk
        finally:
            connections.close_all()

    with (
        patch.object(services, "start_company", together),
        ThreadPoolExecutor(2) as pool,
    ):
        one, two = pool.map(press, range(2))
    assert one == two
    assert one[0] == 302
    assert Company.objects.count() == 1
    assert problems(Company.objects.get()) == []
