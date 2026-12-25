"""The rules a new company begins with. Amounts are in pesewas."""

from people.models import Role

from .matching import Rule

STARTING_RULES = [
    Rule(Role.MANAGER),
    Rule(Role.DEPARTMENT_HEAD, above=500_00),
    Rule(Role.FINANCE_LEAD, above=5_000_00, up_to=25_000_00),
    Rule(Role.FINANCE_DIRECTOR, above=25_000_00),
    Rule(Role.CHIEF_EXECUTIVE, above=25_000_00),
    Rule(Role.IT_LEAD, category="software"),
    Rule(Role.FINANCE_LEAD, above=500_00, new_supplier=True),
]
TWO_PEOPLE_ABOVE = 5_000_00
