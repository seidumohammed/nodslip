"""New versions of the rules: compare, try, publish."""

from dataclasses import dataclass, field
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from history.services import record_about_company
from people.directory import Directory
from people.models import Company, Department, Role
from people.services import PeopleError, setting_up, start_as_admin
from spending.models import SpendRequest
from spending.money import short
from spending.routes import plan, purchase_of

from .models import RuleSet
from .services import current_rules, publish
from .setup import gaps, nobody_can_ask

TRY_DAYS = 365
TRY_MOST = 500


def department_names(company_id):
    return dict(
        Department.objects.filter(company_id=company_id).values_list(
            "pk", "name"
        )
    )


@dataclass(frozen=True)
class Difference:
    """One rule that is new, gone or changed, in words."""

    kind: str  # "added", "removed" or "changed"
    role: str
    before: str = ""
    after: str = ""


def differences(old, new, names):
    """What changed between two versions, in the order of the new one.

    A rule that asks the same role about the same kind of purchase, but
    with other limits, is shown as one change and not as two.
    """
    before, after = old.parsed(), new.parsed()
    gone = [rule for rule in before if rule not in after]
    found = []
    for rule in after:
        if rule in before:
            continue
        same_kind = [r for r in gone if _kind(r) == _kind(rule)]
        label, words = Role(rule.role).label, rule.condition(names)
        if same_kind:
            gone.remove(same_kind[0])
            was = same_kind[0].condition(names)
            found.append(Difference("changed", label, was, words))
        else:
            found.append(Difference("added", label, after=words))
    found += [
        Difference("removed", Role(r.role).label, r.condition(names))
        for r in gone
    ]
    limits = [old.two_people_above, new.two_people_above]
    if limits[0] != limits[1]:
        kind = "changed" if all(limits) else "added"
        if limits[1] is None:
            kind = "removed"
        words = [f"above {short(limit)}" if limit else "" for limit in limits]
        found.append(Difference(kind, "Two different people", *words))
    return found


def _kind(rule):
    return rule.role, rule.category, rule.department, rule.new_supplier


@dataclass
class Compared:
    """One request, and who each version of the rules would ask."""

    request: SpendRequest
    before: list
    after: list

    @property
    def effect(self):
        if len(self.after) == len(self.before):
            return "Other people"
        return (
            "More people"
            if len(self.after) > len(self.before)
            else "Fewer people"
        )


@dataclass
class Trial:
    """What new rules would have done with earlier requests."""

    tried: int = 0
    different: list = field(default_factory=list)
    answers_before: int = 0
    answers_after: int = 0


def who_is_asked(rule_set, request, directory):
    """The roles asked about a request, by the facts saved with it.

    Uses the people of today, so only the rules make a difference. The
    budget is left out, because the money left was another amount.
    """
    requester = directory.people[request.requester_id]
    steps = plan(rule_set, purchase_of(request), requester, directory)
    return [step.label for step in steps]


def try_out(company_id, old, new, now=None):
    """Compare two versions on the requests of the last year."""
    now = now or timezone.now()
    directory = Directory(company_id, now)
    trial = Trial()
    requests = (
        SpendRequest.objects.filter(
            company_id=company_id, sent_at__gt=now - timedelta(days=TRY_DAYS)
        )
        .select_related("department")
        .order_by("-sent_at")[:TRY_MOST]
    )
    for request in requests:
        before = who_is_asked(old, request, directory)
        after = who_is_asked(new, request, directory)
        trial.tried += 1
        trial.answers_before += len(before)
        trial.answers_after += len(after)
        if before != after:
            trial.different.append(Compared(request, before, after))
    return trial


def waiting_now(company_id):
    return SpendRequest.objects.filter(
        company_id=company_id, status=SpendRequest.Status.WAITING
    )


def waiting_on_older(company_id):
    """Waiting requests that follow an earlier version of the rules."""
    return waiting_now(company_id).exclude(rule_set=current_rules(company_id))


def same_rules(rule_set, rules, two_people_above):
    """The order of the rules makes no difference."""
    return (
        set(rule_set.parsed()) == set(rules)
        and rule_set.two_people_above == two_people_above
    )


@transaction.atomic
def change_rules(actor, based_on, rules, two_people_above, note, at=None):
    """Publish the next version, if nobody else did in the meantime.

    `based_on` is the version the person started from. Without it, two
    administrators could undo each other's work without noticing.
    """
    now = at or timezone.now()
    admin = start_as_admin(actor)
    if setting_up(admin.company_id):
        raise PeopleError("Start your first rules before changing them.")
    note = note.strip()
    if not note:
        raise PeopleError("Say what changes and why.")
    latest = current_rules(admin.company_id)
    same = same_rules(latest, rules, two_people_above)
    if latest.version != based_on:
        if (
            same
            and latest.version == based_on + 1
            and latest.published_by_id == admin.pk
        ):
            return latest  # The button was pressed twice.
        raise PeopleError(
            f"Version {latest.version} was published while you were working."
            " Start again from there."
        )
    if same:
        raise PeopleError("Nothing is different yet.")
    company = Company.objects.get(pk=admin.company_id)
    rule_set = publish(company, admin, rules, note, two_people_above, now)
    if nobody_can_ask(
        admin.company_id, gaps(admin.company_id, rules, two_people_above)
    ):
        raise PeopleError("With these rules, nobody could ask for anything.")
    record_about_company(
        admin,
        "rules published",
        {
            "version": rule_set.version,
            "rules": rule_set.rules,
            "two_people_above": two_people_above,
            "note": note,
        },
        now,
    )
    return rule_set


def own_roles(person, directory):
    """The roles this person answers for, as the rules name them."""
    held = {
        Role(role).label
        for role, holder in directory.holders.items()
        if holder == person.pk
    }
    if person.pk in directory.heads.values():
        held.add(Role.DEPARTMENT_HEAD.label)
    if any(p.manager_id == person.pk for p in directory.people.values()):
        held.add(Role.MANAGER.label)
    return held


def trial_of(rules, two_people_above):
    """Rules that are not saved, to look at and to try."""
    return RuleSet(
        rules=[rule.as_dict() for rule in rules],
        two_people_above=two_people_above,
    )
