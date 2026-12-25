"""What each person can see and do through the website."""

import re
from uuid import uuid4

import pytest
from django.urls import get_resolver, reverse

from people.forms import TRIES
from spending import services
from spending.models import SpendRequest, Supplier

from .conftest import (
    BOTH,
    PASSWORD,
    draft,
    make_company,
    sent,
    signed_in,
    soon,
)

pytestmark = pytest.mark.django_db(databases=BOTH)
YES = {"outcome": "approved", "revision": 1, "step": 1}
NO = YES | {"outcome": "refused"}


def page(request, name="request"):
    return reverse(name, args=[request.pk])


def filled(**changes):
    return {
        "key": uuid4(),
        "title": "Cable covers",
        "supplier": "Brightwell",
        "category": "equipment",
        "amount_pesewas": "GH₵ 1,420.50",
        "needed_on": soon().isoformat(),
        "reason": "People tripped twice.",
    } | changes


PUBLIC = {
    "join",
    "reset",
    "forgot",
    "confirm-email",
    "sign-in",
    "sign-up",
    "sign-out",
    "requests",
    "privacy",
    "demo",
    "health",
}


def test_every_page_needs_a_signed_in_person(client):
    for pattern in get_resolver().url_patterns:
        if pattern.name in PUBLIC:
            continue
        kinds = {"<uuid:": uuid4(), "<int:": 1, "<str:": "role:it_lead"}
        text = str(pattern.pattern)
        args = [value for kind, value in kinds.items() if kind in text]
        address = reverse(pattern.name, args=args)
        for send in (client.get, client.post):
            answer = send(address)
            assert answer.status_code == 302, address
            assert answer.url.startswith("/sign-in"), address


def test_signing_in(client, studio):
    who = {"username": " AMA@studio.test ", "password": PASSWORD}
    assert client.post("/sign-in", who).url == "/"
    assert "Ama of Studio" in client.get("/").content.decode()


def test_people_who_left_cannot_sign_in(client, studio):
    studio.ama.is_active = False
    studio.ama.save()
    who = {"username": "ama@studio.test", "password": PASSWORD}
    assert "do not match" in client.post("/sign-in", who).content.decode()


def test_guessing_passwords_is_slowed_down(client, studio):
    who = {"username": "ama@studio.test", "password": "wrong"}
    for _ in range(TRIES):
        client.post("/sign-in", who)
    who["password"] = PASSWORD
    assert "Too many" in client.post("/sign-in", who).content.decode()


def test_sending_from_the_form(studio):
    client = signed_in(studio.ama)
    answer = client.post("/requests/new", filled(send="1"), follow=True)
    text = answer.content.decode()
    assert "NS-0001 was sent." in text
    assert "GH₵\u00a01,420.50" in text
    assert "Manager of Studio" in text
    assert SpendRequest.objects.get().amount_pesewas == 1420_50


def test_sending_the_same_form_twice(studio):
    client = signed_in(studio.ama)
    form = filled(send="1")
    first = client.post("/requests/new", form)
    second = client.post("/requests/new", form)
    assert first.url == second.url
    assert SpendRequest.objects.count() == 1


def test_a_draft_needs_only_a_title(studio):
    client = signed_in(studio.ama)
    only = {"key": uuid4(), "title": "Something", "amount_pesewas": ""}
    assert client.post("/requests/new", only).status_code == 302
    only["title"] = ""
    assert client.post("/requests/new", only).status_code == 422


def test_what_was_typed_survives_a_mistake(studio):
    client = signed_in(studio.ama)
    answer = client.post(
        "/requests/new", filled(send="1", amount_pesewas="lots")
    )
    text = answer.content.decode()
    assert answer.status_code == 422
    assert "Enter an amount in numbers" in text
    assert 'value="lots"' in text
    assert "People tripped twice." in text
    assert not SpendRequest.objects.exists()


def test_a_draft_can_be_finished_later(studio):
    client = signed_in(studio.ama)
    client.post("/requests/new", filled(title="Half"))
    saved = SpendRequest.objects.get()
    assert (
        'value="1420.50"' in client.get(page(saved, "edit")).content.decode()
    )
    client.post(page(saved, "edit"), filled(title="Whole", send="1"))
    saved.refresh_from_db()
    assert (saved.title, saved.status) == ("Whole", "waiting")


def test_a_forged_key_cannot_reach_another_draft(studio):
    theirs = draft(studio.esi, title="Private")
    client = signed_in(studio.ama)
    client.post("/requests/new", filled(key=theirs.pk, title="Mine now"))
    theirs.refresh_from_db()
    assert theirs.title == "Private"
    assert client.post(page(theirs, "edit"), filled()).status_code == 404
    assert client.post(page(theirs, "delete")).status_code == 404


@pytest.mark.parametrize(
    "who, status",
    [("ama", 200), ("manager", 200), ("esi", 404), ("chief", 404)],
)
def test_who_can_open_a_sent_request(studio, who, status):
    client = signed_in(getattr(studio, who))
    assert client.get(page(sent(studio.ama))).status_code == status


def test_a_draft_is_private_even_from_the_manager(studio):
    client = signed_in(studio.manager)
    assert client.get(page(draft(studio.ama))).status_code == 404


def test_another_company_sees_nothing(studio):
    request = sent(studio.ama)
    rival = make_company("Rival")
    for person in (rival.chief, rival.manager, rival.ama):
        client = signed_in(person)
        assert client.get(page(request)).status_code == 404
        answer = client.post(
            page(request, "decide"),
            YES,
        )
        assert answer.status_code == 404


