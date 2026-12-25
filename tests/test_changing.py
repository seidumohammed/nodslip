"""New versions of the rules: the editor, the trial, and moving."""

from datetime import timedelta
from importlib import import_module

import pytest
from django.db import connection
from django.utils import timezone

from history.models import Entry
from people.directory import Directory
from people.models import Department, Role, RoleHolder
from people.services import PeopleError, create_company
from rules.changing import (
    change_rules,
    differences,
    trial_of,
    try_out,
    waiting_on_older,
)
from rules.forms import MOST_RULES, RulesForm, as_typed
from rules.matching import Purchase, Rule, matching_roles
from rules.models import RuleSet
from rules.services import RulesError, current_rules, rule_problems
from rules.setup import gaps
from rules.starting import STARTING_RULES, TWO_PEOPLE_ABOVE, starting_rules
from spending import services
from spending.audit import problems
from spending.models import SpendRequest
from spending.routes import purchase_of
from spending.sample import COMPANY, fill
from spending.services import RequestError, move

from .conftest import (
    BOTH,
    approve_all,
    contents,
    make_company,
    sent,
    signed_in,
    text_of,
)
from .test_setup import founded

pytestmark = pytest.mark.django_db(databases=BOTH)
NEW = starting_rules(small=1_000_00)
WHY = "Small purchases took too long."


def publish_new(studio, rules=NEW, limit=TWO_PEOPLE_ABOVE, **more):
    version = current_rules(studio.company.pk).version
    return change_rules(studio.admin, version, rules, limit, WHY, **more)


def again(request):
    return SpendRequest.objects.get(pk=request.pk)


def roles_of(request):
    request = again(request)
    return [
        step.role
        for step in request.steps.all()
        if step.revision == request.revision
    ]


# Publishing


def test_a_new_version_applies_from_then_on(studio):
    before = sent(studio.ama, amount_pesewas=900_00)
    assert publish_new(studio).version == 2
    after = sent(studio.esi, amount_pesewas=900_00)
    assert "department_head" in roles_of(before)
    assert roles_of(after) == ["manager"]
    entry = Entry.objects.get(action="rules published")
    assert entry.actor == studio.admin
    assert (entry.details["version"], entry.details["note"]) == (2, WHY)
    assert problems(studio.company) == []


def test_only_an_administrator_with_a_reason_and_a_change(studio):
    with pytest.raises(PeopleError, match="Only an administrator"):
        change_rules(studio.head, 1, NEW, None, WHY)
    with pytest.raises(PeopleError, match="Say what changes"):
        change_rules(studio.admin, 1, NEW, None, "  ")
    with pytest.raises(PeopleError, match="Nothing is different"):
        publish_new(studio, STARTING_RULES[::-1])
    assert RuleSet.objects.count() == 1


def test_a_second_press_is_not_a_second_version(studio):
    first = publish_new(studio)
    assert change_rules(studio.admin, 1, NEW, TWO_PEOPLE_ABOVE, WHY) == first
    assert RuleSet.objects.count() == 2


def test_someone_elses_version_is_not_overwritten(studio):
    studio.other.is_admin = True
    studio.other.save()
    publish_new(studio)
    for rules in (NEW, starting_rules(small=700_00)):
        with pytest.raises(PeopleError, match="Version 2 was published"):
            change_rules(studio.other, 1, rules, TWO_PEOPLE_ABOVE, WHY)
    assert RuleSet.objects.count() == 2


def test_rules_that_leave_a_gap_stay_out(studio):
    with pytest.raises(RulesError, match="would need nobody"):
        publish_new(studio, [Rule(Role.MANAGER, above=500_00)])
    assert not Entry.objects.filter(action="rules published").exists()


def test_the_first_rules_are_started_elsewhere(db):
    admin = founded()
    with pytest.raises(PeopleError, match="Start your first rules"):
        change_rules(admin, 1, NEW, None, WHY)
    answer = signed_in(admin).get("/rules/change")
    assert answer.url == "/rules/start"


# Checks


def test_types_and_departments_named_by_a_rule_are_all_tried(studio):
    """Only one department is without anyone, for one type."""
    second = Department.objects.create(
        company=studio.company, name="Design", head=studio.other
    )
    everyone = Rule(Role.MANAGER, department=studio.department.pk)
    most = [
        Rule(Role.MANAGER, department=second.pk, category=kind)
        for kind in ("equipment", "software", "services", "venue", "print")
    ]
    last = [
        Rule(Role.MANAGER, department=second.pk, category=kind)
        for kind in ("training", "other")
    ]
    assert rule_problems(studio.company, [everyone, *most, *last]) == []
    assert (
        "need nobody"
        in rule_problems(studio.company, [everyone, *most, last[0]])[0]
    )
    Department.objects.create(
        company=studio.company, name="Sales", head=studio.other
    )
    assert (
        "need nobody"
        in rule_problems(studio.company, [everyone, *most, *last])[0]
    )


def test_gaps_look_at_every_type_a_rule_names(studio):
    """The IT lead reports to nobody who is left to answer."""
    for person in (studio.chief, studio.director, studio.finance):
        person.is_active = False
        person.save()
    rules = [Rule(Role.MANAGER), Rule(Role.IT_LEAD, category="training")]
    found = [str(gap) for gap in gaps(studio.company.pk, rules, None)]
    assert "It of Studio cannot ask for any money for training" not in found
    assert any(text.startswith("It of Studio cannot") for text in found)
    assert not any(text.startswith("Ama") for text in found)


# Comparing


def test_differences_in_words():
    old = trial_of(STARTING_RULES, 5_000_00)
    new = trial_of(
        [
            Rule(Role.MANAGER),
            Rule(Role.DEPARTMENT_HEAD, above=1_000_00),
            Rule(Role.FINANCE_LEAD, above=5_000_00, up_to=25_000_00),
            Rule(Role.FINANCE_DIRECTOR, above=25_000_00),
            Rule(Role.CHIEF_EXECUTIVE, above=25_000_00),
            Rule(Role.FINANCE_LEAD, above=500_00, new_supplier=True),
            Rule(Role.IT_LEAD, department=7),
        ],
        None,
    )
    found = [
        (d.kind, d.role, d.before, d.after)
        for d in differences(old, new, {7: "Events"})
    ]
    assert found == [
        (
            "changed",
            "Department head",
            "above GH₵\u00a0500",
            "above GH₵\u00a01,000",
        ),
        ("added", "IT lead", "", "in Events"),
        ("removed", "IT lead", "software", ""),
        ("removed", "Two different people", "above GH₵\u00a05,000", ""),
    ]
    assert differences(old, old, {}) == []


def test_what_the_rules_saw_is_kept_with_each_request(db):
    """Every sample request, tried again, gives its own route."""
    company = create_company(COMPANY)
    fill(company)
    tried = 0
    for request in SpendRequest.objects.exclude(status="draft"):
        again_asked = matching_roles(
            request.rule_set.parsed(), purchase_of(request)
        )
        saved = [
            (step.role, step.reasons)
            for step in request.steps.all()
            if step.role not in (Role.SECOND_PERSON, Role.OVER_BUDGET)
        ]
        assert again_asked == saved, request.reference
        tried += 1
    assert tried == 16


def test_the_migration_finds_the_same_facts(db):
    fill(create_company(COMPANY))
    sent_ones = SpendRequest.objects.exclude(status="draft")
    kept = dict(sent_ones.values_list("pk", "new_supplier"))
    assert set(kept.values()) == {True, False}
    step = import_module("spending.migrations.0012_new_supplier")
    SpendRequest.objects.update(new_supplier=None)
    with connection.cursor() as cursor:
        cursor.execute(step.WORK_OUT)
    assert dict(sent_ones.values_list("pk", "new_supplier")) == kept


