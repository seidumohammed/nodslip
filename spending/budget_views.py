from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET

from .budgets import (
    BudgetError,
    Quarter,
    departments_shown_to,
    holding,
    room_for,
    rooms,
    set_budget,
    sets_budgets,
)
from .forms import BudgetForm
from .models import SpendRequest

CLOSE = 90  # Per cent promised, when the bar changes colour.


@require_GET
def budgets(request):
    this_quarter = Quarter.of(timezone.localdate())
    quarter = this_quarter
    if "quarter" in request.GET:
        quarter = read_quarter(request.GET["quarter"])
    departments = departments_shown_to(request.user)
    return render(
        request,
        "spending/budgets.html",
        {
            "quarter": quarter,
            "this_quarter": this_quarter,
            "rooms": rooms(departments, quarter),
            "can_set": sets_budgets(request.user) and quarter >= this_quarter,
            "close": CLOSE,
        },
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
                holding(),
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
