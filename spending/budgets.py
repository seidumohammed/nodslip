"""Quarterly budgets: what is spent, promised and left.

Nothing here keeps a running balance. What is left is worked out from
the approved requests each time, so there is no second number that
could disagree with them, and an approval that has run out stops
counting by itself.
"""

from dataclasses import dataclass
from datetime import date

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from history.services import record_about_company
from people.models import Department, Role, RoleHolder
from people.services import lock_company

from .models import Budget, SpendRequest
from .money import LARGEST, short

MONTHS = [
    "January to March",
    "April to June",
    "July to September",
    "October to December",
]
Status = SpendRequest.Status


class BudgetError(Exception):
    """A change that is not allowed. The message is shown to people."""


@dataclass(frozen=True, order=True)
class Quarter:
    year: int
    number: int

    @classmethod
    def of(cls, day):
        return cls(day.year, (day.month + 2) // 3)

    @classmethod
    def read(cls, text):
        """From an address, such as "2027-1"."""
        year, _, number = text.partition("-")
        found = cls(int(year), int(number))
        if not (2000 <= found.year <= 2100 and 1 <= found.number <= 4):
            raise ValueError("There is no such quarter.")
        return found

    @property
    def key(self):
        return f"{self.year}-{self.number}"

    @property
    def starts_on(self):
        return date(self.year, self.number * 3 - 2, 1)

    @property
    def next(self):
        if self.number == 4:
            return Quarter(self.year + 1, 1)
        return Quarter(self.year, self.number + 1)

    @property
    def previous(self):
        if self.number == 1:
            return Quarter(self.year - 1, 4)
        return Quarter(self.year, self.number - 1)

    def __str__(self):
        return f"{MONTHS[self.number - 1]} {self.year}"


@dataclass
class Room:
    """One department's money in one quarter. Amounts in pesewas."""

    department: Department
    quarter: Quarter
    budget: Budget | None = None
    spent: int = 0
    promised: int = 0
    waiting: int = 0

    @property
    def amount(self):
        return self.budget.amount_pesewas if self.budget else 0

    @property
    def used(self):
        return self.spent + self.promised

    @property
    def left(self):
        """Below zero when something was approved over budget."""
        return self.amount - self.used

    @property
    def over(self):
        return max(0, -self.left)

    @property
    def share(self):
        """How much is used, from 0 to 100, for a bar."""
        if not self.amount:
            return 100 if self.used else 0
        return min(100, self.used * 100 // self.amount)

    @property
    def spent_share(self):
        return self.spent * self.share // self.used if self.used else 0

    def over_by(self, pesewas):
        """How far over the budget this amount would go."""
        return max(0, pesewas - self.left)

    @property
    def why(self):
        """The reason shown beside an over-budget step."""
        if self.budget is None:
            return f"no budget is set for {self.quarter}"
        left = short(max(0, self.left))
        return f"more than the {left} left for {self.quarter}"


def holding(now=None):
    """Approved requests that still hold their money."""
    return Q(status=Status.APPROVED, approved_at__gt=held_since(now))


def held_since(now=None):
    return (now or timezone.now()) - SpendRequest.APPROVAL_LASTS


def rooms(departments, quarter, now=None):
    """The money of several departments, in two queries."""
    found = {
        department.pk: Room(department, quarter) for department in departments
    }
    for budget in Budget.objects.filter(
        department__in=found, starts_on=quarter.starts_on
    ):
        found[budget.department_id].budget = budget
    totals = (
        SpendRequest.objects.filter(
            department__in=found,
            needed_on__gte=quarter.starts_on,
            needed_on__lt=quarter.next.starts_on,
        )
        .values("department")
        .order_by("department")
        .annotate(
            spent=Sum("spent_pesewas"),
            promised=Sum("amount_pesewas", filter=holding(now)),
            waiting=Sum("amount_pesewas", filter=Q(status=Status.WAITING)),
        )
    )
    for total in totals:
        room = found[total["department"]]
        room.spent = total["spent"] or 0
        room.promised = total["promised"] or 0
        room.waiting = total["waiting"] or 0
    return list(found.values())


def room_for(department, day, now=None):
    """The money a purchase needed on this day would come from."""
    return rooms([department], Quarter.of(day), now)[0]


def lock_room(department, day, now=None):
    """The same, but nobody else can use this budget until we finish.

    The lock must come before the adding up. Someone who waited here
    then counts what the one before them has just taken.
    """
    quarter = Quarter.of(day)
    list(
        Budget.objects.select_for_update(no_key=True).filter(
            department=department, starts_on=quarter.starts_on
        )
    )
    return rooms([department], quarter, now)[0]


def sets_budgets(person):
    """Only the finance director.

    Anyone else who could raise a budget would have a way round the
    finance director's answer to an over-budget request.
    """
    return RoleHolder.objects.filter(
        company_id=person.company_id,
        role=Role.FINANCE_DIRECTOR,
        person_id=person.pk,
        person__is_active=True,
    ).exists()


def has_finance_director(company_id):
    return RoleHolder.objects.filter(
        company_id=company_id,
        role=Role.FINANCE_DIRECTOR,
        person__is_active=True,
    ).exists()


def sees_all_money(person):
    """Finance and the chief executive."""
    return RoleHolder.objects.filter(
        company_id=person.company_id,
        person_id=person.pk,
        person__is_active=True,
        role__in=[
            Role.FINANCE_DIRECTOR,
            Role.FINANCE_LEAD,
            Role.CHIEF_EXECUTIVE,
        ],
    ).exists()


def departments_shown_to(person):
    """Finance and the chief executive see all, others their own."""
    everything = Department.objects.filter(company_id=person.company_id)
    if not sees_all_money(person):
        everything = everything.filter(
            Q(pk=person.department_id) | Q(head_id=person.pk)
        )
    return everything.order_by("name")


@transaction.atomic
def set_budget(actor, department, quarter, pesewas, reason="", at=None):
    """Set or change one budget.

    Locks the company, then the budget. Approvals hold the company
    still while they work, so none can slip in between.
    """
    now = at or timezone.now()
    reason = reason.strip()
    lock_company(actor.company_id)
    if not sets_budgets(actor):
        raise BudgetError("Only the finance director can set budgets.")
    if department.company_id != actor.company_id:
        raise BudgetError("There is no such department.")
    if quarter < Quarter.of(timezone.localdate(now)):
        raise BudgetError("This quarter is over.")
    if not 0 < pesewas <= LARGEST:
        raise BudgetError("Enter an amount above zero.")
    room = lock_room(department, quarter.starts_on, now)
    budget = room.budget
    if budget and budget.amount_pesewas == pesewas:
        return budget  # The button was pressed twice.
    if budget and not reason:
        raise BudgetError("Give a reason for changing the budget.")
    if budget and pesewas < min(room.used, budget.amount_pesewas):
        raise BudgetError(
            f"{short(room.used)} is already spent or promised, so the"
            " budget cannot be lower than that."
        )
    if budget:
        budget.amount_pesewas = pesewas
        budget.save()
    else:
        budget = Budget.objects.create(
            company_id=actor.company_id,
            department=department,
            starts_on=quarter.starts_on,
            amount_pesewas=pesewas,
        )
    record_about_company(
        actor, "budget set", budget_facts(budget) | {"reason": reason}, now
    )
    return budget


@transaction.atomic
def set_budgets(actor, quarter, amounts, at=None):
    """Set the budgets of several departments, or none of them."""
    for department, pesewas in amounts.items():
        try:
            set_budget(actor, department, quarter, pesewas, at=at)
        except BudgetError as error:
            raise BudgetError(f"{department}: {error}") from error


def budget_facts(budget):
    return {
        "budget": budget.pk,
        "department": budget.department_id,
        "starts_on": budget.starts_on.isoformat(),
        "amount_pesewas": budget.amount_pesewas,
    }
