"""Deputies, leavers, late answers and who looks after people."""

from datetime import UTC, date, datetime, timedelta

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from history.models import Entry
from people import services as people
from people.directory import Directory
from people.models import Deputy, Person, Role, RoleHolder
from people.services import PeopleError, appoint, leave, name_deputy
from spending import services
from spending.audit import problems
from spending.models import SpendRequest
from spending.routes import board, next_step, route_of
from spending.services import RequestError
from spending.workdays import after_working_days

from .conftest import BOTH, approve_all, draft, sent

pytestmark = pytest.mark.django_db(databases=BOTH)
TODAY = timezone.localdate


def deputise(person, deputy, days=5, starts=0):
    first = TODAY() + timedelta(days=starts)
    return name_deputy(
        person, person, deputy, first, first + timedelta(days=days)
    )


def answering(request, now=None):
    """Who may answer at that moment, with their capacity."""
    request = SpendRequest.objects.get(pk=request.pk)
    step = next_step(route_of(request, Directory(request.company_id, now)))
    return [(actor.person, actor.capacity) for actor in step.actors]


@pytest.mark.parametrize(
    "start, end",
    [
        # Monday morning to Thursday morning.
        (datetime(2027, 1, 4, 9, 0), datetime(2027, 1, 7, 9, 0)),
        # Wednesday, over a weekend, to Monday.
        (datetime(2027, 1, 6, 9, 0), datetime(2027, 1, 11, 9, 0)),
        (datetime(2027, 1, 8, 23, 59), datetime(2027, 1, 13, 23, 59)),
        # Saturday and Sunday both begin on Monday at midnight.
        (datetime(2027, 1, 9, 15, 0), datetime(2027, 1, 14, 0, 0)),
        (datetime(2027, 1, 10, 15, 0), datetime(2027, 1, 14, 0, 0)),
    ],
)
def test_three_working_days(start, end):
    found = after_working_days(start.replace(tzinfo=UTC), 3)
    assert found == end.replace(tzinfo=UTC)


def test_the_manager_joins_in_exactly_when_it_is_late(studio):
    request = sent(studio.ama)
    late = after_working_days(request.sent_at, 3)
    just_before = late - timedelta(microseconds=1)
    assert answering(request, just_before) == [(studio.manager, "holder")]
    assert answering(request, late) == [
        (studio.manager, "holder"),
        (studio.head, "backup"),
    ]
    with pytest.raises(RequestError, match="not waiting for you"):
        services.decide(studio.head, request, "approved", at=just_before)
    request = services.decide(studio.head, request, "approved", at=late)
    decision = request.decisions.get()
    assert request.status == "approved"
    assert decision.on_behalf_of == studio.manager
    assert problems(studio.company) == []


def test_nothing_is_approved_by_waiting(studio):
    request = sent(studio.ama)
    answering(request, timezone.now() + timedelta(days=400))
    request.refresh_from_db()
    assert request.status == "waiting"


def test_the_clock_starts_again_for_each_step(studio):
    request = sent(studio.ama, amount_pesewas=900_00)
    later = after_working_days(request.sent_at, 5)
    services.decide(studio.manager, request, "approved", at=later)
    assert answering(request, later) == [(studio.head, "holder")]


def test_a_deputy_answers_and_both_names_are_kept(studio):
    request = sent(studio.ama)
    deputise(studio.manager, studio.esi)
    assert answering(request) == [
        (studio.manager, "holder"),
        (studio.esi, "deputy"),
    ]
    request = services.decide(studio.esi, request, "approved")
    decision = request.decisions.get()
    assert (decision.decided_by, decision.on_behalf_of, decision.capacity) == (
        studio.esi,
        studio.manager,
        "deputy",
    )
    assert problems(studio.company) == []


def test_a_deputy_can_act_only_on_the_chosen_days(studio):
    request = sent(studio.ama)
    period = deputise(studio.manager, studio.esi, days=2, starts=1)
    day = timedelta(days=1)
    now = timezone.now()
    for days, allowed in [(0, 1), (1, 2), (3, 2)]:
        assert len(answering(request, now + days * day)) >= allowed
        found = [p for p, _ in answering(request, now + days * day)]
        assert (studio.esi in found) == (allowed == 2)
    after = [p for p, _ in answering(request, now + 4 * day)]
    assert studio.esi not in after
    people.cancel_deputy(studio.manager, period)
    during = [p for p, _ in answering(request, now + 2 * day)]
    assert studio.esi not in during
    assert problems(studio.company) == []