def test_the_decider_can_still_open_it_after_a_change_of_team(studio):
    request = sent(studio.ama)
    services.decide(studio.manager, request, "approved")
    studio.ama.manager = studio.other
    studio.ama.save()
    client = signed_in(studio.manager)
    assert client.get(page(request)).status_code == 200


def test_deciding_from_the_inbox(studio):
    request = sent(studio.ama)
    client = signed_in(studio.manager)
    assert request.title in client.get("/to-decide").content.decode()
    no_reason = client.post(
        page(request, "decide"),
        NO,
    )
    assert no_reason.status_code == 422
    assert "Give a reason" in no_reason.content.decode()
    client.post(
        page(request, "decide"),
        {
            "outcome": "refused",
            "revision": 1,
            "step": 1,
            "reason": "Too soon.",
        },
    )
    assert "Nothing is waiting" in client.get("/to-decide").content.decode()
    seen = signed_in(studio.ama).get(page(request)).content.decode()
    assert "Too soon." in seen


def test_your_own_request_has_no_buttons_and_refuses_you(studio):
    request = sent(studio.ama)
    client = signed_in(studio.ama)
    assert "Your decision" not in client.get(page(request)).content.decode()
    answer = client.post(
        page(request, "decide"),
        YES,
    )
    assert "your own request" in answer.content.decode()
    request.refresh_from_db()
    assert request.status == "waiting"


def test_nothing_changes_on_a_plain_link(studio):
    request = sent(studio.ama)
    client = signed_in(studio.ama)
    for name in ["withdraw", "delete", "decide"]:
        assert client.get(page(request, name)).status_code == 405


def test_the_route_is_shown_while_typing(studio):
    client = signed_in(studio.ama)
    small = client.post("/requests/route", {"amount_pesewas": "500"})
    text = small.content.decode()
    assert "Manager of Studio" in text
    assert "Head of Studio" not in text
    assert "fill in the supplier, type" in text
    large = client.post("/requests/route", filled(amount_pesewas="500.01"))
    text = large.content.decode()
    assert "Head of Studio" in text
    assert "Finance of Studio" in text  # A supplier not used before.
    assert "fill in" not in text
    assert "<html" not in text
    assert not SpendRequest.objects.exists()
    assert not Supplier.objects.exists()


@pytest.mark.parametrize("amount", ["", "lots", "-5", "9" * 40, "1.234"])
def test_a_half_typed_amount_still_shows_a_route(studio, amount):
    client = signed_in(studio.ama)
    form = {"amount_pesewas": amount, "category": "nonsense"}
    answer = client.post("/requests/route", form)
    assert answer.status_code == 200
    assert "Manager of Studio" in answer.content.decode()


def test_checking_the_route_without_scripts(studio):
    client = signed_in(studio.ama)
    answer = client.post(
        "/requests/new", filled(check="1", amount_pesewas="7,800")
    )
    text = answer.content.decode()
    assert answer.status_code == 200
    assert "Head of Studio" in text
    assert 'value="7,800"' in text
    assert "People tripped twice." in text
    assert not SpendRequest.objects.exists()


def test_everyone_on_the_route_can_read_it_but_waits_their_turn(studio):
    request = sent(studio.ama, amount_pesewas=900_00)
    for person in (studio.head, studio.finance):
        client = signed_in(person)
        text = client.get(page(request)).content.decode()
        assert request.title in text
        assert "Your decision" not in text
        assert (
            "Nothing is waiting" in client.get("/to-decide").content.decode()
        )
    assert signed_in(studio.esi).get(page(request)).status_code == 404


def test_an_answer_for_two_steps_says_so(studio):
    request = sent(studio.head, amount_pesewas=900_00)
    text = signed_in(studio.chief).get(page(request)).content.decode()
    assert "each step you hold: Manager, Department head." in text


def test_the_rules_page(studio):
    text = signed_in(studio.esi).get("/rules").content.decode()
    assert "Version 1" in text
    assert "Above GH₵\u00a05,000, two different people" in text
    assert "Above GH₵\u00a05,000, up to GH₵\u00a025,000" in text
    assert "Director of Studio" in text


def test_typed_text_cannot_become_part_of_the_page(studio):
    request = sent(studio.ama, title="<script>x</script>", reason="<b>hi")
    text = signed_in(studio.ama).get(page(request)).content.decode()
    assert "<script" not in text
    assert "<b>" not in text


def test_pages_allow_only_our_own_files(studio):
    answer = signed_in(studio.ama).get("/")
    assert "default-src 'self'" in answer["Content-Security-Policy"]
    text = answer.content.decode()
    assert not re.search(r"""(src|href)=["']https?:""", text)
    assert "style=" not in text


@pytest.mark.parametrize(
    "who, address, queries",
    [("ama", "/", 16), ("manager", "/to-decide", 14)],
)
def test_a_list_costs_the_same_however_long(
    studio, django_assert_num_queries, who, address, queries
):
    client = signed_in(getattr(studio, who))
    for _ in range(3):
        sent(studio.ama)
    client.get(address)  # The first visit also looks for clean-up.
    with django_assert_num_queries(queries):
        client.get(address)
    for _ in range(5):
        sent(studio.ama)
    with django_assert_num_queries(queries):
        client.get(address)