def test_trying_rules_on_earlier_requests(studio):
    company = studio.company.pk
    small = sent(studio.ama)
    middle = sent(studio.esi, amount_pesewas=900_00)
    old = sent(studio.esi, amount_pesewas=901_00)
    SpendRequest.objects.filter(pk=old.pk).update(
        sent_at=timezone.now() - timedelta(days=366)
    )
    trial = try_out(company, current_rules(company), trial_of(NEW, None))
    assert trial.tried == 2
    assert [item.request for item in trial.different] == [middle]
    item = trial.different[0]
    assert item.before == ["Manager", "Department head", "Finance lead"]
    assert item.after == ["Manager"]
    assert item.effect == "Fewer people"
    assert (trial.answers_before, trial.answers_after) == (4, 2)
    assert roles_of(small) == ["manager"]
    assert SpendRequest.objects.filter(revision=1).count() == 3


def test_a_trial_costs_the_same_however_many(
    studio, django_assert_num_queries
):
    old, new = current_rules(studio.company.pk), trial_of(NEW, None)
    for count in (1, 5):
        for _ in range(count):
            sent(studio.ama)
        with django_assert_num_queries(5):
            try_out(studio.company.pk, old, new)


# Moving


def test_moving_asks_everyone_again_under_the_new_rules(studio):
    request = sent(studio.ama, amount_pesewas=900_00)
    services.decide(studio.manager, request, "approved")
    publish_new(studio, starting_rules(small=100_00), None)
    assert list(waiting_on_older(studio.company.pk)) == [request]
    moved = move(studio.admin, request, 2, "The old limits were wrong.")
    assert (moved.revision, moved.rule_set.version) == (2, 2)
    assert moved.requester == studio.ama
    assert moved.amount_pesewas == 900_00
    assert not waiting_on_older(studio.company.pk).exists()
    with pytest.raises(RequestError, match="changed after you opened it"):
        services.decide(studio.head, request, "approved", step=2)
    assert approve_all_of(moved) == [
        studio.manager,
        studio.head,
        studio.finance,
    ]
    entry = Entry.objects.get(action="moved")
    assert (entry.actor, entry.request) == (studio.admin, request)
    assert entry.details["why"] == "The old limits were wrong."
    assert problems(studio.company) == []


def approve_all_of(request):
    asked = []
    while request.status == "waiting":
        directory = Directory(request.company_id)
        step = services.next_step(services.route_of(request, directory))
        asked.append(step.person)
        request = services.decide(
            step.person,
            request,
            "approved",
            step=step.position,
            revision=request.revision,
        )
    return asked


def test_a_move_keeps_the_facts_of_the_request(studio):
    """Nothing gets easier because time has passed."""
    long_ago = timezone.now() - timedelta(days=29)
    first = services.save_draft(
        studio.ama,
        "11111111-1111-4111-8111-111111111111",
        contents(studio.ama, amount_pesewas=400_00),
    )
    services.send(studio.ama, first, long_ago)
    second = sent(studio.ama, amount_pesewas=400_00)
    assert (second.counted_pesewas, second.new_supplier) == (800_00, True)
    approve_all(first)  # Now the supplier has been used.
    publish_new(studio, starting_rules(small=600_00))
    later = timezone.now() + timedelta(days=5)
    moved = move(studio.admin, second, 2, WHY, later)
    assert (moved.counted_pesewas, moved.new_supplier) == (800_00, True)
    assert roles_of(moved) == ["manager", "department_head", "finance_lead"]
    assert problems(studio.company) == []


def test_who_can_move_what(studio):
    request = sent(studio.ama)
    done = sent(studio.esi)
    approve_all(done)
    publish_new(studio)
    with pytest.raises(PeopleError, match="Only an administrator"):
        move(studio.head, request, 2, WHY)
    with pytest.raises(RequestError, match="Give a reason"):
        move(studio.admin, request, 2, " ")
    with pytest.raises(RequestError, match="Newer rules"):
        move(studio.admin, request, 1, WHY)
    with pytest.raises(RequestError, match="no longer waiting"):
        move(studio.admin, done, 2, WHY)
    rival = make_company("Rival")
    with pytest.raises(RequestError, match="no such request"):
        move(rival.admin, request, 2, WHY)
    move(studio.admin, request, 2, WHY)
    assert move(studio.admin, request, 2, WHY).revision == 2
    assert Entry.objects.filter(action="moved").count() == 1


