"""Whole journeys in a real browser, with several people in turn.

Uses the Chrome that is already installed.
"""

import os
from base64 import b64decode

import pytest
from django.utils import timezone
from playwright.sync_api import Error, expect, sync_playwright

from people.models import Person, RoleHolder
from spending import services
from spending.audit import problems
from spending.budgets import Quarter
from spending.purchases import LARGEST_FILE

from .conftest import (
    BOTH,
    PASSWORD,
    PNG,
    bought,
    make_company,
    sent,
    signed_in,
    soon,
)
from .test_setup import founded, holds_everything, joined

pytestmark = pytest.mark.django_db(databases=BOTH, transaction=True)

# Milliseconds. A busy computer can take many seconds to show a page.
PATIENCE = 30_000
expect.set_options(timeout=PATIENCE)
SIZES = {"desktop": (1280, 800), "phone": (375, 812)}


def warm_up(browser, address, tries=3):
    """Load one small file before the tests begin.

    On a busy computer, Chrome sometimes drops the first page it is
    asked for after starting. The tests themselves never try again.
    """
    page = browser.new_page()
    try:
        page.goto(f"{address}/static/icon.svg")
    except Error:
        if tries == 1:
            raise
        warm_up(browser, address, tries - 1)
    finally:
        page.close()


@pytest.fixture(scope="module")
def chrome(live_server):
    # Playwright keeps an event loop running in this thread, which
    # Django would otherwise refuse to use the database from.
    os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "1"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        warm_up(browser, live_server.url)
        yield browser
        browser.close()
    del os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"]


@pytest.fixture
def studio(saved):
    return make_company()


@pytest.fixture
def visit(chrome, live_server):
    """Open the site as one person, each with their own cookies."""
    contexts = []

    def as_person(name, size="desktop", through_the_form=False, **options):
        width, height = SIZES[size]
        context = chrome.new_context(
            base_url=live_server.url,
            viewport={"width": width, "height": height},
            locale="en-GB",
            **options,
        )
        contexts.append(context)
        page = context.new_page()
        page.set_default_timeout(PATIENCE)
        if through_the_form:
            page.goto("/sign-in")
            page.get_by_label("Email").fill(f"{name}@studio.test")
            page.get_by_label("Password").fill(PASSWORD)
            page.get_by_role("button", name="Sign in").click()
        else:
            person = Person.objects.get(email=f"{name}@studio.test")
            cookie = signed_in(person).cookies["sessionid"].value
            context.add_cookies(
                [
                    {
                        "name": "sessionid",
                        "value": cookie,
                        "url": live_server.url,
                    }
                ]
            )
            page.goto("/")
        expect(page.get_by_role("heading", level=1)).to_have_text(
            "My requests"
        )
        return page

    yield as_person
    for context in contexts:
        context.close()


def fill(page):
    page.get_by_role("link", name="New request").click()
    page.get_by_label("What is it for?").fill("Stage lights")
    page.get_by_label("Supplier").fill("Brightwell Hire")
    page.get_by_label("Type").select_option("Equipment")
    page.get_by_label("Amount in cedis").fill("480")
    page.get_by_label("Needed by").fill(soon().isoformat())
    page.get_by_label("Why is it needed?").fill("The hall has none.")


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("scripts", [True, False])
def test_ask_and_approve(studio, visit, size, scripts):
    ama = visit("ama", size, True, java_script_enabled=scripts)
    fill(ama)
    ama.get_by_role("button", name="Send request").click()
    expect(ama.get_by_role("status")).to_have_text("NS-0001 was sent.")

    manager = visit("manager", size, java_script_enabled=scripts)
    manager.get_by_role("link", name="To decide 1").click()
    manager.get_by_role("link", name="Stage lights").click()
    manager.get_by_role("button", name="Approve").click()
    expect(manager.get_by_role("status")).to_have_text("You approved NS-0001.")

    ama.reload()
    expect(ama.locator(".status")).to_have_text("Approved")
    expect(ama.locator(".history li")).to_have_count(2)
    assert problems(studio.company) == []


