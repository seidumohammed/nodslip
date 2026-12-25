"""Starting the first approval rules of a new company."""

from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from people.directory import Directory
from people.models import Role
from people.services import PeopleError, setting_up
from people.views import admins_only

from .changing import department_names
from .forms import StartForm
from .services import RulesError, rule_problems
from .setup import AlreadyStartedError, gaps, start_rules

GAPS_SHOWN = 10


def preview_of(person, form):
    """What the typed choices mean, for first and for later rules."""
    if not form.is_valid():
        return {"unreadable": True}
    rules, two_people_above = form.chosen()
    names = department_names(person.company_id)
    problems = rule_problems(person.company, rules)
    found = gaps(person.company_id, rules, two_people_above)
    return {
        "rules": [(Role(r.role).label, r.condition(names)) for r in rules],
        "two_people_above": two_people_above,
        "problems": problems,
        # An empty role stops everybody, so it is shown on its own.
        "gaps": [] if problems else found[:GAPS_SHOWN],
        "more_gaps": 0 if problems else max(0, len(found) - GAPS_SHOWN),
    }


def suggested(person):
    """The suggestions, checked as if someone had typed them."""
    directory = Directory(person.company_id)
    it_lead = directory.active(directory.holders.get(Role.IT_LEAD))
    form = StartForm(initial={"software": bool(it_lead)})
    typed = {name: form[name].value() for name in form.fields}
    return form, StartForm(typed)


def start(request):
    """The form, with a preview that follows what is typed."""
    admins_only(request)
    if not setting_up(request.user.company_id):
        return redirect("rules")
    if request.method != "POST":
        form, filled = suggested(request.user)
        return show(request, form, preview_of(request.user, filled))
    form = StartForm(request.POST)
    preview = preview_of(request.user, form)
    if "check" in request.POST or not form.is_valid():
        return show(request, form, preview)
    try:
        start_rules(request.user, *form.chosen())
    except AlreadyStartedError:
        return redirect("rules")  # The page shows which ones.
    except RulesError:  # The preview lists them.
        form.add_error(None, "Someone is missing. See below.")
    except PeopleError as error:
        form.add_error(None, str(error))
    else:
        messages.success(
            request, "The rules have started. Requests can be sent now."
        )
        return redirect("rules")
    return show(request, form, preview)


def show(request, form, preview):
    return render(
        request,
        "rules/start.html",
        {"form": form} | preview,
        status=422 if form.errors else 200,
    )


@require_POST
def preview(request):
    """The same preview as a piece of a page. HTMX asks for it."""
    admins_only(request)
    return render(
        request,
        "rules/preview.html",
        preview_of(request.user, StartForm(request.POST)),
    )