def test_a_deputy_cannot_pass_the_job_on(studio):
    request = sent(studio.ama)
    deputise(studio.manager, studio.esi)
    deputise(studio.esi, studio.other)
    assert studio.other not in [p for p, _ in answering(request)]


def test_a_deputy_cannot_answer_their_own_request(studio):
    deputise(studio.manager, studio.ama)
    request = sent(studio.ama)
    assert answering(request) == [
        (studio.manager, "holder"),
        (studio.head, "backup"),
    ]
    with pytest.raises(RequestError, match="your own"):
        services.decide(studio.ama, request, "approved")


def test_a_deputy_who_left_is_replaced_by_the_manager_above(studio):
    request = sent(studio.ama)
    deputise(studio.manager, studio.esi)
    leave(studio.admin, studio.esi)
    assert answering(request)[1:] == [(studio.head, "backup")]


def test_a_deputy_covers_every_step_of_that_one_person(studio):
    studio.ama.manager = studio.head
    studio.ama.save()
    deputise(studio.head, studio.esi)
    request = sent(studio.ama, amount_pesewas=900_00)
    request = services.decide(studio.esi, request, "approved")
    assert request.decisions.count() == 2
    assert request.status == "waiting"  # Finance has not answered.


def test_your_own_yes_does_not_count_for_someone_you_stand_in_for(studio):
    request = sent(studio.ama, amount_pesewas=900_00)
    deputise(studio.head, studio.manager)
    request = services.decide(studio.manager, request, "approved")
    assert request.decisions.count() == 1
    request = services.decide(studio.manager, request, "approved", step=2)
    assert request.decisions.last().on_behalf_of == studio.head


def test_one_deputy_for_everyone_is_still_one_person(studio):
    """A large request needs two people, not two roles."""
    for person in (studio.manager, studio.head, studio.finance):
        deputise(person, studio.esi)
    request = sent(studio.ama, amount_pesewas=6_000_00)
    for step in (1, 2, 3):
        request = services.decide(studio.esi, request, "approved", step=step)
    assert request.status == "waiting"
    assert request.steps.last().role == Role.SECOND_PERSON
    # The manager holds the last step, and Esi may not stand in again.
    assert answering(request) == [
        (studio.manager, "holder"),
        (studio.head, "backup"),
    ]
    with pytest.raises(RequestError, match="not waiting for you"):
        services.decide(studio.esi, request, "approved", step=4)
    services.decide(studio.manager, request, "approved", step=4)
    assert problems(studio.company) == []


def in_days(number):
    return TODAY() + timedelta(days=number)


@pytest.mark.parametrize(
    "deputy, first, last, message",
    [
        ("manager", 0, 1, "someone else"),
        ("esi", -1, 1, "in the past"),
        ("esi", 2, 1, "before the first"),
        ("esi", 0, 90, "90 days or fewer"),
        ("esi", 12, 20, "already a deputy"),
        ("other", 10, 10, "already a deputy"),
    ],
)
def test_deputies_that_are_refused(studio, deputy, first, last, message):
    deputise(studio.manager, studio.esi, days=2, starts=10)
    with pytest.raises(PeopleError, match=message):
        name_deputy(
            studio.manager,
            studio.manager,
            getattr(studio, deputy),
            in_days(first),
            in_days(last),
        )
    assert Deputy.objects.count() == 1


def test_naming_a_deputy_twice_does_it_once(studio):
    assert deputise(studio.manager, studio.esi) == deputise(
        studio.manager, studio.esi
    )
    assert Entry.objects.filter(action="deputy named").count() == 1


def test_only_an_administrator_names_deputies_for_others(studio):
    first = TODAY()
    with pytest.raises(PeopleError, match="only name a deputy for yourself"):
        name_deputy(studio.ama, studio.manager, studio.ama, first, first)
    with pytest.raises(PeopleError, match="power to approve"):
        name_deputy(studio.admin, studio.manager, studio.admin, first, first)
    name_deputy(studio.admin, studio.manager, studio.esi, first, first)


def test_the_database_refuses_two_deputies_at_once(studio):
    deputise(studio.manager, studio.esi)
    row = {
        "company": studio.company,
        "person": studio.manager,
        "starts_on": in_days(5),
        "ends_on": in_days(9),
    }
    with pytest.raises(IntegrityError, match="one_deputy_at_a_time"):
        with transaction.atomic():
            Deputy.objects.create(deputy=studio.other, **row)
    row["starts_on"] = in_days(6)
    Deputy.objects.create(deputy=studio.other, **row)