def test_a_move_needs_someone_for_every_step(studio):
    request = sent(studio.ama)
    publish_new(studio, [Rule(Role.MANAGER), Rule(Role.IT_LEAD)])
    studio.it.is_active = False
    studio.it.save()
    with pytest.raises(RequestError, match="as IT lead"):
        move(studio.admin, request, 2, WHY)
    assert again(request).revision == 1


# The pages


def typed(studio, **changes):
    return as_typed(current_rules(studio.company.pk)) | changes


def test_what_is_typed_matches_what_is_saved(studio):
    form = RulesForm(typed(studio), studio.company.pk)
    assert form.is_valid()
    assert form.chosen() == (STARTING_RULES, TWO_PEOPLE_ABOVE)


def test_from_the_editor_to_a_new_version(studio):
    waiting = sent(studio.ama, amount_pesewas=900_00)
    admin = signed_in(studio.admin)
    assert "/rules/change" in text_of(admin.get("/rules"))
    page = text_of(admin.get("/rules/change"))
    assert 'name="2-above" value="5,000"' in page
    change = typed(studio, **{"1-above": "1,000"})
    page = text_of(admin.post("/rules/change", change | {"check": "1"}))
    assert "1 of 1 request from the last 365 days" in page
    assert "Changed: Department head" in page
    assert waiting.reference in page
    assert waiting.title not in page  # Not for administrators to read.
    assert RuleSet.objects.count() == 1
    unexplained = admin.post("/rules/change", change | {"publish": "1"})
    assert unexplained.status_code == 422
    assert RuleSet.objects.count() == 1
    done = change | {"publish": "1", "note": WHY}
    answer = admin.post("/rules/change", done, follow=True)
    assert "Version 2 is in force" in text_of(answer)
    assert "1 waiting request follows" in text_of(answer)
    versions = text_of(signed_in(studio.ama).get("/rules/versions"))
    assert "From version 1 to version 2" in versions
    assert WHY in versions


def test_rows_are_added_and_removed_without_saving(studio):
    admin = signed_in(studio.admin)
    page = text_of(admin.post("/rules/change", typed(studio) | {"add": "1"}))
    assert "Rule 8" in page
    assert 'name="rows" value="8"' in page
    page = text_of(
        admin.post("/rules/change", typed(studio) | {"remove": "0"})
    )
    assert 'name="rows" value="6"' in page
    assert "would need nobody" in page  # The manager was in that row.
    full = {"rows": MOST_RULES, "add": "1"}
    page = text_of(admin.post("/rules/change", typed(studio) | full))
    assert f"Rule {MOST_RULES + 1}" not in page
    assert RuleSet.objects.count() == 1


@pytest.mark.parametrize(
    "change, message",
    [
        ({"0-role": "", "0-above": "5"}, "Choose who to ask"),
        ({"0-above": "500", "0-up_to": "500"}, "must be more than"),
        ({"0-above": "lots"}, "Enter an amount in numbers"),
        ({"0-role": "over_budget"}, "Select a valid choice"),
        (
            {"0-role": "department_head", "0-above": "500"},
            "This rule is here twice",
        ),
        ({"two_people_above": "-1"}, "Enter an amount in numbers"),
    ],
)
def test_mistakes_are_marked(studio, change, message):
    admin = signed_in(studio.admin)
    answer = admin.post(
        "/rules/change", typed(studio, **change) | {"check": "1"}
    )
    assert answer.status_code == 422
    assert message in text_of(answer)


