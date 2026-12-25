"""Budgets: what is promised, what is left, and going over."""

from datetime import date, timedelta

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from history.models import Entry
from people.directory import Directory
from people.models import Role
from people.services import leave, name_deputy
from spending import services
from spending.audit import problems
from spending.budgets import (
    BudgetError,
    Quarter,
    room_for,
    set_budget,
)
from spending.models import Budget, SpendRequest
from spending.money import cedis
from spending.routes import board, next_step, route_of
from spending.services import RequestError

from .conftest import (
    BOTH,
    approve_all,
    draft,
    make_company,
    sent,
    signed_in,
    soon,
)
from .test_pages import filled, page

pytestmark = pytest.mark.django_db(databases=BOTH)
OVER = Role.OVER_BUDGET


def budget_of(studio, cedis, quarter=None):
    quarter = quarter or Quarter.of(soon())
    return set_budget(
        studio.director, studio.department, quarter, cedis * 100, "Test."
    )


def room(studio, now=None):
    return room_for(studio.department, soon(), now)


def roles(request):
    steps = request.steps.filter(revision=request.revision)
    return list(steps.values_list("role", flat=True))


def answering(request, now=None):
    step = next_step(route_of(request, Directory(request.company_id, now)))
    return [(actor.person, actor.capacity) for actor in step.actors]


@pytest.mark.parametrize(
    "day, key, words",
    [
        (date(2026, 12, 31), "2026-4", "October to December 2026"),
        (date(2027, 1, 1), "2027-1", "January to March 2027"),
        (date(2027, 3, 31), "2027-1", "January to March 2027"),
        (date(2027, 4, 1), "2027-2", "April to June 2027"),
    ],
)
def test_quarters(day, key, words):
    quarter = Quarter.of(day)
    assert (quarter.key, str(quarter)) == (key, words)
    assert Quarter.read(key) == quarter
    assert quarter.starts_on <= day < quarter.next.starts_on
    assert quarter.next.previous == quarter


@pytest.mark.parametrize("text", ["", "2027", "2027-5", "2027-0", "x-1"])
def test_quarters_that_do_not_exist(text):
    with pytest.raises(ValueError):
        Quarter.read(text)


def test_amounts_below_zero():
    assert cedis(-150_05) == "-GH₵\u00a0150.05"


def test_only_the_last_yes_promises_money(studio):
    budget_of(studio, 1_000)
    request = sent(studio.ama, amount_pesewas=900_00)
    services.decide(studio.manager, request, "approved")
    assert (room(studio).promised, room(studio).waiting) == (0, 900_00)
    assert approve_all(request) == [studio.head, studio.finance]
    assert (room(studio).promised, room(studio).waiting) == (900_00, 0)
    assert room(studio).left == 100_00
    assert problems(studio.company) == []


def test_exactly_the_whole_budget_fits(studio):
    budget_of(studio, 420)
    request = sent(studio.ama)
    assert approve_all(request) == [studio.manager]
    assert room(studio).left == 0


def test_one_pesewa_too_much_does_not_fit(studio):
    budget_of(studio, 420)
    request = sent(studio.ama, amount_pesewas=420_01)
    assert roles(request) == [Role.MANAGER, OVER]
    assert "more than the GH₵\u00a0420 left" in request.steps.last().reasons[0]


def test_the_second_of_two_requests_asks_the_finance_director(studio):
    """The example in the plan: both fit, until one is approved."""
    budget_of(studio, 700)
    first, second = sent(studio.ama), sent(studio.esi)
    assert roles(first) == roles(second) == [Role.MANAGER]
    services.decide(studio.manager, first, "approved")
    second = services.decide(studio.manager, second, "approved")
    assert second.status == "waiting"
    assert roles(second) == [Role.MANAGER, OVER]
    assert answering(second) == [(studio.director, "holder")]
    with pytest.raises(RequestError, match="reason for going over"):
        services.decide(studio.director, second, "approved", step=2)
    assert second.decisions.count() == 1
    second = services.decide(
        studio.director, second, "approved", "It is urgent.", step=2
    )
    assert second.status == "approved"
    assert room(studio).over == 140_00
    assert second.history.last().details["over_by"] == 140_00
    assert problems(studio.company) == []