def test_leaving_hands_over_every_post(studio):
    request = sent(studio.ama, amount_pesewas=900_00)
    services.decide(studio.manager, request, "approved")
    leave(studio.admin, studio.head, studio.other)
    assert answering(request) == [(studio.other, "holder")]
    studio.manager.refresh_from_db()
    assert studio.manager.manager == studio.other
    with pytest.raises(RequestError, match="not waiting for you"):
        services.decide(studio.head, request, "approved", step=2)
    assert problems(studio.company) == []


def test_a_finished_decision_keeps_its_name(studio):
    request = sent(studio.ama)
    services.decide(studio.manager, request, "approved")
    leave(studio.admin, studio.manager, studio.other)
    request = SpendRequest.objects.get(pk=request.pk)
    route = route_of(request, Directory(request.company_id))
    assert route[0].person == studio.manager


def test_someone_can_take_over_from_their_own_manager(studio):
    leave(studio.admin, studio.head, studio.ama)
    managers = dict(Person.objects.values_list("pk", "manager_id"))
    assert managers[studio.ama.pk] == studio.chief.pk
    assert managers[studio.manager.pk] == studio.ama.pk
    assert managers[studio.esi.pk] == studio.manager.pk


def test_without_a_successor_requests_are_stuck_until_filled(studio):
    request = sent(studio.ama)
    leave(studio.admin, studio.manager)
    assert answering(request) == []
    assert board(studio.admin).stuck == [request]
    with pytest.raises(RequestError):
        services.decide(studio.head, request, "approved")
    late = after_working_days(request.sent_at, 9)
    assert answering(request, late) == []  # Never skipped.
    appoint(studio.admin, f"manager:{studio.ama.pk}", studio.other)
    assert board(studio.admin).stuck == []
    assert answering(request) == [(studio.other, "holder")]


def test_an_administrator_cannot_gain_power(studio):
    posts = [key for key, _, _ in people.posts_of(studio.company.pk)]
    assert len(posts) > 10
    for post in posts:
        with pytest.raises(PeopleError, match="power to approve"):
            appoint(studio.admin, post, studio.admin)
    with pytest.raises(PeopleError, match="power to approve"):
        leave(studio.admin, studio.head, studio.admin)
    with pytest.raises(PeopleError, match="another administrator"):
        leave(studio.admin, studio.admin)


def test_only_administrators_change_people(studio):
    with pytest.raises(PeopleError, match="Only an administrator"):
        leave(studio.chief, studio.ama)
    with pytest.raises(PeopleError, match="Only an administrator"):
        appoint(studio.chief, "role:it_lead", studio.ama)


def test_posts_that_cannot_be_given(studio):
    with pytest.raises(PeopleError, match="no such post"):
        appoint(studio.admin, "head:0", studio.ama)
    with pytest.raises(PeopleError, match="works for them"):
        appoint(studio.admin, f"manager:{studio.head.pk}", studio.ama)
    with pytest.raises(PeopleError, match="works for them"):
        appoint(studio.admin, f"manager:{studio.head.pk}", studio.head)
    leave(studio.admin, studio.esi)
    with pytest.raises(PeopleError, match="still works here"):
        appoint(studio.admin, "role:it_lead", studio.esi)


def test_changing_a_company_role(studio):
    appoint(studio.admin, "role:it_lead", studio.other)
    appoint(studio.admin, "role:it_lead", studio.other)
    assert RoleHolder.objects.get(role=Role.IT_LEAD).person == studio.other
    assert Entry.objects.filter(action="appointed").count() == 1


def test_changes_behind_the_history_are_noticed(studio):
    period = deputise(studio.manager, studio.esi)
    Deputy.objects.filter(pk=period.pk).update(deputy=studio.other)
    Person.objects.filter(pk=studio.it.pk).update(is_active=False)
    assert problems(studio.company) == [
        f"Deputy period {period.pk} does not match the history.",
        f"Person {studio.it.pk} was switched on or off without a history"
        " entry.",
    ]


