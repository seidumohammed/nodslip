"""Who must agree, for every limit and every awkward person."""

from datetime import timedelta

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from people.directory import Directory
from people.models import Role, RoleHolder
from rules.matching import Purchase, Rule, matching_roles
from rules.models import RuleSet
from rules.services import RulesError, publish
from rules.starting import STARTING_RULES, TWO_PEOPLE_ABOVE
from spending import services
from spending.audit import problems
from spending.models import Decision, SpendRequest
from spending.routes import next_step, route_of
from spending.services import RequestError

from .conftest import BOTH, approve_all, draft, make_company, sent

pytestmark = pytest.mark.django_db(databases=BOTH)

SMALL = ["manager"]
MIDDLE = [*SMALL, "department_head"]
LARGE = [*MIDDLE, "finance_lead"]
LARGEST = [*MIDDLE, "finance_director", "chief_executive"]


def roles(amount, category="equipment", new_supplier=False):
    purchase = Purchase(amount, category, 1, new_supplier)
    return [role for role, _ in matching_roles(STARTING_RULES, purchase)]


@pytest.mark.parametrize(
    "amount, expected",
    [
        (1, SMALL),
        (500_00, SMALL),
        (500_01, MIDDLE),
        (5_000_00, MIDDLE),
        (5_000_01, LARGE),
        (25_000_00, LARGE),
        (25_000_01, LARGEST),
        (10_000_000_00, LARGEST),
    ],
)
def test_amounts_on_and_just_past_each_limit(amount, expected):
    assert roles(amount) == expected


def test_software_adds_the_it_lead_at_any_amount():
    assert roles(1, "software") == ["manager", "it_lead"]
    assert roles(30_000_00, "software") == [
        "manager",
        "department_head",
        "it_lead",
        "finance_director",
        "chief_executive",
    ]


def test_a_new_supplier_adds_finance_above_the_limit():
    assert roles(500_00, new_supplier=True) == SMALL
    assert roles(500_01, new_supplier=True) == LARGE


def test_a_role_is_asked_once_with_every_reason():
    purchase = Purchase(6_000_00, "equipment", 1, True)
    asked = dict(matching_roles(STARTING_RULES, purchase))
    assert asked["finance_lead"] == [
        "above GH₵\u00a05,000",
        "a supplier not used before, above GH₵\u00a0500",
    ]


def test_a_rule_can_name_one_department():
    rule = Rule("it_lead", department=2)
    assert not rule.matches(Purchase(1, "other", 1))
    assert rule.matches(Purchase(1, "other", 2))


def test_rules_survive_being_saved(studio):
    assert RuleSet.objects.get().parsed() == STARTING_RULES


def test_everyone_is_asked_in_order(studio):
    request = sent(studio.ama, amount_pesewas=30_000_00)
    assert approve_all(request) == [
        studio.manager,
        studio.head,
        studio.finance,
        studio.director,
        studio.chief,
    ]
    request.refresh_from_db()
    assert request.status == "approved"
    assert problems(studio.company) == []


def test_nobody_can_answer_before_their_turn(studio):
    request = sent(studio.ama, amount_pesewas=900_00)
    for step in (1, 2):
        with pytest.raises(RequestError, match="not waiting for you"):
            services.decide(studio.head, request, "approved", step=step)


def test_one_refusal_ends_it(studio):
    request = sent(studio.ama, amount_pesewas=900_00)
    services.decide(studio.manager, request, "approved")
    request = services.decide(
        studio.head, request, "refused", "Not this year.", step=2
    )
    assert request.status == "refused"
    with pytest.raises(RequestError, match="no longer waiting"):
        services.decide(studio.finance, request, "approved", step=3)


def test_a_supplier_is_new_until_something_is_approved(studio):
    first = sent(studio.ama, amount_pesewas=900_00)
    assert first.steps.count() == 3
    assert sent(studio.esi, amount_pesewas=900_00).steps.count() == 3
    approve_all(first)
    assert sent(studio.other, amount_pesewas=900_00).steps.count() == 2


def test_a_split_purchase_is_added_up(studio):
    sent(studio.ama, amount_pesewas=300_00)
    second = sent(studio.ama, amount_pesewas=300_00)
    assert second.counted_pesewas == 600_00
    assert second.steps.count() == 3


def test_what_does_not_count_towards_a_split(studio):
    long_ago = timezone.now() - timedelta(days=31)
    services.send(studio.ama, draft(studio.ama), long_ago)
    services.withdraw(studio.ama, sent(studio.ama))
    refused = sent(studio.ama)
    services.decide(studio.manager, refused, "refused", "No.")
    sent(studio.esi)
    elsewhere = services.supplier_named(studio.company, "Oakline")
    sent(studio.ama, supplier=elsewhere)
    draft(studio.ama)
    assert sent(studio.ama).counted_pesewas == 420_00


def asked(request):
    directory = Directory(request.company_id)
    return [step.person for step in route_of(request, directory)]


@pytest.mark.parametrize(
    "who, amount, expected",
    [
        ("manager", 100_00, ["head"]),
        ("head", 900_00, ["chief", "chief", "finance"]),
        ("finance", 900_00, ["director", "head", "director"]),
        ("chief", 100_00, ["director"]),
        (
            "chief",
            30_000_00,
            ["director", "head", "finance", "director", "director"],
        ),
    ],
)
def test_nobody_is_asked_about_their_own(studio, who, amount, expected):
    person = getattr(studio, who)
    people = asked(sent(person, amount_pesewas=amount))
    assert person not in people
    assert people == [getattr(studio, name) for name in expected]


