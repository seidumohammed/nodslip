import uuid
from dataclasses import replace
from datetime import date

from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.formats import date_format
from django.views.decorators.http import require_GET, require_POST

from history.models import Entry
from people.directory import Directory
from people.models import COMPANY_ROLES, Department, Person, Role
from rules.changing import waiting_on_older
from rules.services import current_rules
from rules.setup import progress

from . import services
from .budgets import holding, room_for
from .categories import Category
from .context import my_board, my_questions, my_sent_back
from .forms import (
    DecisionForm,
    PurchaseForm,
    QuestionForm,
    ReceiptForm,
    ReplyForm,
    RequestForm,
)
from .models import Receipt, SpendRequest, Supplier
from .money import cedis, plain, to_pesewas
from .purchases import (
    MOST_FILES,
    checks_purchases,
    last_note,
    may_check,
    may_record,
    version_of,
)
from .routes import (
    LATE_DAYS,
    SPLIT_DAYS,
    actor_for,
    can_see,
    next_step,
    open_question,
    plan,
    purchase_facts,
    route_of,
)
from .services import RequestError

Status = SpendRequest.Status
PER_PAGE = 100


def find(person, key):
    """One request, or "not found" if this person may not see it.

    The route is worked out on the way and kept as `found.route`.
    """
    found = get_object_or_404(
        SpendRequest.objects.select_related(
            "requester", "department", "supplier", "rule_set"
        ).prefetch_related(
            "steps",
            "decisions__decided_by",
            "decisions__on_behalf_of",
            "questions__answer",
            "questions__asked_by",
            Prefetch(
                "receipts",
                Receipt.objects.filter(file__isnull=False),
            ),
        ),
        pk=key,
        company_id=person.company_id,
    )
    found.route = route_of(found, Directory(person.company_id))
    if not can_see(person, found, found.route) and not (
        found.status == Status.BOUGHT and checks_purchases(person)
    ):
        raise Http404
    return found


def my_requests(request):
    mine = SpendRequest.objects.filter(requester=request.user)
    wanted = request.GET.get("show", "")
    kinds = {
        value: (label, Q(status=value)) for value, label in Status.choices
    }
    kinds["approved"] = ("Approved", holding())
    kinds["expired"] = ("Expired", Q(status=Status.APPROVED) & ~holding())
    shown = mine.filter(kinds[wanted][1]) if wanted in kinds else mine
    counts = mine.aggregate(
        all=Count("pk"),
        **{
            value: Count("pk", filter=condition)
            for value, (_, condition) in kinds.items()
        },
    )
    tabs = [("", "All", counts["all"])] + [
        (value, label, counts[value]) for value, (label, _) in kinds.items()
    ]
    # Without rules nothing can be sent, so only drafts leave a doubt.
    setting_up = (
        counts["all"] == counts[Status.DRAFT]
        and current_rules(request.user.company_id) is None
    )
    return render(
        request,
        "spending/list.html",
        {
            "setup": progress(request.user.company_id)
            if setting_up and request.user.is_admin
            else None,
            "requests": shown.select_related("supplier")[:PER_PAGE],
            "tabs": tabs,
            "to_answer": my_questions(request),
            "sent_back": my_sent_back(request),
            "moved": [
                entry
                for entry in moved(request.user.company_id)
                if entry.request.requester_id == request.user.pk
            ],
            "wanted": wanted if wanted in kinds else "",
            "setting_up": setting_up,
        },
    )


@require_GET
def to_decide(request):
    board = my_board(request)
    return render(
        request,
        "spending/to_decide.html",
        {
            "requests": board.mine,
            "asked": board.asked,
            "moved": [
                entry
                for entry in moved(request.user.company_id)
                if any(
                    decision.decided_by_id == request.user.pk
                    for decision in entry.request.decisions.all()
                )
            ],
        },
    )


def moved(company_id):
    """Moves to newer rules that people should still hear about.

    Shown while the request waits and nothing changed after the move.
    """
    entries = (
        Entry.objects.filter(
            company_id=company_id,
            action="moved",
            request__status=Status.WAITING,
        )
        .select_related("actor", "request")
        .prefetch_related("request__decisions")
    )
    return [
        entry
        for entry in entries
        if entry.details["revision"] == entry.request.revision
    ]


@require_GET
def rules(request):
    """The rules in force, in words, with who holds each role."""
    rule_set = current_rules(request.user.company_id)
    directory = Directory(request.user.company_id)
    departments = Department.objects.filter(
        company_id=request.user.company_id
    ).select_related("head")
    names = {department.pk: department.name for department in departments}
    holders = [
        (role.label, directory.active(directory.holders.get(role)))
        for role in COMPANY_ROLES
    ]
    return render(
        request,
        "rules.html",
        {
            "rule_set": rule_set,
            "rules": [
                (Role(rule.role).label, rule.condition(names))
                for rule in (rule_set.parsed() if rule_set else [])
            ],
            "holders": holders,
            "departments": departments,
            "to_move": waiting_on_older(request.user.company_id).count()
            if request.user.is_admin
            else 0,
            "split_days": SPLIT_DAYS,
            "late_days": LATE_DAYS,
        },
    )


@require_POST
def route(request):
    """The route for a half-filled form, as a piece of a page.

    HTMX asks for this while someone types. It saves nothing.
    """
    return render(
        request,
        "spending/planned_route.html",
        planned_route(
            request.user, request.POST, a_key(request.POST.get("key"))
        ),
    )


def a_key(text):
    try:
        return uuid.UUID(text or "")
    except ValueError:
        return None


def planned_route(person, typed, key=None):
    """Who would need to agree to what has been typed so far.

    `typed` is raw text and may be half finished, so anything that
    cannot be read yet counts as empty.
    """
    rule_set = current_rules(person.company_id)
    if rule_set is None:
        return {"no_rules": True}
    try:
        amount = to_pesewas(typed.get("amount_pesewas") or "")
    except ValueError:
        amount = None
    try:
        needed_on = date.fromisoformat(str(typed.get("needed_on") or ""))
    except ValueError:
        needed_on = None
    room = room_for(person.department, needed_on) if needed_on else None
    category = typed.get("category") or ""
    supplier_name = " ".join((typed.get("supplier") or "").split())
    supplier = Supplier.objects.filter(
        company_id=person.company_id, name__iexact=supplier_name
    ).first()
    purchase = purchase_facts(person, supplier, category, amount, itself=key)
    if not supplier_name:
        purchase = replace(purchase, new_supplier=False)
    missing = [
        name
        for name, value in [
            ("supplier", supplier_name),
            ("type", category),
            ("amount", amount),
            ("date", needed_on),
        ]
        if not value
    ]
    directory = Directory(person.company_id)
    steps = plan(rule_set, purchase, person, directory, room, amount or 0)
    return {
        "room": room,
        "steps": steps,
        "people": len({step.person.pk for step in steps if step.person}),
        "nobody": [step for step in steps if not step.person],
        "missing": missing,
        "earlier": purchase.counted - (amount or 0) if amount else 0,
        "split_days": SPLIT_DAYS,
    }


def new(request):
    if request.method == "POST":
        key = a_key(request.POST.get("key"))
        if key is None:
            raise Http404
        return save(request, key)
    return show_form(request, RequestForm(), uuid.uuid4(), {})


def edit(request, key):
    """Finish a draft, or change a request that is still waiting."""
    draft = find(request.user, key)
    if draft.requester_id != request.user.pk or draft.status not in (
        Status.DRAFT,
        Status.WAITING,
    ):
        return redirect("request", key=key)
    if request.method == "POST":
        return save(request, key, draft)
    saved = {
        "title": draft.title,
        "supplier": draft.supplier.name if draft.supplier else "",
        "category": draft.category,
        "amount_pesewas": draft.amount_pesewas,
        "needed_on": draft.needed_on,
        "reason": draft.reason,
    }
    amount = draft.amount_pesewas
    typed = saved | {"amount_pesewas": plain(amount) if amount else ""}
    return show_form(request, RequestForm(initial=saved), key, typed, draft)


def show_form(request, form, key, typed, draft=None, status=200):
    return render(
        request,
        "spending/form.html",
        {
            "form": form,
            "key": key,
            "draft": draft if draft and not draft.number else None,
            "changing": draft if draft and draft.number else None,
            "revision": typed.get("revision") or (draft and draft.revision),
            "suppliers": Supplier.objects.filter(
                company_id=request.user.company_id
            ),
        }
        | planned_route(request.user, typed, key),
        status=status,
    )


