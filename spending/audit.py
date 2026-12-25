"""Rebuild every request from its history and compare the two."""

from collections import defaultdict
from dataclasses import dataclass, field

from history.access import unprotected_tables
from history.models import Entry
from history.services import chain_problems
from people.models import Deputy, Person
from people.services import deputy_facts
from rules.models import RuleSet

from .budgets import budget_facts
from .models import Budget, Decision, SpendRequest
from .purchases import file_facts
from .services import facts

# Requests sent before rules existed had one step, for the manager.
FIRST_ROUTE = [["manager", ["every request"]]]


PURCHASES = ["bought", "purchase corrected"]
NO_PURCHASE = {
    "spent_pesewas": None,
    "bought_on": None,
    "recorded_by": None,
    "review": "",
    "checked_by": None,
}


@dataclass
class Rebuilt:
    """What a request should look like, from its history alone."""

    state: dict = field(default_factory=dict)
    route: list = field(default_factory=list)
    decisions: list = field(default_factory=list)
    questions: dict = field(default_factory=dict)
    receipts: dict = field(default_factory=dict)


def rebuild(entries):
    found = Rebuilt()
    for entry in entries:
        details = dict(entry.details)
        if entry.action in ("sent", "changed", "moved"):
            details.pop("asked")
            details.pop("why", None)
            route = details.pop("route", FIRST_ROUTE)
            details.setdefault("rules", 1)
            details.setdefault("counted_pesewas", details["amount_pesewas"])
            found.state = (
                details
                | {"status": "waiting", "approved_at": None}
                | NO_PURCHASE
            )
            found.route += [[details["revision"], *step] for step in route]
        elif entry.action in Decision.Outcome.values:
            if details.get("final", True):
                found.state["status"] = entry.action
                if entry.action == Decision.Outcome.APPROVED:
                    found.state["approved_at"] = entry.created_at
            if details.get("added"):
                found.route.append([details["revision"], *details["added"]])
            found.decisions += [
                (
                    details["revision"],
                    position,
                    entry.actor_id,
                    details.get("for"),
                    details.get("as", "holder"),
                    entry.action,
                    details["reason"],
                )
                for position in details.get("steps", [1])
            ]
        elif entry.action == "asked":
            found.questions[details["question"]] = [
                details["revision"],
                entry.actor_id,
                details["text"],
                None,
            ]
        elif entry.action == "replied":
            found.questions[details["question"]][3] = details["text"]
        elif entry.action in PURCHASES:
            found.state |= {
                "status": "bought",
                "spent_pesewas": details["spent_pesewas"],
                "bought_on": details["bought_on"],
                "recorded_by": entry.actor_id,
                "review": "to_check",
                "checked_by": None,
            }
        elif entry.action == "receipt added":
            found.receipts[details.pop("receipt")] = details
            found.state |= {"review": "to_check", "checked_by": None}
        elif entry.action == "receipt removed":
            del found.receipts[details["receipt"]]
            found.state |= {"review": "to_check", "checked_by": None}
        elif entry.action == "purchase checked":
            found.state |= {"review": "checked", "checked_by": entry.actor_id}
        elif entry.action == "purchase sent back":
            found.state |= {"review": "sent_back", "checked_by": None}
        else:
            found.state["status"] = entry.action
            found.state["approved_at"] = None
    found.decisions.sort(key=lambda decision: decision[:2])
    return found


def as_saved(request):
    """The same shape as `rebuild`, read from the tables."""
    return Rebuilt(
        state=facts(request)
        | {
            "status": request.status,
            "approved_at": request.approved_at,
            "spent_pesewas": request.spent_pesewas,
            "bought_on": request.bought_on and request.bought_on.isoformat(),
            "recorded_by": request.recorded_by_id,
            "review": request.review,
            "checked_by": request.checked_by_id,
        },
        route=[[s.revision, s.role, s.reasons] for s in request.steps.all()],
        decisions=sorted(
            (
                (
                    d.revision,
                    d.step.position,
                    d.decided_by_id,
                    d.on_behalf_of_id,
                    d.capacity,
                    d.outcome,
                    d.reason,
                )
                for d in request.decisions.all()
            ),
            key=lambda decision: decision[:2],
        ),
        questions={
            q.pk: [
                q.revision,
                q.asked_by_id,
                q.text,
                q.answer.text if hasattr(q, "answer") else None,
            ]
            for q in request.questions.all()
        },
        receipts={
            receipt.pk: file_facts(receipt.name, bytes(receipt.file.contents))
            for receipt in request.receipts.all()
            if hasattr(receipt, "file")
        },
    )


