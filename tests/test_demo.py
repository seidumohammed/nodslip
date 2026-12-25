"""The public demo: private copies, switching, limits and clean-up."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier
from time import sleep
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.apps import apps
from django.core.management import call_command
from django.db import (
    DatabaseError,
    connection,
    connections,
    transaction,
)
from django.test import Client
from django.utils import timezone

from demo import services
from demo.models import Demo
from demo.sample import COMPANY, fill
from history.models import Entry
from people.invitations import invite
from people.models import Company, Person
from people.services import create_company
from scripts import start as start_script
from spending.audit import problems, protection_problems
from spending.models import SpendRequest
from spending.routes import board
from spending.services import decide, reply

from .conftest import BOTH, owner, sent, signed_in

pytestmark = pytest.mark.django_db(databases=BOTH)
STORY = ["Sound desk for the spring launch"]
LIGHTS = "Stage lights for the spring launch"


@pytest.fixture(autouse=True)
def demo_site(settings):
    settings.DEMO = True
    settings.LOGIN_URL = "demo"
    settings.VISITOR_ADDRESS_HEADER = ""


def visitor(**headers):
    """Someone who pressed "Try the demo"."""
    client = Client(headers=headers)
    assert client.post("/demo/begin").url == "/"
    return client


def person_of(client):
    return Person.objects.get(pk=client.session["_auth_user_id"])


def named(client, name):
    company = person_of(client).company_id
    return Person.objects.get(company=company, name=name)


def switch(client, name, **extra):
    data = {"person": named(client, name).pk} | extra
    return client.post("/demo/switch", data)


def text_of(answer):
    return answer.content.decode()


def make_old(demo, by):
    """Only the owner can move the times of a demo."""
    owner(
        "ALTER TABLE demo_demo DISABLE TRIGGER demo_starts_empty;"
        " UPDATE demo_demo SET started_at = started_at - %s,"
        " ends_at = ends_at - %s WHERE company_id = %s;"
        " ALTER TABLE demo_demo ENABLE TRIGGER demo_starts_empty",
        [by, by, demo.pk],
    )


@pytest.fixture
def two_visitors(saved):
    return visitor(), visitor()


# The story it tells


def test_a_visitor_gets_a_company_with_intact_history():
    client = visitor()
    ama = person_of(client)
    assert ama.name == "Ama Owusu"
    assert not ama.has_usable_password()
    assert "Stage lights" in text_of(client.get("/"))
    assert problems(ama.company) == []


@pytest.mark.parametrize(
    "day",
    [
        "2027-01-01",  # A holiday, and the first day of a quarter.
        "2027-02-28",
        "2027-03-11",  # Three weeks later is the next quarter.
        "2027-06-30",
        "2027-10-02",  # A Saturday.
        "2028-02-29",
    ],
)
def test_the_story_works_on_any_day(day):
    """Money for one of two requests, whenever the copy is made."""
    moment = datetime.fromisoformat(f"{day}T10:00:00+00:00")
    with patch("django.utils.timezone.now", return_value=moment):
        company = create_company(COMPANY)
        fill(company, tag=".x")
        maame = Person.objects.get(company=company, name="Maame Ofori")
        efua = Person.objects.get(company=company, name="Efua Sarpong")
        requests = {r.title: r for r in board(maame).mine}
        assert set(requests) == {LIGHTS, *STORY}
    # A copy can wait six hours and then be used for two.
    later = moment + services.READY_LASTS + services.LASTS
    with patch("django.utils.timezone.now", return_value=later):
        for title in [LIGHTS, *STORY]:
            approve(maame, requests[title])
        requests[LIGHTS].refresh_from_db()
        assert requests[LIGHTS].status == "approved"
        assert [r.title for r in board(efua).mine] == STORY
        assert problems(company) == []


def approve(person, request):
    step = request.steps.filter(role="finance_lead").get()
    return decide(person, request, "approved", step=step.position)


# Switching


def test_switching_to_a_colleague():
    client = visitor()
    assert switch(client, "Maame Ofori").url == "/to-decide"
    assert person_of(client).name == "Maame Ofori"
    assert switch(client, "Ama Owusu").url == "/"


def test_continuing_as_the_next_person_on_a_request():
    client = visitor()
    lights = SpendRequest.objects.get(
        company=person_of(client).company_id, title=LIGHTS
    )
    page = f"/requests/{lights.pk}"
    assert "Continue as Maame Ofori" in text_of(client.get(page))
    assert switch(client, "Maame Ofori", stay=lights.pk).url == page
    text = text_of(client.get(page))
    assert "Your decision" in text
    assert "Continue as" not in text


def test_the_bar_counts_what_each_person_has_to_do():
    text = text_of(visitor().get("/"))
    assert "Maame Ofori, Finance lead (2 to do)" in text
    # Someone who left is not offered.
    assert "Baaba Nyarko" not in text


def test_nobody_can_switch_into_another_copy():
    one, two = visitor(), visitor()
    before = person_of(one).pk
    stranger = named(two, "Efua Sarpong")
    answer = one.post("/demo/switch", {"person": stranger.pk})
    assert answer.status_code == 404
    assert person_of(one).pk == before
    left = named(one, "Baaba Nyarko")
    for person in (left.pk, "", "x"):
        answer = one.post("/demo/switch", {"person": person})
        assert answer.status_code == 404


def test_switching_does_not_exist_in_a_real_company(studio, settings):
    """Even if the demo setting is left on by mistake."""
    for on in (True, False):
        settings.DEMO = on
        client = signed_in(studio.ama)
        data = {"person": studio.director.pk}
        assert client.post("/demo/switch", data).status_code == 404
        assert person_of(client) == studio.ama
        assert "Leave demo" not in text_of(client.get("/"))


def test_a_normal_site_has_no_demo(settings, client):
    settings.DEMO = False
    assert client.get("/demo").status_code == 404
    assert client.post("/demo/begin").status_code == 404
    assert not Company.objects.exists()


def test_the_demo_has_no_password_page(client):
    assert client.get("/sign-in").status_code == 404
    assert client.post("/sign-in").status_code == 404
    assert (
        client.get("/", follow=True).redirect_chain[0][0].startswith("/demo")
    )


def test_reloading_the_address_of_a_button_changes_nothing():
    client = visitor()
    before = person_of(client)
    for address in ("/demo/begin", "/demo/switch", "/demo/leave"):
        answer = client.get(address, follow=True)
        assert "My requests" in text_of(answer)
        assert person_of(client) == before


# Privacy


def test_visitors_cannot_see_each_other():
    one, two = visitor(), visitor()
    secret = sent(person_of(one), title="Only mine")
    for name in ("Kofi Mensah", "Efua Sarpong", "Selorm Agbeko"):
        switch(two, name)
        assert two.get(f"/requests/{secret.pk}").status_code == 404
        for address in ("/", "/to-decide", "/budgets"):
            assert "Only mine" not in text_of(two.get(address))
    stay = switch(two, "Kofi Mensah", stay=secret.pk)
    assert two.get(stay.url).status_code == 404


# Limits


def test_pressing_twice_keeps_the_first_copy():
    client = visitor()
    before = person_of(client).company_id
    client.post("/demo/begin")
    assert person_of(client).company_id == before
    client.post("/demo/begin", {"again": "1"})
    assert person_of(client).company_id != before


def test_when_it_is_full_visitors_share_one_copy_to_look_at(settings):
    settings.DEMO_COPIES = 1
    first, second, third = visitor(), visitor(), visitor()
    shared = person_of(second).company_id
    assert person_of(first).company_id != shared
    assert person_of(third).company_id == shared
    assert "for looking only" in text_of(second.get("/"))
    assert switch(second, "Maame Ofori").url == "/to-decide"

    before = Entry.objects.count()
    lights = SpendRequest.objects.get(company=shared, title=LIGHTS)
    form = {"outcome": "approved", "revision": 1, "step": 3}
    answer = second.post(f"/requests/{lights.pk}/decide", form, follow=True)
    assert "nothing was changed" in text_of(answer)
    assert Entry.objects.count() == before


def test_every_change_is_refused_in_the_shared_copy(settings):
    """A new page is refused without anyone remembering it."""
    settings.DEMO_COPIES = 0
    client = visitor()
    before = [m.objects.count() for m in our_models()]
    for address in [
        "/requests/new",
        "/away",
        f"/requests/{uuid4()}/withdraw",
        f"/requests/{uuid4()}/delete",
    ]:
        assert client.post(address, {"title": "x"}).url == "/"
    assert [m.objects.count() for m in our_models()] == before


def test_one_address_gets_a_few_private_copies(settings):
    settings.VISITOR_ADDRESS_HEADER = "CF-Connecting-IP"
    with patch.object(services, "COPIES_PER_HOUR", 1):
        one = visitor(cf_connecting_ip="192.0.2.1")
        two = visitor(cf_connecting_ip="192.0.2.1")
        other = visitor(cf_connecting_ip="192.0.2.2")
    kinds = [
        Demo.objects.get(company=person_of(client).company_id).view_only
        for client in (one, two, other)
    ]
    assert kinds == [False, True, False]


def test_one_copy_cannot_grow_forever():
    client = visitor()
    form = {"key": str(uuid4()), "action": "send"}
    with patch.object(services, "CHANGES_PER_COPY", 1):
        assert client.post("/requests/new", form).status_code == 422
        answer = client.post("/requests/new", form, follow=True)
        assert "reached its limit" in text_of(answer)
        # Looking and switching still work.
        assert switch(client, "Kofi Mensah").status_code == 302


# The end of a copy


def test_a_copy_closes_on_time():
    client = visitor()
    demo = Demo.objects.get()
    closing = demo.ends_at
    with patch("django.utils.timezone.now", return_value=closing):
        assert client.get("/").url == "/demo"
        assert "Your copy has closed" in text_of(client.get("/demo"))
        assert client.get("/").status_code == 302


def our_models():
    names = ("people", "rules", "spending", "history", "demo")
    return [m for m in apps.get_models() if m._meta.app_label in names]


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_only_ended_copies_are_deleted(two_visitors, client):
    old, current = two_visitors
    services.shared()
    # Every kind of row, so none can be forgotten.
    efua = named(old, "Efua Sarpong")
    assert efua.company.demo
    question = SpendRequest.objects.get(
        company=efua.company, title="Smoke machine"
    )
    reply(question.requester, question, question.questions.get().pk, "Yes.")
    invite(
        efua.company.person_set.get(is_admin=True),
        "new@example.com",
        "New Person",
        "Assistant",
        efua.department,
    )
    demo = Demo.objects.get(pk=efua.company_id)
    kept = Demo.objects.exclude(pk=demo.pk)
    assert [m for m in our_models() if not m.objects.exists()] == []

    make_old(demo, timedelta(hours=2, minutes=4))
    assert services.clean_up() == 0  # A page may still be on its way.
    make_old(demo, timedelta(minutes=2))
    assert services.clean_up() == 1
    assert kept.count() == 2
    assert not Company.objects.filter(pk=demo.pk).exists()
    assert not Entry.objects.filter(company_id=demo.pk).exists()
    for company in Company.objects.all():
        assert problems(company) == []

    assert old.get("/").status_code == 302
    assert "Your copy has closed" in text_of(old.get("/demo"))
    assert current.get("/").status_code == 200


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_a_copy_that_was_never_finished_is_deleted(saved):
    with (
        patch.object(services, "fill", side_effect=RuntimeError),
        pytest.raises(RuntimeError),
    ):
        services.start()
    assert services.clean_up() == 0  # It may still be filling.
    make_old(Demo.objects.get(), timedelta(minutes=11))
    assert services.clean_up() == 1
    assert not Company.objects.exists()


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_the_website_cannot_delete_or_mark_a_real_company(saved):
    real = create_company("Real")
    services.fill(real, tag=".real")
    now = timezone.now()

    def refused(match, action):
        with pytest.raises(DatabaseError, match=match), transaction.atomic():
            action()

    def run(sql):
        with connection.cursor() as cursor:
            cursor.execute(sql, [real.pk])

    refused("permission denied", lambda: run("SELECT remove_company(%s)"))
    refused(
        "Only an empty company",
        lambda: Demo.objects.create(
            company=real, started_at=now, ends_at=now + timedelta(seconds=1)
        ),
    )
    mark = services.reserve(False, services.LASTS)
    refused("permission denied", lambda: Demo.objects.update(company=real))
    refused("permission denied", mark.delete)
    assert protection_problems() == []
    services.clean_up()
    assert problems(real) == []
    assert Entry.objects.filter(company=real).exists()


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_the_last_place_is_given_once(saved, settings):
    """Eight visitors at the same moment, and three places."""
    settings.DEMO_COPIES = 3
    ready = Barrier(8)
    create = Demo.objects.create

    def slowly(**values):
        """Time for the others to count before this one is saved."""
        sleep(0.3)
        return create(**values)

    def one(_):
        ready.wait()
        try:
            return services.reserve(False, services.LASTS)
        except services.NoRoomError:
            return None
        finally:
            connections.close_all()

    with (
        patch.object(Demo.objects, "create", slowly),
        ThreadPoolExecutor(8) as pool,
    ):
        places = list(pool.map(one, range(8)))
    assert sum(place is not None for place in places) == 3
    assert Demo.objects.count() == 3


# Live settings


def test_the_health_page_does_not_wake_the_database(
    client, django_assert_num_queries
):
    with django_assert_num_queries(0):
        assert client.get("/healthz").content == b"ok"


def test_preparing_makes_the_shared_copy_ready(capsys):
    call_command("prepare_live")
    assert "Demo ready" in capsys.readouterr().out
    assert Demo.objects.get().view_only


def test_the_website_never_gets_the_owners_address():
    given = {
        "OWNER_DATABASE_URL": "postgresql://boss:secret@ep-a-pooler.x.test/db"
        "?sslmode=require",
        "WEBSITE_DATABASE_PASSWORD": "a/b+c=",
        "SECRET_KEY": "s",
    }
    with (
        patch.object(start_script, "prepare_user") as user,
        patch.object(start_script.subprocess, "run") as run,
    ):
        known = start_script.prepare(given)
    website = (
        "postgresql://nodslip_app:a%2Fb%2Bc%3D@ep-a.x.test/db?sslmode=require"
    )
    owners = "postgresql://boss:secret@ep-a.x.test/db?sslmode=require"
    user.assert_called_once_with(owners, website, "a/b+c=")
    assert known["DATABASE_URL"] == website
    assert "secret" not in str(known)
    migrate, check = run.call_args_list
    assert migrate.kwargs["env"]["OWNER_DATABASE_URL"] == owners
    assert "secret" not in str(check)