def test_questions(studio):
    request = sent(studio.ama)
    with pytest.raises(RequestError, match="not waiting for you"):
        services.ask(studio.head, request, "Why?")
    question = services.ask(studio.manager, request, "Why six?")
    assert services.ask(studio.manager, request, " Why six? ") == question
    with pytest.raises(RequestError, match="Another question"):
        services.ask(studio.manager, request, "And when?")
    assert [r.pk for r in board(studio.manager).asked] == [request.pk]
    assert board(studio.manager).mine == []
    with pytest.raises(RequestError, match="Only the person asking"):
        services.reply(studio.esi, request, question.pk, "Because.")
    services.reply(studio.ama, request, question.pk, "One each.")
    services.reply(studio.ama, request, question.pk, "One each.")
    with pytest.raises(RequestError, match="already replied"):
        services.reply(studio.ama, request, question.pk, "Two each.")
    assert [r.pk for r in board(studio.manager).mine] == [request.pk]
    assert request.history.count() == 3
    assert problems(studio.company) == []


def test_waiting_for_a_reply_does_not_make_the_approver_late(studio):
    request = sent(studio.ama)
    long_after = after_working_days(request.sent_at, 10)
    question = services.ask(studio.manager, request, "Why?")
    assert answering(request, long_after) == [(studio.manager, "holder")]
    services.reply(studio.ama, request, question.pk, "Because.", at=long_after)
    assert len(answering(request, long_after)) == 1
    assert len(answering(request, after_working_days(long_after, 3))) == 2


def test_an_approver_can_decide_without_waiting_for_the_reply(studio):
    request = sent(studio.ama)
    question = services.ask(studio.manager, request, "Why?")
    services.decide(studio.manager, request, "approved")
    with pytest.raises(RequestError, match="no longer needs"):
        services.reply(studio.ama, request, question.pk, "Because.")


def now_with(request, **changes):
    names = services.CONTENTS
    return {name: getattr(request, name) for name in names} | changes


def test_changing_a_request_asks_everyone_again(studio):
    request = sent(studio.ama)
    question = services.ask(studio.manager, request, "Why?")
    bigger = now_with(request, amount_pesewas=900_00)
    request = services.change(studio.ama, request, bigger, 1)
    assert (request.revision, request.number) == (2, 1)
    assert request.counted_pesewas == 900_00  # Not added to itself.
    with pytest.raises(RequestError, match="no longer needs"):
        services.reply(studio.ama, request, question.pk, "Because.")
    asked = approve_all_at(request, 2)
    assert asked == [studio.manager, studio.head, studio.finance]
    assert problems(studio.company) == []


def approve_all_at(request, revision):
    asked = []
    while request.status == "waiting":
        step = next_step(route_of(request, Directory(request.company_id)))
        request = services.decide(
            step.person,
            request,
            "approved",
            step=step.position,
            revision=revision,
        )
        asked.append(step.person)
    return asked


def test_earlier_answers_stop_counting(studio):
    request = sent(studio.ama, amount_pesewas=900_00)
    services.decide(studio.manager, request, "approved")
    smaller = now_with(request, amount_pesewas=100_00)
    request = services.change(studio.ama, request, smaller, 1)
    assert request.status == "waiting"
    assert answering(request) == [(studio.manager, "holder")]
    # Their old page is still open, and shows the first amount.
    with pytest.raises(RequestError, match="changed after you opened"):
        services.decide(studio.manager, request, "approved")


def test_changes_that_are_refused(studio):
    request = sent(studio.ama)
    with pytest.raises(RequestError, match="Only the person asking"):
        services.change(studio.esi, request, now_with(request), 1)
    with pytest.raises(RequestError, match="Nothing is different"):
        services.change(studio.ama, request, now_with(request), 1)
    late = now_with(request, needed_on=date(2020, 1, 1))
    with pytest.raises(RequestError, match="has passed"):
        services.change(studio.ama, request, late, 1)
    new = now_with(request, title="Longer covers")
    services.change(studio.ama, request, new, 1)
    services.change(studio.ama, request, new, 1)  # Pressed twice.
    assert request.history.count() == 2
    with pytest.raises(RequestError, match="another window"):
        services.change(studio.ama, request, now_with(request), 1)
    approved = sent(studio.esi)
    approve_all(approved)
    with pytest.raises(RequestError, match="no longer waiting"):
        services.change(studio.esi, approved, now_with(approved), 1)
    drafted = draft(studio.ama)
    with pytest.raises(RequestError, match="no longer waiting"):
        services.change(studio.ama, drafted, now_with(drafted), 1)
