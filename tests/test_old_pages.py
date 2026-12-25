"""Buttons pressed on a page that is out of date."""

import re

import pytest
from django.test import Client

from spending.models import SpendRequest

from .conftest import BOTH, PASSWORD, person_of, text_of

pytestmark = pytest.mark.django_db(databases=BOTH)
OUT_OF_DATE = "This page was out of date, so nothing was changed."


def token(page):
    return re.search(r'csrfmiddlewaretoken" value="(\w+)"', text_of(page))[1]


def press(client, address, page_token, **data):
    data["csrfmiddlewaretoken"] = page_token
    return client.post(address, data, follow=True)


def sign_in(client, person):
    who = {"username": person.email, "password": PASSWORD}
    return press(client, "/sign-in", token(client.get("/sign-in")), **who)


@pytest.fixture
def browser(studio):
    """Unlike other tests, this checks the hidden token in each form."""
    client = Client(enforce_csrf_checks=True)
    sign_in(client, studio.ama)
    return client


def test_an_old_tab_changes_nothing_and_says_so(browser, studio):
    old = token(browser.get("/requests/new"))
    press(browser, "/sign-out", old)
    sign_in(browser, studio.ama)  # A new token.
    answer = press(browser, "/requests/new", old, title="From an old tab")
    assert answer.status_code == 200
    assert OUT_OF_DATE in text_of(answer)
    assert not SpendRequest.objects.exists()
    # The page it returns to works.
    answer = press(browser, "/sign-out", token(answer))
    assert "Sign in" in text_of(answer)
    assert "_auth_user_id" not in browser.session


def test_another_website_still_cannot_press_a_button(browser):
    person = person_of(browser)
    answer = browser.post(
        "/sign-out", headers={"origin": "https://elsewhere.test"}
    )
    assert answer.status_code == 302
    assert person_of(browser) == person


def test_the_return_address_stays_on_this_site(browser):
    for referer, back in [
        ("https://elsewhere.test/budgets", "/"),
        ("http://testserver/budgets?x=1", "/budgets?x=1"),
        ("http://testserver//elsewhere.test", "/elsewhere.test"),
        ("", "/"),
    ]:
        answer = browser.post("/away", headers={"referer": referer})
        assert answer.url == back


def test_a_check_while_typing_fails_quietly(browser):
    answer = browser.post("/requests/route", headers={"hx-request": "true"})
    assert answer.status_code == 403
    assert answer.content == b""


def test_an_old_sign_in_page_can_be_used_again(studio):
    client = Client(enforce_csrf_checks=True)
    page = client.get("/sign-in")
    who = {"username": "ama@studio.test", "password": PASSWORD}
    answer = press(client, "/sign-in", "x" * 64, **who)
    assert "Sign in" in text_of(answer)
    assert OUT_OF_DATE in text_of(answer)
    assert page.status_code == 200
    answer = press(client, "/sign-in", token(answer), **who)
    assert "My requests" in text_of(answer)
