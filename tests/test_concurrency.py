"""Real threads with real database connections.

Ordinary tests share one connection and cannot catch this.
"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import sleep
from uuid import uuid4

import pytest
from django.db import connection
from django.utils import timezone

from history.models import Entry
from people.models import Role
from people.services import PeopleError, leave, name_deputy
from rules.changing import change_rules
from rules.models import RuleSet
from rules.services import publish
from rules.starting import STARTING_RULES, starting_rules
from spending import purchases, services
from spending.audit import problems
from spending.budgets import BudgetError, Quarter, room_for, set_budget
from spending.models import SpendRequest
from spending.purchases import (
    add_receipt,
    check_purchase,
    record_purchase,
    remove_receipt,
    version_of,
)
from spending.services import RequestError

from .conftest import (
    BOTH,
    PNG,
    bought,
    contents,
    draft,
    make_company,
    sent,
    soon,
)

pytestmark = pytest.mark.django_db(databases=BOTH, transaction=True)
WORKERS = 6


def about_requests():
    return Entry.objects.filter(request__isnull=False).count()


def at_the_same_moment(jobs):
    """Connect first, then start together, and pause before each write.

    Without this the jobs finish one after another and the tests pass
    even with the locks removed.
    """
    barrier = Barrier(len(jobs))

    def pause_before_writing(execute, sql, params, many, context):
        if sql.startswith(("INSERT", "UPDATE")):
            sleep(0.03)
        return execute(sql, params, many, context)

    def run(job):
        try:
            connection.ensure_connection()
            barrier.wait(timeout=10)
            with connection.execute_wrapper(pause_before_writing):
                return job()
        except (RequestError, PeopleError, BudgetError) as error:
            return error
        finally:
            connection.close()

    with ThreadPoolExecutor(len(jobs)) as pool:
        return list(pool.map(run, jobs))


@pytest.fixture
def studio(saved):
    return make_company()


def test_many_requests_sent_together_share_one_chain(studio):
    drafts = [draft(studio.ama) for _ in range(WORKERS)]
    at_the_same_moment(
        [lambda d=d: services.send(studio.ama, d) for d in drafts]
    )
    numbers = SpendRequest.objects.values_list("number", flat=True)
    assert sorted(numbers) == list(range(1, WORKERS + 1))
    assert problems(studio.company) == []


def test_yes_and_no_together_leave_one_decision(studio):
    request = sent(studio.ama)
    results = at_the_same_moment(
        [
            lambda o=o: services.decide(studio.manager, request, o, "Why.")
            for o in ["approved", "refused"] * 2
        ]
    )
    assert request.decisions.count() == 1
    assert about_requests() == 2
    assert sum(isinstance(r, RequestError) for r in results) == 2
    assert problems(studio.company) == []


def test_withdrawing_while_the_manager_approves(studio):
    request = sent(studio.ama)
    at_the_same_moment(
        [
            lambda: services.withdraw(studio.ama, request),
            lambda: services.decide(studio.manager, request, "approved"),
        ]
    )
    # An approved request can be given up too, so both orders are fine.
    request.refresh_from_db()
    assert (request.status, request.approved_at) == ("withdrawn", None)
    assert about_requests() in (2, 3)
    assert problems(studio.company) == []


def test_a_double_click_saves_one_draft_and_one_supplier(studio):
    key = uuid4()

    def save():
        with services.transaction.atomic():
            return services.save_draft(studio.ama, key, contents(studio.ama))

    results = at_the_same_moment([save] * WORKERS)
    assert not [r for r in results if isinstance(r, RequestError)]
    assert SpendRequest.objects.count() == 1
    assert services.Supplier.objects.count() == 1


def test_decisions_on_different_requests_share_one_chain(studio):
    """Only the chain's own lock keeps these in line."""
    waiting = [sent(studio.ama) for _ in range(WORKERS)]
    at_the_same_moment(
        [
            lambda r=r: services.decide(studio.manager, r, "approved")
            for r in waiting
        ]
    )
    assert about_requests() == WORKERS * 2
    assert problems(studio.company) == []


def test_two_halves_sent_together_are_added_up(studio):
    """Otherwise each half would look small enough for the manager."""
    halves = [draft(studio.ama, amount_pesewas=400_00) for _ in range(2)]
    at_the_same_moment(
        [lambda d=d: services.send(studio.ama, d) for d in halves]
    )
    counted = SpendRequest.objects.values_list("counted_pesewas", flat=True)
    assert sorted(counted) == [400_00, 800_00]
    assert problems(studio.company) == []