@pytest.mark.parametrize("size", SIZES)
def test_no_page_is_wider_than_the_screen(studio, visit, size):
    request = sent(studio.ama, title="A" * 120, amount_pesewas=30_000_00)
    paid = bought(studio.ama, title="B" * 120, needed_on=soon())
    studio.manager.is_admin = True
    studio.manager.save()
    RoleHolder.objects.filter(role="finance_lead").update(
        person=studio.manager
    )
    page = visit("manager", size)
    for address in [
        "/",
        "/to-decide",
        "/requests/new",
        "/rules",
        "/away",
        "/budgets",
        f"/budgets/{studio.department.pk}/2027-1",
        "/people",
        f"/people/{studio.ama.pk}",
        "/posts/role:it_lead",
        f"/requests/{request.pk}",
        f"/requests/{paid.pk}",
        "/purchases",
        "/purchases?show=open",
        "/reports",
        f"/reports?period={soon().year}",
        "/account",
    ]:
        assert page.goto(address).ok, address
        extra = page.evaluate(
            "document.documentElement.scrollWidth - innerWidth"
        )
        assert extra <= 0, address


def a_photo(page, width=3000, height=2400):
    """A noisy picture, so that it is as large as a real photo."""
    data = page.evaluate(
        """([width, height]) => {
            const canvas = document.createElement("canvas");
            [canvas.width, canvas.height] = [width, height];
            const paper = canvas.getContext("2d");
            const image = paper.createImageData(width, height);
            for (let i = 0; i < image.data.length; i++)
                image.data[i] = i % 4 === 3 ? 255 : Math.random() * 60 + 150;
            paper.putImageData(image, 0, 0);
            return canvas.toDataURL("image/jpeg", 0.95).split(",")[1];
        }""",
        [width, height],
    )
    return b64decode(data)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("scripts", [True, False])
def test_buying_a_receipt_and_the_check(studio, visit, size, scripts):
    request = sent(studio.ama)
    services.decide(studio.manager, request, "approved")
    ama = visit("ama", size, java_script_enabled=scripts)
    ama.goto(f"/requests/{request.pk}")
    if scripts:
        photo = a_photo(ama)
        assert len(photo) > LARGEST_FILE
        ama.get_by_label("Receipt").set_input_files(
            {"name": "IMG 1.JPG", "mimeType": "image/jpeg", "buffer": photo}
        )
    ama.get_by_label("What it cost").fill("400")
    ama.get_by_role("button", name="Record purchase").click()
    expect(ama.get_by_role("status")).to_contain_text("Recorded")
    if not scripts:
        ama.get_by_label("Add a receipt").set_input_files(
            {"name": "IMG 1.jpg", "mimeType": "image/png", "buffer": PNG}
        )
        ama.get_by_role("button", name="Add receipt").click()
    expect(ama.get_by_role("link", name="IMG 1.jpg")).to_be_visible()

    finance = visit("finance", size, java_script_enabled=scripts)
    finance.get_by_role("link", name="Purchases 1").click()
    finance.get_by_role("link", name="Cable covers").click()
    finance.get_by_label("What is missing").fill("Which shop?")
    finance.get_by_role("button", name="Send back").click()

    ama.goto("/")
    expect(ama.locator(".alert")).to_contain_text("sent this purchase back")
    ama.get_by_role("link", name="Cable covers").click()
    ama.get_by_text("Correct the purchase").click()
    ama.get_by_label("Note for finance").fill("The one on the corner.")
    ama.get_by_role("button", name="Save correction").click()

    finance.goto(f"/requests/{request.pk}")
    finance.get_by_role("button", name="It is right").click()
    expect(finance.get_by_role("status")).to_contain_text("is checked")
    finance.goto("/reports?period=" + Quarter.of(soon()).key)
    expect(finance.locator(".figures")).to_contain_text("400")
    assert problems(studio.company) == []


def test_asking_with_the_keyboard_alone(studio, visit):
    page = visit("ama")
    page.goto("/requests/new")
    page.get_by_label("What is it for?").focus()
    page.keyboard.type("Stage lights")
    page.keyboard.press("Tab")
    page.keyboard.type("Brightwell Hire")
    page.keyboard.press("Tab")
    page.keyboard.type("Equipment")
    page.keyboard.press("Tab")
    page.keyboard.type("7800")
    page.keyboard.press("Tab")
    # The same whether the computer writes the day or month first.
    page.keyboard.type(f"1111{soon().year + 1}")
    for _ in range(6):
        if page.evaluate("document.activeElement.name") == "reason":
            break
        page.keyboard.press("Tab")
    page.keyboard.type("The hall has none.")
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")
    expect(page.get_by_role("status")).to_have_text("NS-0001 was sent.")


