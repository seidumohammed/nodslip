from functools import wraps
from uuid import UUID

from django.conf import settings
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_not_required
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from people.models import Person
from spending.routes import board

from . import ready, services


def demo_only(view):
    """The page does not exist where the demo is switched off."""

    @wraps(view)
    def checked(request, *args, **kwargs):
        if not settings.DEMO:
            raise Http404
        return view(request, *args, **kwargs)

    return checked


def button_only(view):
    """Only the button changes anything.

    A reload, for example after the server was asleep, goes to the
    demo page and does not show an empty error.
    """

    @wraps(view)
    def checked(request, *args, **kwargs):
        if request.method != "POST":
            return redirect("demo")
        return view(request, *args, **kwargs)

    return checked


@login_not_required
@require_GET
def health(request):
    """Says that the site is running, without waking the database."""
    return HttpResponse("ok", content_type="text/plain")


@login_not_required
@require_GET
@never_cache  # The Back button must ask again, for a fresh token.
@demo_only
def welcome(request):
    if request.demo:
        return redirect("requests")
    ready.refill()
    return render(
        request,
        "demo/welcome.html",
        {"ended": request.session.get("demo", False)},
    )


@login_not_required
@demo_only
@button_only
def begin(request):
    """Start a copy, or go back to the one already open."""
    if request.demo and "again" not in request.POST:
        return redirect("requests")
    services.clean_up_sometimes()
    demo = ready.start_for(services.visitor_address(request))
    services.enter(
        request,
        Person.objects.get(company=demo.pk, name=services.FIRST_PERSON),
    )
    ready.refill()
    return redirect("requests")


@demo_only
@button_only
def switch(request):
    """Continue as a colleague. Only inside the visitor's own copy."""
    if request.demo is None:
        raise Http404
    try:
        person = get_object_or_404(
            Person,
            pk=int(request.POST.get("person", "")),
            company_id=request.demo.pk,
            is_active=True,
        )
    except ValueError as error:
        raise Http404 from error
    services.enter(request, person)
    if request.POST.get("stay"):
        return redirect("request", key=uuid_or_404(request.POST["stay"]))
    return redirect("to-decide" if board(person).mine else "requests")


def uuid_or_404(text):
    try:
        return UUID(text)
    except ValueError as error:
        raise Http404 from error


@demo_only
@button_only
def leave(request):
    logout(request)
    return redirect("demo")
