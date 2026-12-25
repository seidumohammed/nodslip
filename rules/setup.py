"""Getting a new company ready, up to its first approval rules."""

from dataclasses import dataclass, replace

from django.db import transaction
from django.utils import timezone

from history.services import record_about_company
from people.directory import Directory
from people.models import COMPANY_ROLES, Company, Department, Person, Role
from people.services import PeopleError, setting_up, start_as_admin
from spending.budgets import Quarter
from spending.categories import Category
from spending.models import Budget
from spending.money import short
from spending.routes import plan

from .matching import Purchase
from .models import RuleSet
from .services import RulesError, publish, rule_problems

NOTE = "The first rules, chosen when the company was set up."


class AlreadyStartedError(PeopleError):
    """The company has rules. Often the button was pressed twice."""


@dataclass(frozen=True)
class Gap:
    """What someone could not ask for, and whose answer is missing."""

    person: Person
    above: int  # In pesewas. Zero means any amount.
    kind: str
    role: str

    def __str__(self):
        what = f"more than {short(self.above)}" if self.above else "any money"
        why = f"nobody else could answer as {Role(self.role).in_words}"
        if self.role == Role.SECOND_PERSON:
            why = "two people must agree, and there is only one"
        return f"{self.person.name} cannot ask for {what}{self.kind}: {why}."


def kinds_of(rules):
    """Purchases to try for each person, and how to describe them.

    An empty type stands for every type that no rule names.
    """
    kinds = [("", False, "")]
    if any(rule.new_supplier for rule in rules):
        kinds.append(("", True, " from a new supplier"))
    named = {rule.category for rule in rules}
    kinds += [
        (kind.value, False, f" for {kind.label.lower()}")
        for kind in Category
        if kind.value in named
    ]
    return kinds


def alike(person, answers):
    """A key shared by people whose requests go to the same people.

    Someone who may have to answer is different from their colleagues,
    because nobody answers their own request.
    """
    if person.pk in answers:
        return person.pk
    return person.manager_id, person.department_id


def gaps(company_id, rules, two_people_above):
    """Who would be stuck under these rules, before they start.

    Nobody answers their own request. In a small company that can
    leave someone without anyone to ask, which is easy to miss.
    """
    directory = Directory(company_id)
    trial = RuleSet(
        rules=[rule.as_dict() for rule in rules],
        two_people_above=two_people_above,
    )
    limits = {0, two_people_above or 0}
    for rule in rules:
        limits |= {rule.above or 0, rule.up_to or 0}
    found = []
    kinds = kinds_of(rules)
    answers = {p.manager_id for p in directory.people.values()}
    answers |= {*directory.heads.values(), *directory.holders.values()}
    tried = {}  # Most people in a large company are alike.
    staff = [p for p in directory.people.values() if p.is_active]
    for person in sorted(staff, key=lambda p: p.name):
        plain = None
        key = alike(person, answers)
        if key not in tried:
            tried[key] = [
                first_gap(trial, person, directory, limits, *kind)
                for kind in kinds
            ]
        for (_, _, kind), gap in zip(kinds, tried[key], strict=True):
            gap = gap and replace(gap, person=person)
            # A special case adds nothing if the plain one is as bad.
            if gap and (plain is None or gap.above < plain.above):
                found.append(gap)
            if not kind:
                plain = gap
    return found


def first_gap(trial, person, directory, limits, category, new_supplier, kind):
    """The smallest amount at which a step has nobody to answer it."""
    for limit in sorted(limits):
        purchase = Purchase(
            limit + 1, category, person.department_id, new_supplier
        )
        for step in plan(trial, purchase, person, directory):
            if step.person is None:
                return Gap(person, limit, kind, step.role)
    return None


def nobody_can_ask(company_id, found):
    """True when not one person could send even a small request."""
    stuck = {gap.person.pk for gap in found if not gap.above and not gap.kind}
    staff = Person.objects.filter(company_id=company_id, is_active=True)
    return not staff.exclude(pk__in=stuck).exists()


@transaction.atomic
def start_rules(actor, rules, two_people_above, at=None):
    """Publish version 1. It happens once for each company.

    The company is locked first. Giving out roles takes the same lock,
    so an administrator cannot slip in a role for themselves after the
    rules have started.
    """
    now = at or timezone.now()
    admin = start_as_admin(actor)
    if not setting_up(admin.company_id):
        raise AlreadyStartedError("Your company already has rules.")
    company = Company.objects.get(pk=admin.company_id)
    problems = rule_problems(company, rules)
    if problems:
        raise RulesError(problems)
    if nobody_can_ask(
        admin.company_id, gaps(admin.company_id, rules, two_people_above)
    ):
        raise PeopleError(
            "With these people, nobody could ask for anything. Invite a"
            " colleague first."
        )
    rule_set = publish(company, admin, rules, NOTE, two_people_above, now)
    record_about_company(
        admin,
        "rules started",
        {"rules": rule_set.rules, "two_people_above": two_people_above},
        now,
    )
    return rule_set


@dataclass(frozen=True)
class Progress:
    """How far a new company has come."""

    colleagues: int
    empty: list  # Roles the first rules always need.
    director: Person | None
    without_budget: int


def progress(company_id):
    directory = Directory(company_id)
    departments = Department.objects.filter(company_id=company_id)
    empty = [
        role.label
        for role in COMPANY_ROLES
        if role != Role.IT_LEAD  # Needed only if software is checked.
        and not directory.active(directory.holders.get(role))
    ]
    empty += [
        f"Head of {department.name}"
        for department in departments.order_by("name")
        if not directory.active(department.head_id)
    ]
    quarter = Quarter.of(timezone.localdate())
    budgets = Budget.objects.filter(
        company_id=company_id, starts_on=quarter.starts_on
    )
    staff = [p for p in directory.people.values() if p.is_active]
    return Progress(
        colleagues=len(staff) - 1,
        empty=empty,
        director=directory.active(
            directory.holders.get(Role.FINANCE_DIRECTOR)
        ),
        without_budget=departments.count() - budgets.count(),
    )
