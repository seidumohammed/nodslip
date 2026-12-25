from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET

from .budgets import Quarter, departments_shown_to
from .reports import Period, as_csv, departments_in_file, report


def read_period(text):
    try:
        return Period.read(text)
    except ValueError:
        raise Http404 from None


@require_GET
def reports(request):
    now = Quarter.of(timezone.localdate())
    period = read_period(request.GET.get("period", now.key))
    departments = list(departments_shown_to(request.user))
    in_file = set(departments_in_file(request.user))
    return render(
        request,
        "spending/reports.html",
        {
            "period": period,
            "report": report(departments, period),
            "quarters": [
                Period(period.year, number) for number in (1, 2, 3, 4)
            ],
            "whole_year": Period(period.year),
            "several": len(departments) > 1,
            "has_file": bool(in_file),
            # With few requests, a supplier's total gives one away.
            "in_detail": in_file.issuperset(departments),
        },
    )


@require_GET
def download(request):
    """The requests behind a report, or all of them."""
    departments = departments_in_file(request.user)
    if not departments:
        raise Http404
    wanted = request.GET.get("period", "")
    period = read_period(wanted) if wanted else None
    name = f"nodslip-{period.key if period else 'all'}.csv"
    return HttpResponse(
        as_csv(departments, period),
        content_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )
