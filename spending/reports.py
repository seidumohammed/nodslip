"""Where the money went, worked out by the database.

A period is a quarter or a whole year. A request belongs to the
quarter in which it was needed, the same as in the budgets, so the
numbers here and there agree.
"""

import csv
import io
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta

from django.db import connection
from django.db.models import Count, Q
from django.utils import timezone
from django.utils.formats import date_format

from people.models import Department, Role

from .budgets import Quarter, held_since, sees_all_money
from .categories import Category
from .models import SpendRequest, Supplier
from .money import plain

MOST_SUPPLIERS = 10
# One reading of the requests gives every total. GROUPING says which
# of the lists a row belongs to.
TOTALS = """
SELECT
    GROUPING(department_id, category, supplier_id, quarter) AS list,
    department_id, category, supplier_id, quarter,
    COALESCE(SUM(spent_pesewas), 0) AS spent,
    COALESCE(SUM(amount_pesewas) FILTER (
        WHERE status = 'approved' AND approved_at > %(held_since)s
    ), 0) AS promised,
    COUNT(*) AS requests
FROM (
    SELECT *, date_trunc('quarter', needed_on)::date AS quarter
    FROM spending_spendrequest
    WHERE department_id = ANY(%(departments)s)
        AND status <> 'draft'
        AND needed_on >= %(first)s AND needed_on < %(after)s
) AS shown
GROUP BY GROUPING SETS (
    (department_id), (category), (supplier_id), (quarter), ()
)
"""
LISTS = {
    0b0111: "department",
    0b1011: "category",
    0b1101: "supplier",
    0b1110: "quarter",
    0b1111: "all",
}
# How long each kind of step took. A turn begins when the step was
# made or when the answer before it came, whichever is later.
WAITS = """
SELECT
    role,
    COUNT(*) AS answers,
    percentile_cont(0.5) WITHIN GROUP (
        ORDER BY EXTRACT(EPOCH FROM answered - began)
    ) AS middle
FROM (
    SELECT
        s.role,
        d.created_at AS answered,
        GREATEST(
            s.created_at,
            LAG(d.created_at) OVER (
                PARTITION BY s.request_id, s.revision ORDER BY s.position
            )
        ) AS began
    FROM spending_step s
    JOIN spending_decision d ON d.step_id = s.id
    JOIN spending_spendrequest r ON r.id = s.request_id
    WHERE r.department_id = ANY(%(departments)s)
        AND r.needed_on >= %(first)s AND r.needed_on < %(after)s
) AS turns
GROUP BY role
"""


@dataclass(frozen=True)
class Period:
    year: int
    number: int = 0  # A quarter, or 0 for the whole year.

    @classmethod
    def read(cls, text):
        """From an address: "2027" or "2027-1"."""
        if "-" in text:
            quarter = Quarter.read(text)
            return cls(quarter.year, quarter.number)
        Quarter.read(f"{text}-1")
        return cls(int(text))

    @property
    def quarters(self):
        numbers = [self.number] if self.number else [1, 2, 3, 4]
        return [Quarter(self.year, number) for number in numbers]

    @property
    def first(self):
        return self.quarters[0].starts_on

    @property
    def after(self):
        return self.quarters[-1].next.starts_on

    @property
    def key(self):
        return f"{self.year}-{self.number}" if self.number else f"{self.year}"

    @property
    def previous(self):
        if not self.number:
            return Period(self.year - 1)
        before = self.quarters[0].previous
        return Period(before.year, before.number)

    @property
    def next(self):
        if not self.number:
            return Period(self.year + 1)
        after = self.quarters[0].next
        return Period(after.year, after.number)

    def __str__(self):
        return str(self.quarters[0]) if self.number else str(self.year)


@dataclass
class Line:
    name: str
    budget: int = 0
    spent: int = 0
    promised: int = 0
    requests: int = 0
    share: int = 0  # Of the largest in the list, from 0 to 100.

    @property
    def left(self):
        return self.budget - self.spent - self.promised


@dataclass
class Report:
    total: Line
    departments: list = field(default_factory=list)
    quarters: list = field(default_factory=list)
    categories: list = field(default_factory=list)
    suppliers: list = field(default_factory=list)
    other_suppliers: int = 0
    waits: list = field(default_factory=list)


def rows_of(sql, departments, period, now=None):
    with connection.cursor() as cursor:
        cursor.execute(
            sql,
            {
                "departments": [d.pk for d in departments],
                "first": period.first,
                "after": period.after,
                "held_since": held_since(now),
            },
        )
        names = [column.name for column in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor]