def test_going_over_can_be_refused(studio):
    budget_of(studio, 100)
    request = sent(studio.ama)
    services.decide(studio.manager, request, "approved")
    request = services.decide(
        studio.director, request, "refused", "Next quarter.", step=2
    )
    assert request.status == "refused"
    assert room(studio).promised == 0
    assert problems(studio.company) == []


def test_no_reason_is_needed_if_the_money_came_back(studio):
    budget_of(studio, 100)
    request = sent(studio.ama)
    services.decide(studio.manager, request, "approved")
    budget_of(studio, 1_000)
    request = services.decide(studio.director, request, "approved", step=2)
    assert request.status == "approved"
    assert request.history.last().details["over_by"] is None


def test_without_a_budget_every_request_goes_to_the_director(studio):
    later = Quarter.of(soon()).next
    request = sent(studio.ama, needed_on=later.starts_on)
    assert roles(request) == [Role.MANAGER, OVER]
    assert request.steps.last().reasons == [f"no budget is set for {later}"]


def test_the_directors_own_request_goes_up(studio):
    budget_of(studio, 100)
    request = sent(studio.director)
    asked = {Role(s.role): s for s in request.steps.all()}
    assert OVER in asked
    route = route_of(request, Directory(request.company_id))
    assert route[-1].person == studio.chief


def test_over_budget_is_never_answered_early(studio):
    """The director is asked twice when others are still to answer."""
    budget_of(studio, 100)
    request = sent(studio.ama, amount_pesewas=26_000_00)
    assert roles(request)[2:] == [
        Role.FINANCE_LEAD,  # A new supplier.
        Role.FINANCE_DIRECTOR,
        Role.CHIEF_EXECUTIVE,
        OVER,
    ]
    services.decide(studio.manager, request, "approved")
    services.decide(studio.head, request, "approved", step=2)
    services.decide(studio.finance, request, "approved", step=3)
    services.decide(studio.director, request, "approved", "Yes.", step=4)
    assert request.decisions.count() == 4
    services.decide(studio.chief, request, "approved", step=5)
    request = services.decide(
        studio.director, request, "approved", "Agreed.", step=6
    )
    assert request.status == "approved"
    assert problems(studio.company) == []


def test_two_steps_in_a_row_need_one_answer(studio):
    """The director is also the manager here."""
    budget_of(studio, 100)
    request = sent(studio.finance)
    assert request.steps.count() == 2
    with pytest.raises(RequestError, match="reason for going over"):
        services.decide(studio.director, request, "approved")
    request = services.decide(studio.director, request, "approved", "Fine.")
    assert request.status == "approved"
    assert request.decisions.count() == 2


def test_the_directors_deputy_can_answer(studio):
    budget_of(studio, 100)
    request = sent(studio.ama)
    services.decide(studio.manager, request, "approved")
    today = timezone.localdate()
    name_deputy(studio.director, studio.director, studio.other, today, today)
    assert answering(request)[1] == (studio.other, "deputy")
    services.decide(studio.other, request, "approved", "Urgent.", step=2)
    assert problems(studio.company) == []


def test_a_missing_director_makes_it_stuck_not_approved(studio):
    budget_of(studio, 700)
    first, second = sent(studio.ama), sent(studio.esi)
    services.decide(studio.manager, first, "approved")
    leave(studio.admin, studio.director)
    second = services.decide(studio.manager, second, "approved")
    assert second.status == "waiting"
    stuck = board(studio.admin).stuck
    assert [item.missing for item in stuck] == ["finance director"]


