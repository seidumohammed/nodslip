"""Rules are plain facts. This file decides which ones match.

Nothing here reads the database, so every limit is easy to test.
"""

from dataclasses import asdict, dataclass

from people.models import Role
from spending.categories import Category
from spending.money import short

ORDER = {role: place for place, role in enumerate(Role.values)}


@dataclass(frozen=True)
class Purchase:
    """The facts that rules may look at.

    `counted` is the amount the limits are compared with. It includes
    recent requests to the same supplier, so one large purchase cannot
    be split into small ones.
    """

    counted: int
    category: str
    department: int
    new_supplier: bool = False


@dataclass(frozen=True)
class Rule:
    """Ask `role` when every condition that is set is true."""

    role: str
    above: int | None = None
    up_to: int | None = None
    category: str = ""
    department: int | None = None
    new_supplier: bool = False

    def matches(self, purchase):
        return (
            (self.above is None or purchase.counted > self.above)
            and (self.up_to is None or purchase.counted <= self.up_to)
            and (not self.category or purchase.category == self.category)
            and (
                self.department is None
                or purchase.department == self.department
            )
            and (not self.new_supplier or purchase.new_supplier)
        )

    def reason(self, departments=None):
        """In words. `departments` gives names, to list all rules."""
        parts = []
        if self.category:
            parts.append(Category(self.category).label.lower())
        if self.department is not None:
            name = (departments or {}).get(self.department)
            parts.append(f"in {name}" if name else "this department")
        if self.new_supplier:
            parts.append("a supplier not used before")
        if self.above is not None:
            parts.append(f"above {short(self.above)}")
        elif self.up_to is not None:
            parts.append(f"up to {short(self.up_to)}")
        return ", ".join(parts) or "every request"

    def condition(self, departments=None):
        """The whole rule. A reason leaves out a limit not reached."""
        reason = self.reason(departments)
        if None in (self.above, self.up_to):
            return reason
        return f"{reason}, up to {short(self.up_to)}"

    def as_dict(self):
        """Only the conditions that are set, to be saved as JSON."""
        return {
            name: value
            for name, value in asdict(self).items()
            if value not in (None, "", False)
        }


def matching_roles(rules, purchase):
    """Each role to ask, in order, with every reason for asking it."""
    reasons = {}
    for rule in rules:
        if rule.matches(purchase):
            why = reasons.setdefault(rule.role, [])
            if rule.reason() not in why:
                why.append(rule.reason())
    return sorted(reasons.items(), key=lambda item: ORDER[item[0]])
