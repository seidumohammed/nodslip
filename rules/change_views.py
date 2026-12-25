"""Changing the rules: versions, the editor, and waiting requests."""

from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_POST

from people.directory import Directory
from people.services import PeopleError
from people.views import admins_only
from spending.services import RequestError, move

from .changing import (
    TRY_DAYS,
    TRY_MOST,
    Compared,
    change_rules,
    department_names,
    differences,
    own_roles,
    same_rules,
    trial_of,
    try_out,
    waiting_now,
    waiting_on_older,
    who_is_asked,
)
from .forms import (
    MOST_RULES,
    MoveForm,
    NoteForm,
    RulesForm,
    as_typed,
    to_rows,
    with_rows,
)
from .models import RuleSet
from .services import RulesError, current_rules
from .views import preview_of

SHOWN = 50


@require_GET
def versions(request):
    """Every version, and what changed between any two of them."""
    found = list(
        RuleSet.objects.filter(
            company_id=request.user.company_id
        ).select_related("published_by")
    )
    if not found:
        return redirect("rules")
    newest = found[0].version
    new = a_version(found, request.GET.get("new"), newest)
    old = a_version(found, request.GET.get("old"), max(new.version - 1, 1))
    names = department_names(request.user.company_id)
    return render(
        request,
        "rules/versions.html",
        {
            "versions": found,
            "old": old,
            "new": new,
            "differences": differences(old, new, names),
        },
    )


def a_version(found, text, otherwise):
    wanted = text if text and text.isdecimal() else otherwise
    for rule_set in found:
        if rule_set.version == int(wanted):
            return rule_set
    raise Http404


def change(request):
    """The editor, and the page that checks the rules before they go.

    The rules travel in the form until they are published. The button
    that was pressed says what to do with them.
    """
    admins_only(request)
    company_id = request.user.company_id
    latest = current_rules(company_id)
    if latest is None:
        return redirect("start-rules")
    if request.method != "POST":
        return edit(request, RulesForm(as_typed(latest), company_id))
    typed = request.POST
    rows = to_rows(typed)
    if "add" in typed and len(rows) < MOST_RULES:
        rows.append({})
        form = RulesForm(with_rows(typed, rows), company_id)
        return edit(request, form, focus=len(rows) - 1)
    if typed.get("remove", "").isdecimal():
        gone = int(typed["remove"])
        rows = [row for number, row in enumerate(rows) if number != gone]
        return edit(request, RulesForm(with_rows(typed, rows), company_id))
    form = RulesForm(typed, company_id)
    if not form.is_valid():
        return edit(request, form, status=422)
    if "edit" in typed:
        return edit(request, form)
    note = NoteForm(typed if "publish" in typed else None)
    if note.is_valid():
        try:
            published = change_rules(
                request.user,
                form.cleaned_data["based_on"],
                *form.chosen(),
                note.cleaned_data["note"],
            )
        except RulesError:  # The page lists them.
            note.add_error(None, "These rules cannot be used yet. See below.")
        except PeopleError as error:
            note.add_error(None, str(error))
        else:
            messages.success(
                request,
                f"Version {published.version} is in force. It applies to"
                " requests sent from now on.",
            )
            return redirect("rules")
    return check(request, form, note, latest)


def edit(request, form, focus=None, status=200):
    return render(
        request,
        "rules/change.html",
        {
            "form": form,
            "full": len(form.rules) >= MOST_RULES,
            "focus": focus,
        }
        | what_changes(request.user, form),
        status=status,
    )


def what_changes(person, form):
    """The preview, with the differences from the rules in force."""
    found = preview_of(person, form) | {"editing": True}
    if "unreadable" not in found:
        found["differences"] = differences(
            current_rules(person.company_id),
            trial_of(*form.chosen()),
            department_names(person.company_id),
        )
    return found


@require_POST
def preview(request):
    """What the typed rules mean, as a piece of a page, for HTMX."""
    admins_only(request)
    if current_rules(request.user.company_id) is None:
        raise Http404
    form = RulesForm(request.POST, request.user.company_id)
    return render(
        request, "rules/what_changes.html", what_changes(request.user, form)
    )


def check(request, form, note, latest):
    """Everything to know before publishing."""
    person = request.user
    chosen = form.chosen()
    trial = try_out(person.company_id, latest, trial_of(*chosen))
    found = what_changes(person, form)
    held = own_roles(person, Directory(person.company_id))
    return render(
        request,
        "rules/check.html",
        {
            "form": form,
            "note": note,
            "latest": latest,
            "same": same_rules(latest, *chosen),
            "trial": trial,
            "different": trial.different[:SHOWN],
            "more_different": max(0, len(trial.different) - SHOWN),
            "try_days": TRY_DAYS,
            "try_most": TRY_MOST,
            "waiting": waiting_now(person.company_id).count(),
            "own": sorted({d.role for d in found["differences"]} & held),
        }
        | found,
        status=422 if note.errors else 200,
    )


def waiting(request):
    """Move waiting requests to the current rules, one by one."""
    admins_only(request)
    company_id = request.user.company_id
    latest = current_rules(company_id)
    if latest is None:
        return redirect("rules")
    form = MoveForm(
        request.POST if request.method == "POST" else None,
        initial={"version": latest.version},
    )
    chosen = request.POST.getlist("request")
    if request.method == "POST":
        if not chosen:
            form.add_error(None, "Choose at least one request.")
        if form.is_valid():
            move_all(request, form, chosen)
            return redirect("move-waiting")
    return render(
        request,
        "rules/waiting.html",
        {
            "form": form,
            "latest": latest,
            "found": older(company_id, latest, chosen, "all" in request.GET),
            "total": waiting_on_older(company_id).count(),
        },
        status=422 if form.errors else 200,
    )


def older(company_id, latest, chosen, everything):
    """Requests under earlier rules, with who would be asked instead."""
    directory = Directory(company_id)
    found = []
    requests = (
        waiting_on_older(company_id)
        .select_related("department", "requester", "rule_set")
        .prefetch_related("steps", "decisions")
        .order_by("sent_at")[:SHOWN]
    )
    for request in requests:
        before = [
            step.get_role_display()
            for step in request.steps.all()
            if step.revision == request.revision
        ]
        after = who_is_asked(latest, request, directory)
        request.answers = sum(
            decision.revision == request.revision
            for decision in request.decisions.all()
        )
        request.ticked = everything or str(request.pk) in chosen
        found.append(Compared(request, before, after))
    return found


def move_all(request, form, keys):
    """Each move stands alone, so one problem does not stop the rest."""
    moved = []
    wanted = [str(key) for key in keys]
    for found in waiting_on_older(request.user.company_id):
        if str(found.pk) not in wanted:
            continue
        try:
            move(
                request.user,
                found,
                form.cleaned_data["version"],
                form.cleaned_data["why"],
            )
        except (PeopleError, RequestError) as error:
            messages.error(request, f"{found.reference} stays: {error}")
        else:
            moved.append(found.reference)
    if moved:
        messages.success(
            request,
            f"Moved to version {form.cleaned_data['version']}:"
            f" {', '.join(moved)}.",
        )
