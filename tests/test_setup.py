"""A new company: its first budgets and its first approval rules."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from django.db import connections
from django.utils import timezone

from history.models import Entry
from people.invitations import invite, join
from people.models import Person, Role, RoleHolder
from people.services import (
    PeopleError,
    appoint,
    set_administrator,
    start_company,
)
from rules.models import RuleSet
from rules.services import RulesError, rule_problems
from rules.setup import AlreadyStartedError, gaps, start_rules
from rules.starting import STARTING_RULES, TWO_PEOPLE_ABOVE, starting_rules
from spending.audit import problems
from spending.budgets import BudgetError, Quarter, set_budget, set_budgets
from spending.models import Budget, SpendRequest
from spending.services import RequestError

from .conftest import (
    BOTH,
    PASSWORD,
    approve_all,
    sent,
    signed_in,
    soon,
    text_of,
)

pytestmark = pytest.mark.django_db(databases=BOTH)
RULES = (STARTING_RULES, TWO_PEOPLE_ABOVE)
LIMITS = {"small": "500", "middle": "5,000", "large": "25,000"}
TYPED = LIMITS | {"new_supplier": "on", "two_people": "on"}


def founded():
    return start_company(
        "Brass Lantern",
        "Office",
        "adwoa@lantern.test",
        PASSWORD,
        "Adwoa Sika",
        "Owner",
    )


def joined(admin, name, manager=None):
    invitation = invite(
        admin,
        f"{name.split()[0].lower()}@lantern.test",
        name,
        "Tester",
        admin.department,
        manager,
    )
    return join(invitation, PASSWORD)


def holds_everything(admin, person):
    for post in [f"head:{admin.department_id}"] + [
        f"role:{role}"
        for role in (
            Role.IT_LEAD,
            Role.FINANCE_LEAD,
            Role.FINANCE_DIRECTOR,
            Role.CHIEF_EXECUTIVE,
        )
    ]:
        appoint(admin, post, person)


@pytest.fixture
def adwoa(db):
    return founded()


@pytest.fixture
def kojo(adwoa):
    """The smallest company: an owner with every role, and a driver."""
    holds_everything(adwoa, adwoa)
    return joined(adwoa, "Kojo Badu", adwoa)


def words(company_id, rules=RULES):
    return [str(gap) for gap in gaps(company_id, *rules)]


def test_from_nothing_to_an_approved_request(adwoa, kojo):
    client = signed_in(adwoa)
    assert "Start the approval rules" in text_of(client.get("/"))
    answer = client.post("/rules/start", TYPED, follow=True)
    assert "The rules have started" in text_of(answer)
    rule_set = RuleSet.objects.get()
    assert (rule_set.version, rule_set.published_by) == (1, adwoa)
    assert rule_set.parsed() == starting_rules(software=False)
    assert rule_set.two_people_above == 5_000_00
    set_budget(adwoa, adwoa.department, Quarter.of(soon()), 1_000_00)
    request = sent(kojo, amount_pesewas=900_00)
    assert approve_all(request) == [adwoa]
    request.refresh_from_db()
    assert request.status == SpendRequest.Status.APPROVED
    assert problems(adwoa.company) == []
    assert "almost ready" not in text_of(client.get("/"))


def test_the_history_says_who_started_the_rules(adwoa, kojo):
    start_rules(adwoa, *RULES)
    entry = Entry.objects.get(action="rules started")
    assert entry.actor == adwoa
    assert entry.details["rules"] == RuleSet.objects.get().rules
    assert entry.details["two_people_above"] == TWO_PEOPLE_ABOVE


def test_rules_start_once(adwoa, kojo):
    client = signed_in(adwoa)
    client.post("/rules/start", TYPED)
    again = client.post("/rules/start", TYPED | {"small": "1"})
    assert again.url == "/rules"
    assert client.get("/rules/start").url == "/rules"
    with pytest.raises(AlreadyStartedError):
        start_rules(adwoa, *RULES)
    assert RuleSet.objects.count() == 1


def test_only_an_administrator_starts_them(adwoa, kojo):
    client = signed_in(kojo)
    assert client.get("/rules/start").status_code == 404
    assert client.post("/rules/start", TYPED).status_code == 404
    assert client.post("/rules/preview", TYPED).status_code == 404
    with pytest.raises(PeopleError, match="Only an administrator"):
        start_rules(kojo, *RULES)
    assert "Start the" not in text_of(client.get("/"))
    assert "Start the" not in text_of(client.get("/rules"))


def test_an_administrator_who_lost_the_job_cannot_start_them(adwoa, kojo):
    set_administrator(adwoa, kojo, True)
    old = Person.objects.get(pk=kojo.pk)
    set_administrator(adwoa, kojo, False)
    with pytest.raises(PeopleError, match="Only an administrator"):
        start_rules(old, *RULES)


def test_empty_roles_are_named_and_stop_the_start(adwoa):
    joined(adwoa, "Kojo Badu", adwoa)
    client = signed_in(adwoa)
    for answer in (
        client.get("/rules/start"),
        client.post("/rules/start", TYPED),
    ):
        text = text_of(answer)
        assert "Nobody is the finance director." in text
        assert "A department has no head." in text
        assert "Nobody is the IT lead." not in text  # Not needed.
    assert "Nobody is the IT lead." in text_of(
        client.post("/rules/preview", TYPED | {"software": "on"})
    )
    with pytest.raises(RulesError):
        start_rules(adwoa, *RULES)
    assert not RuleSet.objects.exists()


def test_someone_alone_cannot_start(adwoa):
    holds_everything(adwoa, adwoa)
    answer = signed_in(adwoa).post("/rules/start", TYPED)
    assert answer.status_code == 422
    assert "Invite a colleague first." in text_of(answer)
    assert not RuleSet.objects.exists()


@pytest.mark.parametrize(
    "change, problem",
    [
        ({"small": ""}, "Fill this in."),
        ({"small": "some"}, "in numbers"),
        ({"middle": "500"}, "more than the small limit"),
        ({"large": "4,999"}, "more than the medium limit"),
        ({"large": "10,000,001"}, "The largest amount"),
    ],
)
def test_limits_must_make_sense(adwoa, kojo, change, problem):
    client = signed_in(adwoa)
    answer = client.post("/rules/start", TYPED | change)
    assert answer.status_code == 422
    assert problem in text_of(answer)
    assert not RuleSet.objects.exists()
    piece = client.post("/rules/preview", TYPED | change)
    assert piece.status_code == 200
    assert "Fill in the three limits" in text_of(piece)


def test_the_preview_follows_the_choices_and_saves_nothing(adwoa, kojo):
    client = signed_in(adwoa)
    text = text_of(client.post("/rules/preview", TYPED | {"small": "750"}))
    assert "Above GH₵\u00a0750" in text
    assert "two different people" in text
    text = text_of(client.post("/rules/preview", LIMITS))
    assert "two different people" not in text
    assert "not used before" not in text
    checked = client.post("/rules/start", TYPED | {"check": "1"})
    assert checked.status_code == 200
    assert not RuleSet.objects.exists()


@pytest.mark.parametrize("software", [True, False])
@pytest.mark.parametrize("new_supplier", [True, False])
@pytest.mark.parametrize("limits", [(1, 2, 3), (500_00, 5_000_00, 25_000_00)])
def test_every_choice_covers_every_amount(
    studio, software, new_supplier, limits
):
    rules = starting_rules(*limits, software, new_supplier)
    assert rule_problems(studio.company, rules) == []


def test_two_people_are_too_few_for_large_amounts(adwoa, kojo):
    assert words(adwoa.company_id) == [
        "Adwoa Sika cannot ask for any money: nobody else could answer as"
        " manager.",
        "Kojo Badu cannot ask for more than GH₵\u00a05,000: two people must"
        " agree, and there is only one.",
    ]
    text = text_of(signed_in(adwoa).get("/rules/start"))
    assert "Kojo Badu cannot ask for more than" in text


def test_a_warning_matches_what_happens(adwoa, kojo):
    """The rules may start with gaps, and the app keeps its word."""
    start_rules(adwoa, *RULES)
    sent(kojo, amount_pesewas=5_000_00)
    with pytest.raises(RequestError, match="second person"):
        sent(kojo, amount_pesewas=5_000_01)
    with pytest.raises(RequestError, match="manager"):
        sent(adwoa, amount_pesewas=1_00)


def test_a_gap_for_one_kind_of_purchase(adwoa, kojo):
    RoleHolder.objects.filter(role=Role.IT_LEAD).delete()
    assert (
        "Kojo Badu cannot ask for any money for software: nobody else could"
        " answer as IT lead." in words(adwoa.company_id)
    )


def test_a_full_company_has_no_gaps(studio):
    assert words(studio.company.pk) == []


def test_a_role_for_yourself_only_before_the_start(adwoa, kojo):
    start_rules(adwoa, *RULES)
    appoint(adwoa, "role:it_lead", kojo)
    with pytest.raises(PeopleError, match="give yourself power"):
        appoint(adwoa, "role:it_lead", adwoa)


def test_the_steps_show_how_far_it_is(adwoa):
    client = signed_in(adwoa)
    text = text_of(client.get("/"))
    assert "you need at least one" in text
    assert "Still empty: Finance lead, Finance director" in text
    assert "so choose one first" in text
    holds_everything(adwoa, adwoa)
    joined(adwoa, "Kojo Badu", adwoa)
    text = text_of(client.get("/"))
    assert "1 colleague joined." in text
    assert "Every role is filled." in text
    assert "It can wait" in text
    quarter = Quarter.of(timezone.localdate())
    set_budget(adwoa, adwoa.department, quarter, 1_000_00)
    assert "Every department has one" in text_of(client.get("/"))


def test_a_saved_draft_does_not_hide_the_steps(adwoa):
    client = signed_in(adwoa)
    client.post("/requests/new", {"key": uuid4(), "title": "Shelves"})
    text = text_of(client.get("/"))
    assert "Shelves" in text
    assert "almost ready" in text


# Budgets


def this_quarter():
    return Quarter.of(timezone.localdate())


@pytest.fixture
def two_departments(studio):
    studio.second = type(studio.department).objects.create(
        company=studio.company, name="Workshop", head=studio.head
    )
    return studio


def address(quarter):
    return f"/budgets/new/{quarter.key}"


def field(department):
    return f"department-{department.pk}"


def test_all_missing_budgets_on_one_page(two_departments):
    studio = two_departments
    quarter = this_quarter().next.next
    client = signed_in(studio.director)
    assert address(quarter) in (
        client.get(f"/budgets?quarter={quarter.key}").content.decode()
    )
    typed = {field(studio.department): "900", field(studio.second): "1,200.50"}
    answer = client.post(address(quarter), typed, follow=True)
    assert "Budgets saved for Events, Workshop." in text_of(answer)
    assert "Set budgets" not in text_of(answer)
    saved = Budget.objects.filter(starts_on=quarter.starts_on)
    assert set(saved.values_list("amount_pesewas", flat=True)) == {
        900_00,
        1_200_50,
    }
    assert problems(studio.company) == []
    again = client.post(address(quarter), typed)
    assert again.status_code == 302  # The button was pressed twice.
    assert saved.count() == 2


def test_it_starts_from_the_quarter_before(two_departments):
    studio = two_departments
    before = this_quarter().next.next
    set_budget(studio.director, studio.department, before, 777_00)
    page = signed_in(studio.director).get(address(before.next))
    assert 'value="777.00"' in page.content.decode()
    assert "the quarter before" in text_of(page)
    assert not Budget.objects.filter(starts_on=before.next.starts_on).exists()


def test_a_budget_that_is_set_cannot_be_changed_here(two_departments):
    studio = two_departments
    quarter = this_quarter().next.next
    set_budget(studio.director, studio.department, quarter, 777_00)
    typed = {field(studio.department): "1", field(studio.second): "5"}
    signed_in(studio.director).post(address(quarter), typed)
    amounts = Budget.objects.filter(starts_on=quarter.starts_on)
    assert set(amounts.values_list("amount_pesewas", flat=True)) == {
        777_00,
        5_00,
    }


def test_one_may_be_left_empty_but_not_all(two_departments):
    studio = two_departments
    quarter = this_quarter().next.next
    client = signed_in(studio.director)
    answer = client.post(address(quarter), {})
    assert answer.status_code == 422
    assert "at least one amount" in text_of(answer)
    wrong = {field(studio.department): "5", field(studio.second): "x"}
    assert client.post(address(quarter), wrong).status_code == 422
    assert not Budget.objects.filter(starts_on=quarter.starts_on).exists()
    client.post(address(quarter), {field(studio.second): "5"})
    assert Budget.objects.get(starts_on=quarter.starts_on).department == (
        studio.second
    )


def test_who_sets_them_and_when(studio):
    later = this_quarter().next.next
    for person in (studio.ama, studio.finance, studio.chief, studio.admin):
        client = signed_in(person)
        assert client.get(address(later)).status_code == 404
        assert client.post(address(later), {}).status_code == 404
    client = signed_in(studio.director)
    assert client.get(address(this_quarter().previous)).status_code == 404
    assert client.get("/budgets/new/2027-9").status_code == 404


def test_all_of_them_or_none(two_departments):
    studio = two_departments
    quarter = this_quarter().next.next
    set_budget(studio.director, studio.second, quarter, 5_00)
    with pytest.raises(BudgetError, match="Workshop: Give a reason"):
        set_budgets(
            studio.director,
            quarter,
            {studio.department: 1_00, studio.second: 2_00},
        )
    assert Budget.objects.get(starts_on=quarter.starts_on).department == (
        studio.second
    )


def test_budgets_need_a_finance_director(adwoa):
    text = text_of(signed_in(adwoa).get("/budgets"))
    assert "Nobody can set budgets yet" in text
    assert "Choose one" in text
    kojo = joined(adwoa, "Kojo Badu", adwoa)
    assert "Choose one" not in text_of(signed_in(kojo).get("/budgets"))


# At the same moment


def together(*jobs):
    """Run each job on its own connection, all from one start."""
    ready = Barrier(len(jobs))

    def run(job):
        try:
            ready.wait(20)
            return job()
        except PeopleError as error:
            return error
        finally:
            connections.close_all()

    with ThreadPoolExecutor(len(jobs)) as pool:
        return list(pool.map(run, jobs))


@pytest.fixture
def ready_company(saved):
    adwoa = founded()
    holds_everything(adwoa, adwoa)
    return adwoa, joined(adwoa, "Kojo Badu", adwoa)


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_two_administrators_start_at_once(ready_company):
    adwoa, kojo = ready_company
    set_administrator(adwoa, kojo, True)
    kojo.refresh_from_db()
    results = together(
        lambda: start_rules(adwoa, *RULES),
        lambda: start_rules(kojo, *RULES),
    )
    kinds = {type(result) for result in results}
    assert kinds == {RuleSet, AlreadyStartedError}
    assert RuleSet.objects.count() == 1
    assert Entry.objects.filter(action="rules started").count() == 1


@pytest.mark.django_db(databases=BOTH, transaction=True)
def test_no_role_for_yourself_slips_in_after_the_start(ready_company):
    """Whichever comes first, the history has them in that order."""
    adwoa, kojo = ready_company
    appoint(adwoa, "role:it_lead", kojo)
    together(
        lambda: start_rules(adwoa, *RULES),
        lambda: appoint(adwoa, "role:it_lead", adwoa),
    )
    start = Entry.objects.get(action="rules started")
    after = Entry.objects.filter(
        action="appointed", position__gt=start.position
    )
    assert not after.exists()
    holder = RoleHolder.objects.get(role=Role.IT_LEAD).person
    last = Entry.objects.filter(action="appointed").last()
    assert last.details["person"] == holder.pk
    assert problems(adwoa.company) == []
