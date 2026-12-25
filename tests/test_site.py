"""Pages without an account, the sample company and the live start."""

from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.db import connection
from django.utils import timezone

from people.models import Company, Person
from people.services import create_company
from scripts import start as start_script
from spending.audit import problems
from spending.management.commands import prepare_live
from spending.routes import board
from spending.sample import COMPANY, fill
from spending.services import decide

from .conftest import BOTH, signed_in, text_of

pytestmark = pytest.mark.django_db(databases=BOTH)
SOUND = "Sound desk for the spring launch"
LIGHTS = "Stage lights for the spring launch"


def test_the_first_page_leads_to_an_account(client):
    page = client.get("/")
    assert page.status_code == 200
    for address in ("/sign-up", "/sign-in", "/privacy"):
        assert f'href="{address}"' in text_of(page)
        assert client.get(address).status_code == 200
    # Uptime checks and link previews ask only for the headers.
    assert client.head("/").status_code == 200
    # The Back button must not show it again after signing in.
    assert "no-store" in page["Cache-Control"]


def test_staff_see_their_own_requests_there(studio):
    assert "My requests" in text_of(signed_in(studio.ama).get("/"))


def test_a_link_to_a_request_is_kept_while_signing_in(client):
    answer = client.get("/to-decide")
    assert answer.url == "/sign-in?next=/to-decide"


def test_the_old_demo_address_leads_to_the_first_page(client):
    assert client.get("/demo").url == "/"
    assert client.post("/demo/begin").status_code == 404


def test_the_health_page_does_not_wake_the_database(
    client, django_assert_num_queries
):
    with django_assert_num_queries(0):
        assert client.get("/healthz").content == b"ok"


def test_sessions_that_ended_are_forgotten(client):
    ended = timezone.now() - timedelta(minutes=1)
    Session.objects.create(session_key="old", expire_date=ended)
    Session.objects.create(
        session_key="new", expire_date=ended + timedelta(days=1)
    )
    cache.delete("closed-companies")
    client.get("/sign-in")
    keys = Session.objects.values_list("session_key", flat=True)
    assert list(keys) == ["new"]


def test_nothing_of_the_demo_is_left_in_the_database():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT proname FROM pg_proc WHERE proname LIKE '%%demo%%'"
            " UNION SELECT tablename FROM pg_tables"
            " WHERE tablename LIKE '%%demo%%'",
            [],
        )
        assert cursor.fetchall() == []


# The sample company, for development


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
def test_the_sample_company_works_on_any_day(day):
    """Money for one of two requests, whenever it is made."""
    moment = datetime.fromisoformat(f"{day}T10:00:00+00:00")
    with patch("django.utils.timezone.now", return_value=moment):
        company = create_company(COMPANY)
        fill(company)
        maame = Person.objects.get(company=company, name="Maame Ofori")
        efua = Person.objects.get(company=company, name="Efua Sarpong")
        requests = {r.title: r for r in board(maame).mine}
        assert set(requests) == {LIGHTS, SOUND}
        for title in (LIGHTS, SOUND):
            step = requests[title].steps.get(role="finance_lead")
            decide(maame, requests[title], "approved", step=step.position)
        requests[LIGHTS].refresh_from_db()
        assert requests[LIGHTS].status == "approved"
        assert [r.title for r in board(efua).mine] == [SOUND]
        assert problems(company) == []


def test_sample_people_never_reach_a_live_site(settings):
    settings.DEBUG = False
    with pytest.raises(CommandError, match="development only"):
        call_command("seed")
    assert not Company.objects.exists()


# The start of the live site


def test_a_live_site_checks_the_history_first(capsys):
    call_command("prepare_live")
    assert "cannot change the history" in capsys.readouterr().out
    assert not Company.objects.exists()  # A real site starts empty.
    with (
        patch.object(prepare_live, "protection_problems", lambda: ["Bad."]),
        pytest.raises(CommandError, match="Bad."),
    ):
        call_command("prepare_live")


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