def test_the_route_follows_what_is_typed(studio, visit):
    page = visit("ama")
    page.goto("/requests/new")
    route = page.locator("#route .route li")
    expect(route).to_have_count(2)
    amount = page.get_by_label("Amount in cedis")
    amount.fill("7800")
    expect(route).to_have_count(4)
    page.get_by_label("Type").select_option("Software")
    expect(route).to_have_count(5)
    expect(page.locator("#route")).to_contain_text("IT lead: software")
    amount.fill("20")
    expect(route).to_have_count(3)
    expect(amount).to_be_focused()


def test_a_question_a_change_and_a_deputy(studio, visit):
    request = sent(studio.ama)
    today = timezone.localdate().isoformat()

    manager = visit("manager", "phone")
    manager.goto(f"/requests/{request.pk}")
    manager.get_by_label("Reason or question").fill("Why so many?")
    manager.get_by_role("button", name="Ask a question").click()
    expect(manager.locator(".route")).to_contain_text("Waiting for a reply")
    manager.get_by_role("link", name="Away").click()
    manager.get_by_label("Who can answer?").select_option(
        label="Esi of Studio, Tester"
    )
    manager.get_by_label("First day").fill(today)
    manager.get_by_label("Last day").fill(today)
    manager.get_by_role("button", name="Name deputy").click()
    expect(manager.get_by_role("status")).to_contain_text("Esi of Studio")

    ama = visit("ama", "phone")
    ama.get_by_role("link", name="Cable covers").click()
    ama.get_by_label("Your reply").fill("One for each door.")
    ama.get_by_role("button", name="Send reply").click()
    expect(ama.get_by_role("status")).to_have_text("Your reply was sent.")
    ama.get_by_role("link", name="Change request").click()
    ama.get_by_label("Amount in cedis").fill("380")
    ama.get_by_role("button", name="Send changes").click()
    expect(ama.locator(".history")).to_contain_text("380.00")

    esi = visit("esi", "phone")
    esi.get_by_role("link", name="To decide 1").click()
    expect(esi.locator(".alert")).to_contain_text("who is away")
    esi.get_by_role("link", name="Cable covers").click()
    esi.get_by_role("button", name="Approve").click()

    ama.reload()
    expect(ama.locator(".status")).to_have_text("Approved")
    expect(ama.locator(".route")).to_contain_text(
        "Esi of Studio, for Manager of Studio"
    )
    assert problems(studio.company) == []


def test_two_requests_compete_for_one_budget(studio, visit):
    director = visit("director")
    director.goto("/budgets")
    quarter = Quarter.of(soon())
    director.goto(f"/budgets/{studio.department.pk}/{quarter.key}")
    director.get_by_label("Budget in cedis").fill("700")
    director.get_by_label("Why is it changing?").fill("A smaller quarter.")
    director.get_by_role("button", name="Save budget").click()
    expect(director.locator(".total")).to_contain_text("700.00")
    sent(studio.ama, title="Cable covers")
    sent(studio.esi, title="Work gloves")

    manager = visit("manager", "phone")
    for title, message in [
        ("Cable covers", "You approved NS-0001."),
        ("Work gloves", "the finance director must agree too"),
    ]:
        manager.goto("/to-decide")
        manager.get_by_role("link", name=title).click()
        manager.get_by_role("button", name="Approve").click()
        expect(manager.get_by_role("status")).to_contain_text(message)

    director.goto("/to-decide")
    director.get_by_role("link", name="Work gloves").click()
    director.get_by_role("button", name="Approve").click()
    expect(director.get_by_role("alert")).to_contain_text("reason")
    director.get_by_label("Reason or question").fill("Safety comes first.")
    director.get_by_role("button", name="Approve").click()
    expect(director.get_by_role("status")).to_contain_text("You approved")
    director.goto(f"/budgets/{studio.department.pk}/{quarter.key}")
    expect(director.locator(".slip")).to_contain_text("over a budget of")
    assert problems(studio.company) == []


