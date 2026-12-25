from django.contrib import messages
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET

from .budgets import (
    BudgetError,
    Quarter,
    departments_shown_to,
    has_finance_director,
    holding,
    room_for,
    rooms,
    set_budget,
    set_budgets,
    sets_budgets,
)
from .forms import BudgetForm, BudgetsForm
from .models import SpendRequest

CLOSE = 90  # Per cent promised, when the bar changes colour.


@require_GET
def budgets(request):
    this_quarter = Quarter.of(timezone.localdate())
    quarter = this_quarter
    if "quarter" in request.GET:
        quarter = read_quarter(request.GET["quarter"])
    departments = departments_shown_to(request.user)
    found = rooms(departments, quarter)
    can_set = sets_budgets(request.user) and quarter >= this_quarter
    return render(
        request,
        "spending/budgets.html",
        {
            "quarter": quarter,
            "this_quarter": this_quarter,
            "rooms": found,
            "to_set": can_set and any(room.budget is None for room in found),
            "nobody_sets": not has_finance_director(request.user.company_id),
            "close": CLOSE,
        },
    )


def set_many(request, quarter):
    """Every missing budget of a quarter on one page.

    Starts from the amounts of the quarter before, because most
    budgets change little.
    """
    quarter = read_quarter(quarter)
    if not sets_budgets(request.user) or quarter < Quarter.of(
        timezone.localdate()
    ):
        raise Http404
    departments = departments_shown_to(request.user)
    missing = [r for r in rooms(departments, quarter) if r.budget is None]
    back = f"{reverse('budgets')}?quarter={quarter.key}"
    if not missing:  # Often the button was pressed twice.
        return redirect(back)
    before = {
        room.department.pk: room.amount
        for room in rooms(departments, quarter.previous)
        if room.budget
    }
    form = BudgetsForm(
        missing, before, request.POST if request.method == "POST" else None
    )
    if form.is_valid():
        amounts = form.amounts()
        try:
            set_budgets(request.user, quarter, amounts)
        except BudgetError as error:
            form.add_error(None, str(error))
        else:
            names = ", ".join(str(department) for department in amounts)
            messages.success(request, f"Budgets saved for {names}.")
            return redirect(back)
    return render(
        request,
        "spending/set_budgets.html",
        {
            "form": form,
            "quarter": quarter,
            "copied": any(r.department.pk in before for r in missing),
        },
        status=422 if form.errors else 200,
    )


def read_quarter(text):
    try:
        return Quarter.read(text)
    except ValueError:
        raise Http404 from None


def budget(request, key, quarter):
    """One budget: what uses it, and a form for the finance director."""
    quarter = read_quarter(quarter)
    department = get_object_or_404(departments_shown_to(request.user), pk=key)
    room = room_for(department, quarter.starts_on)
    can_set = sets_budgets(request.user) and quarter >= Quarter.of(
        timezone.localdate()
    )
    if request.method == "POST" and not can_set:
        raise Http404
    form = BudgetForm(
        request.POST if request.method == "POST" else None,
        changing=room.budget is not None,
        initial={"amount_pesewas": room.amount or None},
    )
    if request.method == "POST" and form.is_valid():
        try:
            set_budget(
                request.user,
                department,
                quarter,
                form.cleaned_data["amount_pesewas"],
                form.cleaned_data.get("reason", ""),
            )
        except BudgetError as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, f"The {department} budget was saved.")
            return redirect("budget", key=key, quarter=quarter.key)
    return render(
        request,
        "spending/budget.html",
        {
            "room": room,
            "quarter": quarter,
            "form": form if can_set else None,
            "using": SpendRequest.objects.filter(
                holding() | Q(status=SpendRequest.Status.BOUGHT),
                department=department,
                needed_on__gte=quarter.starts_on,
                needed_on__lt=quarter.next.starts_on,
            )
            .select_related("requester")
            .order_by("approved_at"),
            "close": CLOSE,
        },
        status=422 if form.errors else 200,
    )