def test_another_companys_department_is_not_a_choice(studio):
    rival = make_company("Rival")
    change = {"0-department": rival.department.pk, "check": "1"}
    answer = signed_in(studio.admin).post(
        "/rules/change", typed(studio, **change)
    )
    assert answer.status_code == 422
    assert "Rival" not in text_of(answer)


def test_the_preview_follows_what_is_typed(studio):
    admin = signed_in(studio.admin)
    page = text_of(
        admin.post("/rules/change/preview", typed(studio, **{"1-above": "7"}))
    )
    assert "Above GH₵\u00a07" in page or "above GH₵\u00a07" in page
    page = text_of(
        admin.post("/rules/change/preview", typed(studio, **{"1-above": "x"}))
    )
    assert "cannot be read yet" in page


def test_a_warning_when_the_change_is_about_your_own_role(studio):
    studio.department.head = studio.admin
    studio.department.save()
    change = typed(studio, **{"1-above": "1,000", "check": "1"})
    page = text_of(signed_in(studio.admin).post("/rules/change", change))
    assert "You answer as Department head yourself" in page


def test_the_pages_are_for_administrators(studio):
    ama = signed_in(studio.ama)
    for address in ("/rules/change", "/rules/waiting"):
        assert ama.get(address).status_code == 404
        assert ama.post(address, typed(studio)).status_code == 404
    preview = ama.post("/rules/change/preview", typed(studio))
    assert preview.status_code == 404
    assert "/rules/change" not in text_of(ama.get("/rules"))
    assert ama.get("/rules/versions").status_code == 200
    assert ama.get("/rules/versions?new=9").status_code == 404


def test_moving_from_the_page_and_who_hears_about_it(studio):
    first = sent(studio.ama, amount_pesewas=900_00)
    second = sent(studio.esi, amount_pesewas=900_00)
    services.decide(studio.manager, first, "approved")
    publish_new(studio, starting_rules(small=800_00))
    admin = signed_in(studio.admin)
    page = text_of(admin.get("/rules/waiting"))
    assert "1 answer so far" in page
    assert " checked" not in page
    assert text_of(admin.get("/rules/waiting?all=1")).count(" checked") == 2
    typed_why = {"version": 2, "why": "The new limits are fairer."}
    answer = admin.post("/rules/waiting", typed_why)
    assert "Choose at least one" in text_of(answer)
    answer = admin.post(
        "/rules/waiting", typed_why | {"request": [str(first.pk)]}, follow=True
    )
    assert f"Moved to version 2: {first.reference}." in text_of(answer)
    assert again(second).revision == 1
    for person, address in [
        (studio.ama, "/"),
        (studio.manager, "/to-decide"),
        (studio.ama, f"/requests/{first.pk}"),
    ]:
        page = text_of(signed_in(person).get(address))
        assert "The new limits are fairer." in page
    for person, address in [(studio.esi, "/"), (studio.head, "/to-decide")]:
        page = text_of(signed_in(person).get(address))
        assert "The new limits are fairer." not in page


def test_one_problem_does_not_stop_the_other_moves(studio):
    """Nobody is the IT lead, and only one request needs that role."""
    plain, software = sent(studio.ama), sent(studio.ama, category="software")
    publish_new(studio)
    RoleHolder.objects.filter(role=Role.IT_LEAD).delete()
    answer = signed_in(studio.admin).post(
        "/rules/waiting",
        {
            "version": 2,
            "why": WHY,
            "request": [str(plain.pk), str(software.pk), "nonsense"],
        },
        follow=True,
    )
    page = text_of(answer)
    assert f"Moved to version 2: {plain.reference}." in page
    assert f"{software.reference} stays: Nobody can answer" in page
    assert problems(studio.company) == []


def test_an_unknown_supplier_fact_asks_more_people(studio):
    request = sent(studio.ama, amount_pesewas=900_00)
    request.new_supplier = None
    assert purchase_of(request) == Purchase(
        900_00, "equipment", studio.department.pk, True
    )