@pytest.mark.parametrize("size", SIZES)
def test_creating_a_company_and_inviting(saved, chrome, live_server, size):
    width, height = SIZES[size]
    context = chrome.new_context(
        base_url=live_server.url,
        viewport={"width": width, "height": height},
    )
    page = context.new_page()
    page.set_default_timeout(PATIENCE)
    try:
        extra = "document.documentElement.scrollWidth - innerWidth"
        page.goto("/")
        assert page.evaluate(extra) <= 0
        page.get_by_role("link", name="Privacy").click()
        assert page.evaluate(extra) <= 0
        page.get_by_role("link", name="Back to Nodslip").click()
        page.get_by_role("link", name="Create a company").click()
        for label, text in {
            "Company name": "Brass Lantern",
            "Your department": "Office",
            "Your name": "Adwoa Sika",
            "Your job title": "Owner",
            "Email": "adwoa@lantern.test",
            "Password": "seven green kettles",
            "Password again": "seven green kettles",
        }.items():
            page.get_by_label(label, exact=True).fill(text)
        assert page.evaluate(extra) <= 0
        page.get_by_role("button", name="Create company").click()
        expect(page.get_by_role("status")).to_contain_text("was created")
        assert page.evaluate(extra) <= 0
        page.get_by_role("link", name="Invite your colleagues").click()
        page.get_by_label("Name", exact=True).fill("Kojo Badu")
        page.get_by_label("Email").fill("kojo@lantern.test")
        page.get_by_label("Job title").fill("Driver")
        page.get_by_label("Department").select_option("Office")
        page.get_by_label("Manager").select_option("Adwoa Sika, Owner")
        page.get_by_role("button", name="Make the link").click()
        link = page.get_by_label("Link", exact=True).input_value()
        assert page.evaluate(extra) <= 0
        page.get_by_role("link", name="Back to people").click()
        page.get_by_role("link", name="Choose Finance director").click()
        page.get_by_label("Person").select_option("Adwoa Sika, Owner")
        page.get_by_role("button", name="Save").click()
        expect(page.get_by_role("status")).to_contain_text("Adwoa Sika")
        assert page.evaluate(extra) <= 0
        page.get_by_role("button", name="Sign out").click()
        expect(page.get_by_role("button", name="Sign in")).to_be_visible()
        page.goto(link)
        assert page.evaluate(extra) <= 0
        page.get_by_label("Password", exact=True).fill("nine purple ladders")
        page.get_by_label("Password again").fill("nine purple ladders")
        page.get_by_role("button", name="Join").click()
        expect(page.get_by_role("status")).to_contain_text("Welcome to")
        page.get_by_role("link", name="Kojo Badu").click()
        assert page.evaluate(extra) <= 0
        page.get_by_label("Your password now").fill("nine purple ladders")
        page.get_by_label("New password", exact=True).fill("ten red buckets")
        page.get_by_label("New password again").fill("ten red buckets")
        page.get_by_role("button", name="Change password").click()
        expect(page.get_by_role("status")).to_contain_text("was changed")
    finally:
        context.close()