def report(departments, period, now=None):
    departments = list(departments)
    found = defaultdict(dict)
    for row in rows_of(TOTALS, departments, period, now):
        kind = LISTS[row["list"]]
        found[kind][row.get(f"{kind}_id", row.get(kind))] = row
    budgets = defaultdict(int)
    for department, starts_on, amount in budget_rows(departments, period):
        budgets[department] += amount
        budgets[starts_on] += amount
    names = Supplier.objects.in_bulk(found["supplier"])

    def line(kind, key, name, budget=0):
        row = found[kind].get(key, {})
        return Line(
            name,
            budget,
            row.get("spent", 0),
            row.get("promised", 0),
            row.get("requests", 0),
        )

    suppliers = largest(
        line("supplier", key, names[key].name) for key in found["supplier"]
    )
    return Report(
        total=line(
            "all", None, "Together", sum(budgets[d.pk] for d in departments)
        ),
        departments=[
            line("department", d.pk, d.name, budgets[d.pk])
            for d in departments
        ],
        quarters=[
            line("quarter", q.starts_on, str(q), budgets[q.starts_on])
            for q in period.quarters
        ],
        categories=largest(
            line("category", key, Category(key).label)
            for key in found["category"]
        ),
        suppliers=suppliers[:MOST_SUPPLIERS],
        other_suppliers=sum(s.spent for s in suppliers[MOST_SUPPLIERS:]),
        waits=waits(departments, period),
    )


def budget_rows(departments, period):
    return Department.objects.filter(
        pk__in=[d.pk for d in departments],
        budget__starts_on__gte=period.first,
        budget__starts_on__lt=period.after,
    ).values_list("pk", "budget__starts_on", "budget__amount_pesewas")


def largest(lines):
    """Only what was spent, the most first."""
    found = sorted(
        (line for line in lines if line.spent),
        key=lambda line: (-line.spent, line.name),
    )
    for line in found:
        line.share = line.spent * 100 // found[0].spent
    return found


def waits(departments, period):
    rows = {row["role"]: row for row in rows_of(WAITS, departments, period)}
    return [
        (role.label, rows[role]["answers"], in_words(rows[role]["middle"]))
        for role in Role
        if role in rows
    ]


def in_words(seconds):
    hours = round(timedelta(seconds=float(seconds)) / timedelta(hours=1))
    if hours < 1:
        return "less than an hour"
    if hours < 48:
        return f"{hours} hour{'' if hours == 1 else 's'}"
    return f"{round(hours / 24)} days"


# The file


HEADINGS = [
    "Number",
    "Title",
    "Asked by",
    "Department",
    "Supplier",
    "Type",
    "Needed by",
    "Sent",
    "Status",
    "Approved",
    "Amount asked (GHS)",
    "Amount spent (GHS)",
    "Bought",
    "Receipts",
    "Finance check",
]


def departments_in_file(person):
    """A file shows titles and names, so it is for fewer people."""
    everything = Department.objects.filter(company_id=person.company_id)
    if not sees_all_money(person):
        everything = everything.filter(head=person)
    return everything.order_by("name")


def safe(text):
    """Stops a spreadsheet from running typed text as a formula."""
    return f"'{text}" if text.lstrip()[:1] in tuple("=+-@") else text


def as_csv(departments, period=None):
    """Every request that was sent, one in each row."""
    requests = SpendRequest.objects.filter(department__in=departments).exclude(
        status=SpendRequest.Status.DRAFT
    )
    if period:
        requests = requests.filter(
            needed_on__gte=period.first, needed_on__lt=period.after
        )
    requests = (
        requests.select_related("requester", "department", "supplier")
        .annotate(
            files=Count("receipts", filter=Q(receipts__file__isnull=False))
        )
        .order_by("number")
    )
    out = io.StringIO()
    out.write("\ufeff")  # Excel needs this to read names correctly.
    writer = csv.writer(out)
    writer.writerow(HEADINGS)
    for item in requests:
        writer.writerow(
            [
                item.reference,
                safe(item.title),
                safe(item.requester.name),
                safe(item.department.name),
                safe(item.supplier.name),
                item.get_category_display(),
                item.needed_on.isoformat(),
                day(item.sent_at),
                item.shown_label,
                day(item.approved_at),
                plain(item.amount_pesewas),
                plain(item.spent_pesewas) if item.spent_pesewas else "",
                item.bought_on.isoformat() if item.bought_on else "",
                item.files,
                item.get_review_display(),
            ]
        )
    return out.getvalue()


def day(moment):
    return date_format(timezone.localtime(moment), "Y-m-d") if moment else ""
