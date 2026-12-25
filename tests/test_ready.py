"""Copies made in advance, so the demo opens at once."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event, Thread
from threading import enumerate as threads
from unittest.mock import patch

import pytest
from django.db import DatabaseError, connection, connections, transaction
from django.test import Client
from django.utils import timezone

from demo import ready, services
from demo.models import Demo
from people.models import Company, Person
from spending.audit import problems

from .conftest import BOTH
from .test_demo import make_old, person_of, text_of, visitor

pytestmark = pytest.mark.django_db(databases=BOTH)


@pytest.fixture(autouse=True)
def demo_site(settings):
    settings.DEMO = True
    settings.LOGIN_URL = "demo"
    settings.VISITOR_ADDRESS_HEADER = ""


def background():
    """Wait for the thread that makes copies."""
    for thread in threads():
        if thread.name == "demo-copies":
            thread.join(60)
            assert not thread.is_alive()


def test_a_visitor_gets_the_waiting_copy_for_two_hours():
    made = services.start(waiting=True)
    client = visitor()
    assert person_of(client).company_id == made.pk
    assert Demo.objects.count() == 1  # Nothing was built for this visitor.
    made.refresh_from_db()
    assert not made.waiting
    assert made.ends_at - made.started_at == services.LASTS
    assert abs(made.started_at - timezone.now()) < timedelta(minutes=1)
    assert "Your private copy" in text_of(client.get("/"))
    assert problems(made.company) == []


def test_a_copy_is_given_out_once_and_the_oldest_goes_first():
    first, second = (services.start(waiting=True) for _ in range(2))
    assert ready.take() == first
    assert ready.take() == second
    assert ready.take() is None


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_running_shared_old_and_unfinished_copies_are_not_given_out(saved):
    services.start()
    services.shared()
    old = services.start(waiting=True)
    make_old(old, services.READY_LASTS)
    services.reserve(False, services.LASTS, waiting=True)
    assert ready.count() == 0
    assert ready.take() is None


def test_waiting_copies_use_the_same_places(settings):
    """The limit is on everything stored, whoever it is for."""
    settings.DEMO_COPIES = 1
    services.start(waiting=True)
    with pytest.raises(services.NoRoomError):
        services.start(waiting=True)
    first, second = visitor(), visitor()
    assert "Your private copy" in text_of(first.get("/"))
    assert "for looking only" in text_of(second.get("/"))


def test_the_website_cannot_give_a_copy_more_time():
    running, waiting = services.start(), services.start(waiting=True)
    for sql in (
        "UPDATE demo_demo SET ends_at = ends_at + interval '1 day'",
        "UPDATE demo_demo SET waiting = true",
    ):
        with (
            pytest.raises(DatabaseError, match="permission denied"),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(sql)
    before = running.ends_at
    assert ready.take() == waiting
    running.refresh_from_db()
    assert running.ends_at == before


def test_a_real_company_cannot_be_marked_as_waiting(studio):
    demo = services.reserve(False, services.LASTS)
    with (
        pytest.raises(DatabaseError, match="Only an empty company"),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        # As a new row, which is all the website may add.
        cursor.execute(
            "INSERT INTO demo_demo"
            " (company_id, started_at, ends_at, view_only, waiting)"
            " VALUES (%s, now(), now() + interval '1 hour', false, true)",
            [studio.ama.company_id],
        )
    assert Demo.objects.get() == demo


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_two_visitors_never_get_the_same_copy(saved):
    """The second asks while the first is still being served."""
    made = {services.start(waiting=True).pk for _ in range(2)}
    second_done = Event()

    def second():
        try:
            return ready.take().pk
        finally:
            second_done.set()
            connections.close_all()

    with ThreadPoolExecutor(1) as pool:
        with transaction.atomic():
            first = ready.take().pk
            other = pool.submit(second)
            # It takes the next copy, and does not wait for this one.
            assert second_done.wait(10)
        assert {first, other.result()} == made


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_copies_are_made_while_someone_reads_the_first_page(saved, settings):
    settings.DEMO_READY = 2
    client = Client()
    assert client.get("/demo").status_code == 200
    background()
    assert ready.count() == 2
    client.post("/demo/begin")
    background()
    assert ready.count() == 2  # One was given out, and one was made.
    assert Demo.objects.count() == 3
    for company in Company.objects.all():
        assert problems(company) == []


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_a_quick_visitor_waits_for_the_copy_being_made(saved, settings):
    """Two copies at once would make both of them slower."""
    settings.DEMO_READY = 1
    begun, carry_on = Event(), Event()
    fill = services.fill

    def slowly(*args, **kwargs):
        begun.set()
        assert carry_on.wait(30)
        fill(*args, **kwargs)

    def press():
        try:
            answers.append(ready.start_for(""))
        finally:
            connections.close_all()

    answers = []
    with patch.object(services, "fill", slowly):
        ready.refill()
        ready.refill()  # Does nothing while the first is working.
        assert begun.wait(30)
        presser = Thread(target=press)
        presser.start()
        carry_on.set()
        presser.join(60)
        background()
    [demo] = answers
    assert not demo.waiting
    assert not demo.view_only


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_a_failure_in_the_background_does_not_stop_the_demo(
    saved, settings, caplog
):
    settings.DEMO_READY = 1
    with patch.object(services, "fill", side_effect=RuntimeError("Broken")):
        ready.refill()
        background()
    assert "could not be made in advance" in caplog.text
    assert not ready.working
    settings.DEMO_READY = 0
    assert "Your private copy" in text_of(visitor().get("/"))
    settings.DEMO_READY = 1
    ready.refill()
    background()
    assert ready.count() == 1


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_waiting_copies_nobody_used_are_deleted(saved):
    demo = services.start(waiting=True)
    make_old(demo, services.READY_LASTS + timedelta(minutes=6))
    assert services.clean_up() == 1
    assert not Person.objects.exists()


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_the_older_site_can_still_add_copies_during_an_update(saved):
    """It does not know the new column, so the database fills it in."""
    company = services.create_company("Older")
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO demo_demo (company_id, started_at, ends_at,"
            " view_only) VALUES (%s, now(), now() + interval '1 hour', false)",
            [company.pk],
        )
    assert Demo.objects.get().waiting is False