@pytest.mark.parametrize("size", SIZES)
def test_starting_the_rules_of_a_new_company(saved, chrome, live_server, size):
    """From the steps to a first request, with JavaScript running."""
    adwoa = founded()
    holds_everything(adwoa, adwoa)
    kojo = joined(adwoa, "Kojo Badu", adwoa)
    width, height = SIZES[size]
    context = chrome.new_context(
        base_url=live_server.url,
        viewport={"width": width, "height": height},
    )
    page = context.new_page()
    page.set_default_timeout(PATIENCE)
    extra = "document.documentElement.scrollWidth - innerWidth"

    def sign_in(person):
        page.goto("/sign-in")
        page.get_by_label("Email").fill(person.email)
        page.get_by_label("Password").fill(PASSWORD)
        page.get_by_role("button", name="Sign in").click()

    try:
        sign_in(adwoa)
        assert page.evaluate(extra) <= 0
        page.get_by_role("link", name="Set the budgets").click()
        page.get_by_role("link", name="Set budgets").click()
        page.get_by_label("Office").fill("9,000")
        assert page.evaluate(extra) <= 0
        page.get_by_role("button", name="Save budgets").click()
        expect(page.get_by_role("status")).to_contain_text("saved for Office")
        page.get_by_role("link", name="My requests").click()
        page.get_by_role("link", name="Start the approval rules").click()
        preview = page.locator("#preview")
        expect(preview).to_contain_text("Kojo Badu cannot ask for more")
        page.get_by_label("Small, in cedis").fill("321")
        expect(preview).to_contain_text("321")
        page.get_by_label("two different people").uncheck()
        expect(preview).not_to_contain_text("Kojo Badu")
        assert page.evaluate(extra) <= 0
        page.get_by_role("button", name="Start the rules").click()
        expect(page.get_by_role("status")).to_contain_text("have started")
        page.get_by_role("button", name="Sign out").click()
        expect(page.get_by_role("button", name="Sign in")).to_be_visible()
        sign_in(kojo)
        page.get_by_role("link", name="New request").click()
        page.get_by_label("What is it for?").fill("Shelves")
        page.get_by_label("Supplier").fill("Oakline")
        page.get_by_label("Type").select_option("Equipment")
        page.get_by_label("Amount").fill("300")
        page.get_by_label("Needed by").fill(soon().isoformat())
        page.get_by_label("Why is it needed?").fill("To store things.")
        page.get_by_role("button", name="Send request").click()
        expect(page.get_by_role("status")).to_contain_text("was sent")
    finally:
        context.close()


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("scripts", [True, False])
def test_changing_the_rules_and_moving(studio, visit, size, scripts):
    """From the editor to a moved request, also without JavaScript."""
    waiting = sent(studio.ama, amount_pesewas=900_00)
    admin = visit("admin", size, java_script_enabled=scripts)
    extra = "document.documentElement.scrollWidth - innerWidth"

    def fits():
        assert not scripts or admin.evaluate(extra) <= 0

    admin.get_by_role("link", name="Rules", exact=True).click()
    fits()
    admin.get_by_role("link", name="Change the rules").click()
    head = admin.get_by_role("group", name="Rule 2", exact=True)
    head.get_by_label("Above").fill("1,000")
    if scripts:
        expect(admin.locator("#preview")).to_contain_text(
            "Changed: Department head"
        )
    admin.get_by_role("button", name="Add a rule").click()
    added = admin.get_by_role("group", name="Rule 8", exact=True)
    added.get_by_label("Ask").select_option("IT lead")
    added.get_by_label("Department").select_option("Events")
    fits()
    # Enter checks the rules. It must not remove one.
    added.get_by_label("Above").fill("2,000")
    added.get_by_label("Above").press("Enter")
    expect(admin.get_by_role("heading", level=1)).to_have_text(
        "Check the new rules"
    )
    expect(
        admin.get_by_text("In Events, above GH₵ 2,000").first
    ).to_be_visible()
    expect(admin.get_by_text("Fewer people")).to_be_visible()
    fits()
    admin.get_by_role("button", name="Go back and edit").click()
    expect(added.get_by_label("Above")).to_have_value("2,000")
    admin.get_by_role("button", name="Check the rules").click()
    admin.get_by_label("What changes, and why?").fill("Faster small ones.")
    admin.get_by_role("button", name="Publish version 2").click()
    expect(admin.get_by_role("status")).to_contain_text("in force")
    admin.get_by_role("link", name="See whether to move it").click()
    fits()
    admin.get_by_role("checkbox").check()
    admin.get_by_label("Why do these move?").fill("The hall is booked.")
    admin.get_by_role("button", name="Move to version 2").click()
    expect(admin.get_by_role("status")).to_contain_text(waiting.reference)
    admin.goto("/rules/versions")
    fits()
    ama = visit("ama", size, java_script_enabled=scripts)
    expect(ama.get_by_text("The hall is booked.")).to_be_visible()
    assert problems(studio.company) == []


def test_typing_before_the_script_has_loaded_is_not_missed(studio, visit):
    admin = visit("admin")
    held = []
    admin.route("**/htmx.min.js", held.append)
    admin.goto("/rules/change", wait_until="commit")
    head = admin.get_by_role("group", name="Rule 2", exact=True)
    head.get_by_label("Above").fill("1,000")
    preview = admin.locator("#preview")
    expect(preview).to_contain_text("Nothing is different")
    held[0].continue_()
    expect(preview).to_contain_text("Changed: Department head")