def request_problems(company):
    entries = defaultdict(list)
    for entry in Entry.objects.filter(company=company, request__isnull=False):
        entries[entry.request_id].append(entry)
    problems = []
    requests = SpendRequest.objects.filter(company=company).exclude(
        status=SpendRequest.Status.DRAFT
    )
    for request in requests.select_related("rule_set").prefetch_related(
        "steps", "decisions__step", "questions__answer", "receipts__file"
    ):
        expected = rebuild(entries.pop(request.pk, []))
        saved = as_saved(request)
        # Entries from before stage 7 do not mention the supplier.
        if "new_supplier" not in expected.state:
            del saved.state["new_supplier"]
        different = sorted(
            name
            for name in saved.state.keys() | expected.state.keys()
            if saved.state.get(name) != expected.state.get(name)
        )
        if different:
            problems.append(
                f"{request.reference} does not match its history:"
                f" {', '.join(different)}."
            )
        problems += [
            f"{request.reference} has {name} that do not match its history."
            for name, one, other in [
                ("steps", saved.route, expected.route),
                ("decisions", saved.decisions, expected.decisions),
                ("questions", saved.questions, expected.questions),
                ("receipts", saved.receipts, expected.receipts),
            ]
            if one != other
        ]
    problems += [
        f"History exists for {key}, which is not a sent request."
        for key in entries
    ]
    return problems


def people_problems(company):
    """Compare deputies and leavers with the history."""
    expected = {}
    left = set()
    for entry in Entry.objects.filter(company=company, request=None):
        details = dict(entry.details)
        if entry.action == "deputy named":
            expected[details["period"]] = details | {"cancelled": False}
        elif entry.action == "deputy cancelled":
            expected[details["period"]]["cancelled"] = True
        elif entry.action == "left":
            left.add(details["person"])
    saved = {
        period.pk: deputy_facts(period)
        | {"cancelled": period.cancelled_at is not None}
        for period in Deputy.objects.filter(company=company)
    }
    problems = [
        f"Deputy period {key} does not match the history."
        for key in sorted(saved.keys() | expected.keys())
        if saved.get(key) != expected.get(key)
    ]
    gone = set(
        Person.objects.filter(company=company, is_active=False).values_list(
            "pk", flat=True
        )
    )
    return problems + [
        f"Person {key} was switched on or off without a history entry."
        for key in sorted(gone ^ left)
    ]


def budget_problems(company):
    """Each budget should be what the history last set it to."""
    expected = {}
    for entry in Entry.objects.filter(company=company, action="budget set"):
        details = dict(entry.details)
        details.pop("reason")
        expected[details["budget"]] = details
    saved = {
        budget.pk: budget_facts(budget)
        for budget in Budget.objects.filter(company=company)
    }
    return [
        f"Budget {key} does not match the history."
        for key in sorted(saved.keys() | expected.keys())
        if saved.get(key) != expected.get(key)
    ]


def rules_problems(company):
    """Each version should be what the history says was published.

    Versions from before the history mentioned rules are left out.
    """
    expected = {
        entry.details.get("version", 1): [
            entry.details["rules"],
            entry.details["two_people_above"],
        ]
        for entry in Entry.objects.filter(
            company=company, action__in=["rules started", "rules published"]
        )
    }
    if not expected:
        return []
    saved = {
        rule_set.version: [rule_set.rules, rule_set.two_people_above]
        for rule_set in RuleSet.objects.filter(
            company=company, version__gte=min(expected)
        )
    }
    return [
        f"Version {key} of the rules does not match the history."
        for key in sorted(saved.keys() | expected.keys())
        if saved.get(key) != expected.get(key)
    ]


def problems(company):
    return (
        chain_problems(company)
        + request_problems(company)
        + people_problems(company)
        + budget_problems(company)
        + rules_problems(company)
    )


def protection_problems():
    """Rights the website should not have. Checked before going live."""
    return [
        f"The website's database user can change {table}."
        for table in unprotected_tables()
    ]
