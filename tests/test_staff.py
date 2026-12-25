"""Departments, details, administrators and invitations."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.db import connections
from django.test import Client
from django.utils import timezone

from history.models import Entry
from people import invitations, services, staff_views
from people.models import (
    Company,
    Department,
    Invitation,
    Person,
    RoleHolder,
)
from people.services import PeopleError
from spending.audit import problems

from .conftest import BOTH, make_company, owner, signed_in
from .test_demo import person_of, text_of
from .test_sign_up import GOOD, typed

pytestmark = pytest.mark.django_db(databases=BOTH)
PASSWORDS = {"password": GOOD, "again": GOOD}


def details_of(studio, **changes):
    return {
        "name": "Efua Nyarko",
        "email": "Efua@studio.test",
        "job_title": "Producer",
        "department": studio.department.pk,
        "manager": studio.manager.pk,
    } | changes


def invited(studio, **changes):
    values = {
        "email": "efua@studio.test",
        "name": "Efua Nyarko",
        "job_title": "Producer",
        "department": studio.department,
        "manager": studio.manager,
    } | changes
    return invitations.invite(studio.admin, **values)


def link(invitation):
    return f"/join/{invitations.token_of(invitation)}"


def test_inviting_and_joining(studio):
    admin = signed_in(studio.admin)
    page = admin.post("/invitations/new", details_of(studio), follow=True)
    found = Invitation.objects.get()
    assert f"http://testserver{link(found)}" in text_of(page)
    assert "Efua Nyarko" in text_of(admin.get("/people"))
    client = Client()
    assert "Join Studio" in text_of(client.get(link(found)))
    answer = client.post(link(found), PASSWORDS, follow=True)
    assert "Welcome to Studio." in text_of(answer)
    person = person_of(client)
    assert person.email == "efua@studio.test"
    assert (person.manager, person.company) == (studio.manager, studio.company)
    assert not person.is_admin
    who = {"username": "efua@studio.test", "password": GOOD}
    assert Client().post("/sign-in", who).url == "/"
    actions = Entry.objects.order_by("-position").values_list("action")[:2]
    assert [action for (action,) in actions] == ["joined", "invited"]
    assert problems(studio.company) == []


def test_a_link_works_once(studio):
    found = invited(studio)
    Client().post(link(found), PASSWORDS)
    other = Client()
    assert "already used" in text_of(other.get(link(found)))
    theirs = {"password": "another long one", "again": "another long one"}
    assert other.post(link(found), theirs).status_code == 404
    assert "_auth_user_id" not in other.session
    assert Person.objects.filter(name="Efua Nyarko").count() == 1


def test_pressing_join_twice(studio):
    found = invited(studio)
    first, second = Client(), Client()
    first.post(link(found), PASSWORDS)
    assert second.post(link(found), PASSWORDS).url == "/"
    assert person_of(second) == person_of(first)
    assert first.get(link(found)).url == "/"


def test_joining_twice_with_an_old_token(studio):
    found = invited(studio)
    client = Client(enforce_csrf_checks=True)
    client.get(link(found))
    old = client.cookies["csrftoken"].value
    form = PASSWORDS | {"csrfmiddlewaretoken": old}
    client.post(link(found), form)
    answer = client.post(link(found), form, follow=True)
    assert "My requests" in text_of(answer)
    assert "out of date" not in text_of(answer)


def test_links_that_do_not_work(studio):
    late = invited(studio)
    Invitation.objects.update(ends_at=timezone.now())
    cancelled = invited(studio, email="b@studio.test")
    invitations.cancel(studio.admin, cancelled)
    renewed = invited(studio, email="c@studio.test")
    old = link(renewed)
    new = link(invitations.renew(studio.admin, renewed))
    assert old != new
    made_up = f"/join/{Invitation.objects.last().code}.abc"
    without = f"/join/{Invitation.objects.last().code}"
    before = Person.objects.count()
    for address in (
        link(late),
        link(cancelled),
        old,
        made_up,
        without,
        f"/join/{uuid4()}.{old.rpartition('.')[2]}",
        "/join/x",
    ):
        client = Client()
        assert client.get(address).status_code == 404, address
        assert client.post(address, PASSWORDS).status_code == 404, address
    assert Person.objects.count() == before
    assert Client().post(new, PASSWORDS).url == "/"


def test_a_weak_password_is_refused(studio):
    found = invited(studio)
    for weak in ("short", "efua nyarko"):
        answer = Client().post(link(found), {"password": weak, "again": weak})
        assert answer.status_code == 422
    assert Invitation.objects.open().count() == 1


def test_someone_who_is_signed_in_must_sign_out_first(studio):
    found = invited(studio)
    admin = signed_in(studio.admin)
    assert "already signed in" in text_of(admin.get(link(found)))
    admin.post(link(found), PASSWORDS)
    assert Invitation.objects.open().count() == 1


def test_an_email_that_joined_elsewhere_meanwhile(studio):
    found = invited(studio, email="adwoa@lantern.test")
    Client().post("/sign-up", typed())
    answer = Client().post(link(found), PASSWORDS)
    assert "already has an account" in text_of(answer)
    assert Person.objects.filter(email="adwoa@lantern.test").count() == 1


def test_inviting_the_same_person_twice(studio):
    first = invited(studio)
    assert invited(studio) == first
    with pytest.raises(PeopleError, match="already invited"):
        invited(studio, job_title="Something else")
    with pytest.raises(PeopleError, match="has an account"):
        invited(studio, email="AMA@studio.test")
    assert Invitation.objects.count() == 1


def test_only_so_many_open_invitations(studio):
    invited(studio)
    with (
        patch.object(invitations, "MOST_OPEN", 1),
        pytest.raises(PeopleError, match="already waiting"),
    ):
        invited(studio, email="b@studio.test")


def test_a_manager_who_left_is_not_given_to_a_newcomer(studio):
    found = invited(studio)
    services.leave(studio.admin, studio.manager)
    Client().post(link(found), PASSWORDS)
    assert Person.objects.get(name="Efua Nyarko").manager is None


def test_an_administrator_who_goes_cannot_use_kept_links(studio):
    services.set_administrator(studio.admin, studio.it, True)
    found = invited(studio)
    services.leave(studio.admin, studio.it)
    assert Client().post(link(found), PASSWORDS).status_code == 404
    services.set_administrator(studio.admin, studio.finance, True)
    found = invited(studio)
    services.set_administrator(studio.admin, studio.finance, False)
    assert Client().post(link(found), PASSWORDS).status_code == 404


def test_these_pages_are_for_administrators_of_the_company(studio):
    rival = make_company("Rival")
    found = invited(studio)
    addresses = [
        "/departments/new",
        "/invitations/new",
        f"/departments/{studio.department.pk}",
        f"/invitations/{found.pk}",
        f"/people/{studio.esi.pk}/details",
    ]
    ama, admin, other = map(signed_in, (studio.ama, studio.admin, rival.admin))
    for address in addresses:
        assert ama.get(address).status_code == 404, address
        assert ama.post(address, {}).status_code == 404, address
        assert admin.get(address).status_code == 200, address
    for address in addresses[2:]:
        assert other.get(address).status_code == 404, address
        assert other.post(address, {"cancel": 1}).status_code == 404, address
    on = f"/people/{studio.esi.pk}/administrator"
    for client in (ama, other):
        assert client.post(on, {"on": "1"}).status_code == 404
    assert not Person.objects.get(pk=studio.esi.pk).is_admin


def test_choices_from_another_company_are_refused(studio):
    rival = make_company("Rival")
    admin = signed_in(studio.admin)
    for change in (
        {"department": rival.department.pk},
        {"manager": rival.manager.pk},
    ):
        answer = admin.post("/invitations/new", details_of(studio, **change))
        assert answer.status_code == 422
    with pytest.raises(PeopleError):
        invited(studio, department=rival.department)
    with pytest.raises(PeopleError):
        invited(studio, manager=rival.manager)
    with pytest.raises(PeopleError):
        services.change_details(
            studio.admin, studio.ama, "Ama", "Tester", rival.department
        )
    assert not Invitation.objects.exists()


def test_departments(studio):
    admin = signed_in(studio.admin)
    assert admin.post("/departments/new", {"name": "Sales"}).url == "/people"
    again = admin.post("/departments/new", {"name": "SALES"})
    assert "already a department" in text_of(again)
    sales = Department.objects.get(name="Sales")
    address = f"/departments/{sales.pk}"
    assert admin.post(address, {"name": "events"}).status_code == 422
    assert admin.post(address, {"name": "SALES"}).status_code == 302
    sales.refresh_from_db()
    assert sales.name == "SALES"
    assert "Head of SALES" in text_of(admin.get("/people"))
    with (
        patch.object(services, "MOST_DEPARTMENTS", 2),
        pytest.raises(PeopleError),
    ):
        services.add_department(studio.admin, "Third")


def test_changing_details(studio):
    sales = services.add_department(studio.admin, "Sales")
    admin = signed_in(studio.admin)
    form = {"name": "Ama B", "job_title": "Lead", "department": sales.pk}
    address = f"/people/{studio.ama.pk}/details"
    assert admin.post(address, form).status_code == 302
    admin.post(address, form)
    studio.ama.refresh_from_db()
    assert (studio.ama.name, studio.ama.department) == ("Ama B", sales)
    entry = Entry.objects.get(action="details changed")
    assert entry.details["from"]["job_title"] == "Tester"
    assert entry.details["to"]["job_title"] == "Lead"


def test_sharing_the_administrator_job(studio):
    admin = signed_in(studio.admin)
    address = f"/people/{studio.it.pk}/administrator"
    admin.post(address, {"on": "1"})
    it = signed_in(studio.it)
    assert it.get("/people").status_code == 200
    own = f"/people/{studio.it.pk}/administrator"
    it.post(own, {"on": "0"})
    assert Person.objects.get(pk=studio.it.pk).is_admin
    admin.post(address, {"on": "0"})
    assert it.get("/people").status_code == 404


def test_a_small_company_while_setting_up(client):
    client.post("/sign-up", typed())
    founder = person_of(client)
    head = f"head:{founder.department_id}"
    for post in ("role:finance_director", "role:chief_executive", head):
        answer = client.post(f"/posts/{post}", {"person": founder.pk})
        assert answer.status_code == 302, post
    assert RoleHolder.objects.filter(person=founder).count() == 2
    form = {
        "name": "Kojo",
        "email": "kojo@lantern.test",
        "job_title": "Driver",
        "department": founder.department_id,
        "manager": founder.pk,
    }
    client.post("/invitations/new", form)
    kojo = Client()
    kojo.post(link(Invitation.objects.get()), PASSWORDS)
    assert person_of(kojo).manager == founder
    done = Entry.objects.filter(action="appointed", actor=founder)
    assert done.count() == 3
    assert problems(founder.company) == []


def test_after_the_first_rules_it_takes_another_administrator(studio):
    with pytest.raises(PeopleError, match="power to approve"):
        invited(studio, manager=studio.admin)
    page = signed_in(studio.admin).get("/invitations/new")
    assert "Admin of Studio, Tester" not in text_of(page)
    services.set_administrator(studio.admin, studio.it, True)
    services.appoint(studio.it, "role:it_lead", studio.admin)
    holder = RoleHolder.objects.get(role="it_lead")
    assert holder.person == studio.admin


def test_someone_without_a_manager_can_be_given_one(studio):
    admin = signed_in(studio.admin)
    post = f"/posts/manager:{studio.chief.pk}"
    assert "Manager of Chief" not in text_of(admin.get("/people"))
    assert admin.get(post).status_code == 200
    answer = admin.post(post, {"person": studio.ama.pk})
    assert "works for them" in text_of(answer)


def test_no_invitations_in_the_demo(studio, settings):
    found = invited(studio)
    settings.DEMO = True
    admin = signed_in(studio.admin)
    for address in (
        "/invitations/new",
        f"/invitations/{found.pk}",
        link(found),
    ):
        assert admin.get(address).status_code == 404, address


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_removing_a_company_removes_its_invitations(saved):
    studio = make_company()
    found = invited(studio)
    Client().post(link(found), PASSWORDS)
    invited(studio, email="b@studio.test")
    owner("SELECT remove_company(%s)", [studio.company.pk])
    assert not Invitation.objects.exists()
    assert not Company.objects.exists()


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_two_people_with_the_same_link_at_the_same_moment(saved):
    """A link that was passed on makes one account, not two."""
    studio = make_company()
    address = link(invited(studio))
    ready = Barrier(2)
    real = invitations.join

    def together(*args):
        ready.wait(20)
        return real(*args)

    def press(password):
        client = Client()
        try:
            form = {"password": password, "again": password}
            client.post(address, form)
            return "_auth_user_id" in client.session
        finally:
            connections.close_all()

    with (
        patch.object(staff_views.invitations, "join", together),
        ThreadPoolExecutor(2) as pool,
    ):
        got_in = list(pool.map(press, [GOOD, "nine purple ladders"]))
    assert sorted(got_in) == [False, True]
    assert Person.objects.filter(email="efua@studio.test").count() == 1
    assert problems(studio.company) == []


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_two_administrators_cannot_remove_each_other(saved):
    studio = make_company()
    services.set_administrator(studio.admin, studio.it, True)
    ready = Barrier(2)

    def remove(pair):
        try:
            ready.wait(20)
            services.set_administrator(*pair, False)
        except PeopleError:
            return False
        finally:
            connections.close_all()
        return True

    pairs = [(studio.admin, studio.it), (studio.it, studio.admin)]
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(remove, pairs)) == [False, True]
    assert Person.objects.filter(is_admin=True).count() == 1