def test_rules_published_while_requests_are_sent(studio):
    drafts = [draft(studio.ama) for _ in range(3)]
    company = studio.company
    at_the_same_moment(
        [lambda d=d: services.send(studio.ama, d) for d in drafts]
        + [
            lambda: publish(company, studio.it, STARTING_RULES, "Next.")
            for _ in range(2)
        ]
    )
    versions = RuleSet.objects.values_list("version", flat=True)
    assert sorted(versions) == [1, 2, 3]
    assert problems(company) == []


def test_two_steps_of_one_person_answered_twice_together(studio):
    studio.ama.manager = studio.head
    studio.ama.save()
    request = sent(studio.ama, amount_pesewas=900_00)
    at_the_same_moment(
        [lambda: services.decide(studio.head, request, "approved")] * 4
    )
    assert request.decisions.count() == 2
    assert about_requests() == 2
    assert problems(studio.company) == []


def test_leaving_while_deciding(studio):
    """The decision comes before they left, or not at all."""
    waiting = [sent(studio.ama) for _ in range(4)]
    at_the_same_moment(
        [
            lambda r=r: services.decide(studio.manager, r, "approved")
            for r in waiting
        ]
        + [lambda: leave(studio.admin, studio.manager, studio.other)]
    )
    left = Entry.objects.get(action="left").position
    decided = Entry.objects.filter(action="approved")
    assert all(entry.position < left for entry in decided)
    assert problems(studio.company) == []


def test_changing_while_the_manager_approves(studio):
    """Nobody ends up approving an amount they did not see."""
    request = sent(studio.ama)
    new = {name: getattr(request, name) for name in services.CONTENTS}
    new["amount_pesewas"] = 430_00
    at_the_same_moment(
        [
            lambda: services.change(studio.ama, request, new, 1),
            lambda: services.decide(studio.manager, request, "approved"),
        ]
    )
    request.refresh_from_db()
    assert (request.status, request.amount_pesewas) in [
        ("approved", 420_00),
        ("waiting", 430_00),
    ]
    assert about_requests() == 2
    assert problems(studio.company) == []


def test_an_approver_and_their_deputy_answer_together(studio):
    today = timezone.localdate()
    name_deputy(studio.manager, studio.manager, studio.esi, today, today)
    request = sent(studio.ama)
    results = at_the_same_moment(
        [
            lambda p=p: services.decide(p, request, "approved")
            for p in (studio.manager, studio.esi)
        ]
    )
    assert sum(isinstance(r, RequestError) for r in results) == 1
    assert request.decisions.count() == 1
    assert problems(studio.company) == []


def test_two_questions_at_once_leave_one(studio):
    request = sent(studio.ama)
    at_the_same_moment(
        [
            lambda t=t: services.ask(studio.manager, request, t)
            for t in ["Why?", "When?", "Why?"]
        ]
    )
    assert request.questions.count() == 1
    assert problems(studio.company) == []


def test_two_administrators_cannot_switch_each_other_off(studio):
    studio.other.is_admin = True
    studio.other.save()
    at_the_same_moment(
        [
            lambda: leave(studio.admin, studio.other),
            lambda: leave(studio.other, studio.admin),
        ]
    )
    admins = studio.company.person_set.filter(is_admin=True, is_active=True)
    assert admins.count() == 1
    assert problems(studio.company) == []


def budget_of(studio, cedis):
    quarter = Quarter.of(soon())
    return set_budget(
        studio.director, studio.department, quarter, cedis * 100, "Test."
    )


def competing(studio, count, amount=400_00):
    """Requests one yes from the end, each from its own supplier."""
    company = studio.company
    return [
        sent(
            studio.ama,
            amount_pesewas=amount,
            supplier=services.supplier_named(company, f"Supplier {number}"),
        )
        for number in range(count)
    ]


def test_many_approvals_compete_for_the_last_of_a_budget(studio):
    """Twelve requests for GH₵ 400, and money for three of them."""
    budget_of(studio, 1_300)
    waiting = competing(studio, 12)
    at_the_same_moment(
        [
            lambda r=r: services.decide(studio.manager, r, "approved")
            for r in waiting
        ]
    )
    room = room_for(studio.department, soon())
    assert (room.promised, room.left) == (1_200_00, 100_00)
    statuses = list(SpendRequest.objects.values_list("status", flat=True))
    assert statuses.count("approved") == 3
    assert statuses.count("waiting") == 9
    # Nobody's yes was lost. The others now wait for one more person.
    for request in SpendRequest.objects.filter(status="waiting"):
        assert request.decisions.count() == 1
        assert request.steps.last().role == Role.OVER_BUDGET
    assert problems(studio.company) == []


