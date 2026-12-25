from itertools import product

from django.db import transaction
from django.utils import timezone

from people.directory import Directory
from people.models import ADDED_ROLES, COMPANY_ROLES, Company, Role
from spending.categories import Category
from spending.money import short

from .matching import Purchase, matching_roles
from .models import RuleSet


class RulesError(Exception):
    """Rules that cannot be published. Holds every problem found."""

    def __init__(self, problems):
        super().__init__("\n".join(problems))
        self.problems = problems


def current_rules(company_id):
    return (
        RuleSet.objects.filter(company_id=company_id)
        .order_by("-version")
        .first()
    )


def rule_problems(company, rules):
    """Reasons why these rules would leave a request without an answer.

    A rule can only change its mind at a limit. Trying one amount on
    each side of every limit therefore covers every possible amount.
    In the same way, types and departments that no rule names are all
    alike, so one of each is enough.
    """
    directory = Directory(company.pk)
    problems = []
    for rule in rules:
        if rule.role not in Role.values or rule.role in ADDED_ROLES:
            problems.append(f'"{rule.role}" is not a role.')
        elif rule.category and rule.category not in Category.values:
            problems.append(f'"{rule.category}" is not a type of purchase.')
        elif (
            rule.department is not None
            and rule.department not in directory.heads
        ):
            problems.append("A rule names an unknown department.")
        elif None not in (rule.above, rule.up_to) and (
            rule.above >= rule.up_to
        ):
            problems.append(
                f"A rule between {short(rule.above)} and"
                f" {short(rule.up_to)} can never match."
            )
    if problems:
        return problems
    roles = {rule.role for rule in rules}
    for role in COMPANY_ROLES:
        if role in roles and not directory.active(directory.holders.get(role)):
            problems.append(f"Nobody is the {role.in_words}.")
    if Role.DEPARTMENT_HEAD in roles and not all(
        directory.active(head) for head in directory.heads.values()
    ):
        problems.append("A department has no head.")
    categories = one_of_each(Category.values, {r.category for r in rules})
    departments = one_of_each(directory.heads, {r.department for r in rules})
    limits = {0}
    for rule in rules:
        limits |= {rule.above, rule.up_to} - {None}
    amounts = sorted({limit + 1 for limit in limits} | (limits - {0}))
    for amount in amounts:
        if any(
            not matching_roles(
                rules, Purchase(amount, category, department, new)
            )
            for category, department, new in product(
                categories, departments or [0], [False, True]
            )
        ):
            problems.append(
                f"Some requests for {short(amount)} would need nobody."
            )
            break
    return problems


def one_of_each(values, named):
    """Every value that a rule names, and one that none does."""
    others = [value for value in values if value not in named]
    return [value for value in values if value in named] + others[:1]


@transaction.atomic
def publish(company, person, rules, note, two_people_above=None, at=None):
    """Save the next version. Requests already sent keep their own."""
    Company.objects.select_for_update(no_key=True).get(pk=company.pk)
    problems = rule_problems(company, rules)
    if problems:
        raise RulesError(problems)
    latest = current_rules(company.pk)
    return RuleSet.objects.create(
        company=company,
        version=latest.version + 1 if latest else 1,
        rules=[rule.as_dict() for rule in rules],
        two_people_above=two_people_above,
        note=note,
        published_by=person,
        published_at=at or timezone.now(),
    )