def test_a_change_works_out_the_budget_again(studio):
    budget_of(studio, 500)
    request = sent(studio.ama)
    new = {name: getattr(request, name) for name in services.CONTENTS}
    new["amount_pesewas"] = 500_01
    services.change(studio.ama, request, new, 1)
    request.refresh_from_db()
    assert roles(request)[-1] == OVER
    new["amount_pesewas"] = 100_00
    services.change(studio.ama, request, new, 2)
    request.refresh_from_db()
    assert roles(request) == [Role.MANAGER]
    assert problems(studio.company) == []


def test_an_approval_holds_money_for_exactly_sixty_days(studio):
    request = sent(studio.ama)
    request = services.decide(studio.manager, request, "approved")
    end = request.approved_at + timedelta(days=60)
    assert room(studio, end - timedelta(microseconds=1)).promised == 420_00
    assert room(studio, end).promised == 0
    assert (request.expired, request.shown_label) == (False, "Approved")
    SpendRequest.objects.filter(pk=request.pk).update(
        approved_at=timezone.now() - timedelta(days=60)
    )
    request.refresh_from_db()
    assert (request.expired, request.shown_label) == (True, "Expired")
    client = signed_in(studio.ama)
    assert "Cable covers" in client.get("/?show=expired").content.decode()
    assert "Cable covers" not in client.get("/?show=approved").content.decode()
    assert "Ran out" in client.get(page(request)).content.decode()
    # The clock was moved behind the history, which it notices.
    assert "approved_at" in problems(studio.company)[0]


def test_other_quarters_and_departments_are_separate(studio):
    later = Quarter.of(soon()).next
    budget_of(studio, 5_000, later)
    request = sent(studio.ama, needed_on=later.starts_on)
    services.decide(studio.manager, request, "approved")
    assert room(studio).promised == 0
    assert room_for(studio.department, later.starts_on).promised == 420_00
    rival = make_company("Rival")
    assert room_for(rival.department, later.starts_on).promised == 0


def test_a_budget_cannot_go_below_what_is_promised(studio):
    request = sent(studio.ama)
    services.decide(studio.manager, request, "approved")
    with pytest.raises(BudgetError, match="420 is already spent or promised"):
        budget_of(studio, 419)
    budget_of(studio, 420)
    assert room(studio).left == 0


def test_a_budget_already_over_can_still_be_raised(studio):
    budget_of(studio, 100)
    request = sent(studio.ama)
    services.decide(studio.manager, request, "approved")
    services.decide(studio.director, request, "approved", "Yes.", step=2)
    budget_of(studio, 200)
    with pytest.raises(BudgetError, match="spent or promised"):
        budget_of(studio, 150)


def test_budgets_that_are_refused(studio):
    quarter = Quarter.of(soon())
    department = studio.department

    def refused(match, who=None, where=department, when=quarter, amount=1):
        with pytest.raises(BudgetError, match=match):
            set_budget(who or studio.director, where, when, amount)

    for who in (studio.finance, studio.chief, studio.admin, studio.ama):
        refused("Only the finance director", who)
    refused("quarter is over", when=Quarter(2020, 1))
    refused("no such department", where=make_company("Rival").department)
    refused("above zero", amount=0)
    refused("Give a reason", amount=5)
    assert Budget.objects.filter(company=studio.company).count() == 1


def test_setting_a_budget_twice_does_it_once(studio):
    before = Entry.objects.count()
    assert budget_of(studio, 900) == budget_of(studio, 900)
    assert Entry.objects.count() == before + 1


def test_a_budget_changed_behind_the_history_is_noticed(studio):
    budget = Budget.objects.get()
    Budget.objects.update(amount_pesewas=1)
    assert problems(studio.company) == [
        f"Budget {budget.pk} does not match the history."
    ]


@pytest.mark.parametrize(
    "change", [{"amount_pesewas": 0}, {"starts_on": date(2027, 2, 1)}]
)
def test_the_database_refuses_impossible_budgets(studio, change):
    with pytest.raises(IntegrityError), transaction.atomic():
        Budget.objects.update(**change)