def test_one_answer_counts_for_every_step_you_hold(studio):
    request = sent(studio.head, amount_pesewas=900_00)
    request = services.decide(studio.chief, request, "approved")
    assert request.decisions.count() == 2
    assert request.status == "waiting"
    assert request.history.count() == 2


def one_holder_of_everything(studio):
    """One person is the manager, the head and the finance lead."""
    studio.ama.manager = studio.head
    studio.ama.save()
    RoleHolder.objects.filter(role=Role.FINANCE_LEAD).update(
        person=studio.head
    )


@pytest.mark.parametrize(
    "amount, people", [(5_000_00, ["head"]), (5_000_01, ["head", "chief"])]
)
def test_a_large_request_needs_two_different_people(studio, amount, people):
    one_holder_of_everything(studio)
    request = sent(studio.ama, amount_pesewas=amount)
    assert approve_all(request) == [getattr(studio, p) for p in people]


def test_a_second_person_is_added_if_jobs_change_while_waiting(studio):
    request = sent(studio.ama, amount_pesewas=6_000_00)
    assert request.steps.count() == 3
    one_holder_of_everything(studio)
    request = services.decide(studio.head, request, "approved")
    assert request.status == "waiting"
    assert request.steps.last().role == Role.SECOND_PERSON
    assert approve_all(request) == [studio.chief]
    assert problems(studio.company) == []


def test_a_waiting_step_follows_the_role(studio):
    request = sent(studio.ama, amount_pesewas=900_00)
    services.decide(studio.manager, request, "approved")
    studio.department.head = studio.other
    studio.department.save()
    request = SpendRequest.objects.get(pk=request.pk)
    assert asked(request)[:2] == [studio.manager, studio.other]


def test_an_empty_role_stops_the_request_from_being_sent(studio):
    RoleHolder.objects.filter(role=Role.IT_LEAD).delete()
    with pytest.raises(RequestError, match="as IT lead"):
        sent(studio.ama, category="software")


def test_new_rules_leave_waiting_requests_alone(studio):
    request = sent(studio.ama, amount_pesewas=900_00)
    publish(studio.company, studio.it, [Rule(Role.IT_LEAD)], "IT decides.")
    assert request.steps.count() == 3
    assert approve_all(request)[0] == studio.manager
    later = sent(studio.ama, amount_pesewas=900_00)
    assert (later.rule_set.version, asked(later)) == (2, [studio.it])
    assert problems(studio.company) == []


@pytest.mark.parametrize(
    "rules, message",
    [
        ([], "Some requests for GH₵\u00a00.01 would need nobody"),
        ([Rule("manager", above=500_00)], "need nobody"),
        ([Rule("manager", up_to=500_00)], "500.01 would need nobody"),
        (
            [
                Rule("manager", up_to=500_00),
                Rule("it_lead", above=600_00),
            ],
            "500.01 would need nobody",
        ),
        ([Rule("manager", new_supplier=True)], "need nobody"),
        ([Rule("manager", category="software")], "need nobody"),
        ([Rule("manager"), Rule("cook")], "not a role"),
        ([Rule("manager"), Rule("it_lead", category="x")], "not a type"),
        ([Rule("manager"), Rule("it_lead", department=0)], "unknown"),
        ([Rule("manager", above=5, up_to=5)], "can never match"),
    ],
)
def test_rules_with_a_gap_cannot_be_published(studio, rules, message):
    with pytest.raises(RulesError, match=message):
        publish(studio.company, studio.it, rules, "Try.")
    assert RuleSet.objects.count() == 1


def test_rules_need_someone_in_each_role(studio):
    studio.it.is_active = False
    studio.it.save()
    studio.department.head = None
    studio.department.save()
    with pytest.raises(RulesError) as caught:
        publish(studio.company, studio.it, STARTING_RULES, "Try.")
    assert caught.value.problems == [
        "Nobody is the IT lead.",
        "A department has no head.",
    ]


def test_the_database_keeps_steps_and_rules_with_their_owners(studio):
    first = sent(studio.ama)
    second = sent(studio.esi)
    with pytest.raises(IntegrityError, match="answers_its_own_request"):
        with transaction.atomic():
            Decision.objects.create(
                request=first,
                step=second.steps.get(),
                requester=studio.ama,
                decided_by=studio.manager,
                revision=1,
                outcome="approved",
                created_at=timezone.now(),
            )
    rival = make_company("Rival")
    theirs = RuleSet.objects.get(company=rival.company)
    with pytest.raises(IntegrityError, match="follows_its_own_company"):
        with transaction.atomic():
            SpendRequest.objects.filter(pk=first.pk).update(rule_set=theirs)


def test_the_limit_for_two_people_matches_the_plan():
    assert TWO_PEOPLE_ABOVE == 5_000_00


def test_next_step_of_a_finished_route(studio):
    request = sent(studio.ama)
    approve_all(request)
    request = SpendRequest.objects.get(pk=request.pk)
    directory = Directory(request.company_id)
    assert next_step(route_of(request, directory)) is None
