"""Buttons pressed on a page that is out of date."""

import re

import pytest
from django.test import Client

from demo.models import Demo
from spending.models import SpendRequest

from .conftest import BOTH, PASSWORD
from .test_demo import person_of, text_of

pytestmark = pytest.mark.django_db(databases=BOTH)
OUT_OF_DATE = "This page was out of date, so nothing was changed."


@pytest.fixture
def browser(settings):
    """Unlike other tests, this checks the hidden token in each form."""
    settings.DEMO = True
    settings.LOGIN_URL = "demo"
    return Client(enforce_csrf_checks=True)


def token(page):
    return re.search(r'csrfmiddlewaretoken" value="(\w+)"', text_of(page))[1]


def press(client, address, page_token, **data):
    data["csrfmiddlewaretoken"] = page_token
    return client.post(address, data, follow=True)


def test_pressing_try_the_demo_twice_opens_the_first_copy(browser):
    """Also the Back button, and a second tab with the first page."""
    old = token(browser.get("/demo"))
    press(browser, "/demo/begin", old)
    copy = person_of(browser).company_id
    answer = press(browser, "/demo/begin", old)
    assert answer.status_code == 200
    assert "My requests" in text_of(answer)
    assert OUT_OF_DATE not in text_of(answer)
    assert person_of(browser).company_id == copy
    assert Demo.objects.count() == 1


def test_the_first_page_is_not_kept_for_the_back_button(browser):
    assert "no-store" in browser.get("/demo")["Cache-Control"]


def test_an_old_tab_changes_nothing_and_says_so(browser):
    press(browser, "/demo/begin", token(browser.get("/demo")))
    old = token(browser.get("/"))
    person = browser.get("/").context["demo_people"][0][0]
    press(browser, "/demo/switch", old, person=person.pk)  # A new token.
    before = SpendRequest.objects.count()
    answer = press(browser, "/requests/new", old, title="From an old tab")
    assert answer.status_code == 200
    assert OUT_OF_DATE in text_of(answer)
    assert SpendRequest.objects.count() == before
    # The page it returns to works.
    answer = press(browser, "/demo/leave", token(answer))
    assert "Try the demo" in text_of(answer)


def test_another_website_still_cannot_press_a_button(browser):
    press(browser, "/demo/begin", token(browser.get("/demo")))
    person = person_of(browser)
    answer = browser.post(
        "/demo/leave",
        headers={"origin": "https://elsewhere.test"},
    )
    assert answer.status_code == 302
    assert person_of(browser) == person


def test_the_return_address_stays_on_this_site(browser):
    press(browser, "/demo/begin", token(browser.get("/demo")))
    for referer, back in [
        ("https://elsewhere.test/budgets", "/"),
        ("http://testserver/budgets?x=1", "/budgets?x=1"),
        ("http://testserver//elsewhere.test", "/elsewhere.test"),
        ("", "/"),
    ]:
        answer = browser.post("/away", headers={"referer": referer})
        assert answer.url == back


def test_a_check_while_typing_fails_quietly(browser):
    press(browser, "/demo/begin", token(browser.get("/demo")))
    answer = browser.post("/requests/route", headers={"hx-request": "true"})
    assert answer.status_code == 403
    assert answer.content == b""


def test_an_old_sign_in_page_can_be_used_again(settings, studio):
    settings.DEMO = False
    client = Client(enforce_csrf_checks=True)
    page = client.get("/sign-in")
    who = {"username": "ama@studio.test", "password": PASSWORD}
    answer = press(client, "/sign-in", "x" * 64, **who)
    assert "Sign in" in text_of(answer)
    assert OUT_OF_DATE in text_of(answer)
    assert page.status_code == 200
    answer = press(client, "/sign-in", token(answer), **who)
    assert "My requests" in text_of(answer)