def test_the_database_wants_a_time_for_each_approval(studio):
    request = sent(studio.ama)
    with pytest.raises(IntegrityError, match="approved_has_a_time"):
        with transaction.atomic():
            SpendRequest.objects.filter(pk=request.pk).update(
                status="approved"
            )


def text_of(answer):
    return answer.content.decode()


def test_who_sees_which_budgets(studio):
    other = studio.department.__class__.objects.create(
        company=studio.company, name="Design", head=studio.head
    )
    for who in ("director", "finance", "chief", "head"):
        text = text_of(signed_in(getattr(studio, who)).get("/budgets"))
        assert "Design" in text and "Events" in text
    ama = signed_in(studio.ama)
    text = text_of(ama.get("/budgets"))
    assert "Design" not in text and "Events" in text
    quarter = Quarter.of(soon()).key
    assert ama.get(f"/budgets/{other.pk}/{quarter}").status_code == 404
    assert ama.get("/budgets?quarter=2027-9").status_code == 404
    rival = make_company("Rival")
    address = f"/budgets/{rival.department.pk}/{quarter}"
    assert signed_in(studio.director).get(address).status_code == 404


def test_setting_a_budget_on_the_page(studio):
    address = f"/budgets/{studio.department.pk}/{Quarter.of(soon()).key}"
    for who in (studio.finance, studio.ama):
        client = signed_in(who)
        assert "Save budget" not in text_of(client.get(address))
        assert client.post(address, {"amount_pesewas": "5"}).status_code == 404
    director = signed_in(studio.director)
    assert "Save budget" in text_of(director.get(address))
    form = {"amount_pesewas": "5000"}
    assert director.post(address, form).status_code == 422
    form["reason"] = "A new project."
    assert director.post(address, form).status_code == 302
    assert Budget.objects.get().amount_pesewas == 5_000_00
    old = f"/budgets/{studio.department.pk}/2020-1"
    assert "Save budget" not in text_of(director.get(old))
    assert director.post(old, form).status_code == 404


def test_the_form_shows_what_is_left(studio):
    budget_of(studio, 300)
    ama = signed_in(studio.ama)
    typed = filled(amount_pesewas="250", needed_on=soon().isoformat())
    text = text_of(ama.post("/requests/route", typed))
    assert "GH₵\u00a0300.00 left" in text
    assert "Director of Studio" not in text
    typed["amount_pesewas"] = "350"
    text = text_of(ama.post("/requests/route", typed))
    assert "Director of Studio" in text
    del typed["needed_on"]
    text = text_of(ama.post("/requests/route", typed))
    assert "Director of Studio" not in text
    assert "date" in text


def test_the_approver_sees_what_will_be_left(studio):
    budget_of(studio, 700)
    first, second = sent(studio.ama), sent(studio.esi)
    manager = signed_in(studio.manager)
    assert "GH₵\u00a0280.00 left" in text_of(manager.get(page(first)))
    form = {"outcome": "approved", "revision": 1, "step": 1}
    manager.post(page(first, "decide"), form)
    assert "more than the Events budget has left" in text_of(
        manager.get(page(second))
    )
    answer = manager.post(page(second, "decide"), form, follow=True)
    assert "finance director must agree too" in text_of(answer)
    director = signed_in(studio.director)
    text = text_of(director.get(page(second)))
    assert "GH₵\u00a0140.00 over the Events budget" in text
    form["step"] = 2
    answer = director.post(page(second, "decide"), form)
    assert answer.status_code == 422
    assert "reason for going over" in text_of(answer)
    form["reason"] = "Urgent."
    assert director.post(page(second, "decide"), form).status_code == 302
    text = text_of(director.get(page(second)))
    assert "It goes GH₵\u00a0140.00 over budget" in text


def test_a_draft_does_not_touch_the_budget(studio):
    draft(studio.ama)
    assert (room(studio).promised, room(studio).waiting) == (0, 0)