def save(request, key, draft=None):
    typed = request.POST
    if "check" in typed:  # Without JavaScript, a button shows the route.
        form = RequestForm(initial=typed.dict())
        return show_form(request, form, key, typed, draft)
    if draft and draft.status == Status.WAITING:
        return save_change(request, draft)
    sending = "send" in typed
    form = RequestForm(typed, sending=sending)
    if not form.is_valid():
        return show_form(request, form, key, typed, draft, status=422)
    try:
        with transaction.atomic():
            contents = with_supplier(request, form)
            saved = services.save_draft(request.user, key, contents)
            if sending:
                saved = services.send(request.user, saved)
    except RequestError as error:
        already = SpendRequest.objects.filter(
            pk=key, requester=request.user
        ).exclude(status=Status.DRAFT)
        if already.exists():  # The button was pressed twice.
            return redirect("request", key=key)
        form.add_error(None, str(error))
        return show_form(request, form, key, typed, draft, status=422)
    if sending:
        messages.success(request, f"{saved.reference} was sent.")
        return redirect("request", key=key)
    messages.success(request, "Draft saved. Only you can see it.")
    return redirect("edit", key=key)


def with_supplier(request, form):
    """The typed contents, with the supplier found or added."""
    name = form.cleaned_data["supplier"]
    company = request.user.company
    return form.cleaned_data | {
        "supplier": services.supplier_named(company, name) if name else None
    }


def save_change(request, found):
    form = RequestForm(request.POST, sending=True)
    if form.is_valid():
        try:
            with transaction.atomic():
                changed = services.change(
                    request.user,
                    found,
                    with_supplier(request, form),
                    int(request.POST.get("revision", "")),
                )
        except ValueError:
            raise Http404 from None
        except RequestError as error:
            form.add_error(None, str(error))
        else:
            messages.success(
                request, f"{changed.reference} was changed and sent again."
            )
            return redirect("request", key=found.pk)
    return show_form(request, form, found.pk, request.POST, found, status=422)


@require_GET
def detail(request, key):
    found = find(request.user, key)
    if found.status == Status.DRAFT:
        return redirect("edit", key=key)
    return show_request(request, found)


def show_request(request, found, typed="", error="", status=200, **forms):
    waiting = found.status == Status.WAITING
    current = next_step(found.route) if waiting else None
    actor = actor_for(request.user, current)
    decisions = [
        d for d in found.decisions.all() if d.revision == found.revision
    ]
    question = open_question(found) if waiting else None
    answering = services.steps_answered(found.route, actor) if actor else []
    room = room_for(found.department, found.needed_on) if actor else None
    history = told(found)
    return render(
        request,
        "spending/detail.html",
        {
            "asked": found,
            "steps": found.route,
            "current": current,
            "actor": actor,
            "answering": [step.label for step in answering],
            "room": room,
            "over_by": room and room.over_by(found.amount_pesewas),
            "left_after": room and room.left - found.amount_pesewas,
            "deciding_over": any(
                step.role == Role.OVER_BUDGET for step in answering
            ),
            # A reason is shown once, even if it covers two steps.
            "comments": {
                (d.decided_by_id, d.reason): d for d in decisions if d.reason
            }.values(),
            "questions": found.questions.all(),
            "open_question": question,
            "history": history,
            "moved": next(
                (
                    entry
                    for entry in history
                    if entry.action == "moved"
                    and entry.details["revision"] == found.revision
                ),
                None,
            ),
            "mine": found.requester_id == request.user.pk,
            "earlier": found.counted_pesewas - found.amount_pesewas,
            "split_days": SPLIT_DAYS,
            "late_days": LATE_DAYS,
            "typed": typed,
            "error": error,
        }
        | purchase_parts(request.user, found, history, forms),
        status=status,
    )


def purchase_parts(person, found, history, forms):
    """The parts of the page about what was bought."""
    bought = found.status == Status.BOUGHT
    if not bought and found.status != Status.APPROVED:
        return {}
    records = may_record(person, found) and (
        found.review != SpendRequest.Review.CHECKED
    )
    initial = {
        "spent_pesewas": found.spent_pesewas,
        "bought_on": found.bought_on or timezone.localdate(),
        "note": last_note(found) if bought else "",
    }
    return {
        "bought": bought,
        "records": records,
        "record_now": records and not bought,
        "purchase_form": forms.get("purchase_form")
        or PurchaseForm(initial=initial, correcting=bought),
        "receipt_form": forms.get("receipt_form") or ReceiptForm(),
        "correcting": "purchase_form" in forms,
        "room_for_files": len(found.receipts.all()) < MOST_FILES,
        "checks": bought and may_check(person, found),
        "check_error": forms.get("check_error", ""),
        "why": forms.get("why", ""),
        "version": bought and version_of(found),
        "left_over": bought and found.amount_pesewas - found.spent_pesewas,
        "note": initial["note"],
        "sent_back_entry": next(
            (e for e in reversed(history) if e.action == "purchase sent back"),
            None,
        ),
    }


