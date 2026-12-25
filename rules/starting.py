"""The rules a new company begins with. Amounts are in pesewas."""

from people.models import Role

from .matching import Rule

# The limits suggested to a new company, from small to large.
SMALL, MIDDLE, LARGE = 500_00, 5_000_00, 25_000_00


def starting_rules(
    small=SMALL, middle=MIDDLE, large=LARGE, software=True, new_supplier=True
):
    """A company chooses the limits, and the shape stays the same.

    Every set made here covers every amount, because the manager is
    always asked.
    """
    rules = [
        Rule(Role.MANAGER),
        Rule(Role.DEPARTMENT_HEAD, above=small),
        Rule(Role.FINANCE_LEAD, above=middle, up_to=large),
        Rule(Role.FINANCE_DIRECTOR, above=large),
        Rule(Role.CHIEF_EXECUTIVE, above=large),
    ]
    if software:
        rules.append(Rule(Role.IT_LEAD, category="software"))
    if new_supplier:
        rules.append(Rule(Role.FINANCE_LEAD, above=small, new_supplier=True))
    return rules


STARTING_RULES = starting_rules()
TWO_PEOPLE_ABOVE = MIDDLE