def test_a_budget_cut_while_requests_are_approved(studio):
    """The cut comes first and is counted, or it is refused."""
    budget_of(studio, 1_000)
    waiting = competing(studio, 2)
    results = at_the_same_moment(
        [
            lambda r=r: services.decide(studio.manager, r, "approved")
            for r in waiting
        ]
        + [lambda: budget_of(studio, 500)]
    )
    room = room_for(studio.department, soon())
    assert room.left >= 0
    if isinstance(results[-1], BudgetError):
        assert room.promised == 800_00
    assert problems(studio.company) == []


def test_two_first_budgets_at_once_leave_one(studio):
    later = Quarter.of(soon()).next
    at_the_same_moment(
        [
            lambda c=c: set_budget(
                studio.director, studio.department, later, c, "Test."
            )
            for c in (100_00, 200_00, 300_00)
        ]
    )
    assert problems(studio.company) == []


def new_rules(studio, small):
    return change_rules(
        studio.admin, 1, starting_rules(small=small), None, "Test."
    )


def test_two_new_versions_at_once_leave_one(studio):
    results = at_the_same_moment(
        [
            lambda: new_rules(studio, 600_00),
            lambda: new_rules(studio, 700_00),
            lambda: new_rules(studio, 800_00),
        ]
    )
    assert sum(isinstance(r, PeopleError) for r in results) == 2
    assert RuleSet.objects.count() == 2
    assert problems(studio.company) == []


def test_moving_while_the_manager_approves(studio):
    """The answer counts for the old route, or is refused."""
    request = sent(studio.ama)
    new_rules(studio, 600_00)
    at_the_same_moment(
        [
            lambda: services.move(studio.admin, request, 2, "Test."),
            lambda: services.move(studio.admin, request, 2, "Test."),
            lambda: services.decide(studio.manager, request, "approved"),
        ]
    )
    request.refresh_from_db()
    assert (request.status, request.revision) in [
        ("approved", 1),
        ("waiting", 2),
    ]
    assert about_requests() == 2
    assert problems(studio.company) == []


def test_changing_and_moving_at_once(studio):
    request = sent(studio.ama)
    new_rules(studio, 600_00)
    new = {name: getattr(request, name) for name in services.CONTENTS}
    new["amount_pesewas"] = 430_00
    at_the_same_moment(
        [
            lambda: services.change(studio.ama, request, new, 1),
            lambda: services.move(studio.admin, request, 2, "Test."),
        ]
    )
    request.refresh_from_db()
    assert (request.revision, request.rule_set.version) == (2, 2)
    assert problems(studio.company) == []


def approved(studio):
    request = sent(studio.ama)
    services.decide(studio.manager, request, "approved")
    return request


def test_recording_a_purchase_twice_at_once(studio):
    request = approved(studio)
    today = timezone.localdate()
    at_the_same_moment(
        [lambda: record_purchase(studio.ama, request, 400_00, today)] * 4
    )
    assert Entry.objects.filter(action="bought").count() == 1
    assert problems(studio.company) == []


def test_buying_and_giving_up_at_once(studio):
    request = approved(studio)
    today = timezone.localdate()
    results = at_the_same_moment(
        [
            lambda: record_purchase(studio.ama, request, 400_00, today),
            lambda: services.withdraw(studio.ama, request),
        ]
    )
    assert sum(isinstance(r, RequestError) for r in results) == 1
    assert problems(studio.company) == []


def test_a_receipt_changes_while_finance_checks(studio):
    """Finance never agrees to files it has not seen."""
    request = bought(studio.ama)
    seen = version_of(request)
    receipt = request.receipts.get()
    results = at_the_same_moment(
        [
            lambda: check_purchase(studio.finance, request, seen),
            lambda: remove_receipt(studio.ama, request, receipt.pk),
        ]
    )
    assert sum(isinstance(r, RequestError) for r in results) == 1
    assert problems(studio.company) == []


def test_the_budget_drops_while_a_purchase_is_recorded(studio):
    request = approved(studio)
    quarter = Quarter.of(request.needed_on)
    today = timezone.localdate()
    at_the_same_moment(
        [
            lambda: record_purchase(studio.ama, request, 420_00, today),
            lambda: set_budget(
                studio.director, studio.department, quarter, 420_00, "Less."
            ),
        ]
    )
    room = room_for(studio.department, request.needed_on)
    assert (room.spent, room.left) == (420_00, 0)
    assert problems(studio.company) == []


def test_two_receipts_at_once_do_not_pass_the_limit(studio, monkeypatch):
    monkeypatch.setattr(purchases, "MOST_FILES", 2)
    request = bought(studio.ama)
    results = at_the_same_moment(
        [
            lambda n=n: add_receipt(
                studio.ama, request, "a.png", PNG + bytes([n])
            )
            for n in range(3)
        ]
    )
    assert sum(isinstance(r, RequestError) for r in results) == 2
    assert request.receipts.count() == 2