def told(request):
    """The history of a request, with names and changes filled in."""
    history = list(request.history.select_related("actor"))
    numbers = {
        entry.details.get(name)
        for entry in history
        for name in ("asked", "for")
    }
    people = Person.objects.in_bulk(numbers - {None})
    suppliers = Supplier.objects.in_bulk(
        {entry.details.get("supplier") for entry in history} - {None}
    )
    before = {}
    files = {}
    for entry in history:
        if entry.action == "receipt added":
            files[entry.details["receipt"]] = entry.details["name"]
        entry.receipt_name = files.get(entry.details.get("receipt"))
        entry.asked = people.get(entry.details.get("asked"))
        entry.for_person = people.get(entry.details.get("for"))
        if entry.action == "changed":
            entry.changes = changes(before, entry.details, suppliers)
        if "title" in entry.details:
            before = entry.details
    return history


def changes(before, after, suppliers):
    """What is different, as (label, old, new)."""
    shown = {
        "title": ("Title", str),
        "supplier": ("Supplier", lambda key: suppliers[key].name),
        "category": ("Type", lambda value: Category(value).label),
        "amount_pesewas": ("Amount", cedis),
        "needed_on": (
            "Needed by",
            lambda text: date_format(date.fromisoformat(text), "j M Y"),
        ),
        "reason": ("Reason", str),
    }
    return [
        (label, show(before[name]), show(after[name]))
        for name, (label, show) in shown.items()
        if before[name] != after[name]
    ]


@require_POST
def ask(request, key):
    found = find(request.user, key)
    form = QuestionForm(request.POST)
    try:
        if not form.is_valid():
            raise RequestError(next(iter(form.errors.values()))[0])
        services.ask(
            request.user,
            found,
            form.cleaned_data["reason"],
            form.cleaned_data["revision"],
        )
    except RequestError as error:
        return show_request(
            request, found, request.POST.get("reason", ""), str(error), 422
        )
    messages.success(
        request, f"{found.requester.name} will see your question."
    )
    return redirect("request", key=key)


@require_POST
def reply(request, key):
    found = find(request.user, key)
    form = ReplyForm(request.POST)
    try:
        if not form.is_valid():
            raise RequestError(next(iter(form.errors.values()))[0])
        services.reply(request.user, found, **form.cleaned_data)
    except RequestError as error:
        return show_request(
            request, found, request.POST.get("text", ""), str(error), 422
        )
    messages.success(request, "Your reply was sent.")
    return redirect("request", key=key)


@require_POST
def withdraw(request, key):
    try:
        found = services.withdraw(request.user, find(request.user, key))
    except RequestError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"{found.reference} was withdrawn.")
    return redirect("request", key=key)


@require_POST
def delete(request, key):
    try:
        services.delete_draft(request.user, find(request.user, key))
    except RequestError as error:
        messages.error(request, str(error))
        return redirect("request", key=key)
    messages.success(request, "Draft deleted.")
    return redirect("requests")


@require_POST
def decide(request, key):
    found = find(request.user, key)
    form = DecisionForm(request.POST)
    if not form.is_valid():
        problem = next(iter(form.errors.values()))[0]
        return show_request(
            request,
            found,
            request.POST.get("reason", ""),
            problem,
            422,
        )
    try:
        decided = services.decide(request.user, found, **form.cleaned_data)
    except RequestError as error:
        return show_request(
            request,
            find(request.user, key),
            form.cleaned_data["reason"],
            str(error),
            422,
        )
    text = f"You {form.cleaned_data['outcome']} {decided.reference}."
    added = getattr(decided, "added", None)
    if added and added.role == Role.OVER_BUDGET:
        text += (
            " The budget has too little left, so the finance director must"
            " agree too."
        )
    messages.success(request, text)
    return redirect("to-decide")
