"""Pages for passwords and for closing a company."""

from django.contrib import messages
from django.contrib.auth import login, update_session_auth_hash
from django.contrib.auth.decorators import login_not_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from . import closing, passwords
from .forms import ChangePasswordForm, CloseForm, NewPasswordForm, SignInForm
from .middleware import closed
from .models import Person
from .services import PeopleError
from .staff_views import no_demo
from .views import admins_only, colleague, posted


def account(request):
    """Someone's own details, and a new password."""
    no_demo()
    form = ChangePasswordForm(request.user, posted(request))
    if form.is_valid():
        passwords.change(request.user, form.cleaned_data["password"])
        update_session_auth_hash(request, request.user)
        messages.success(
            request, "Your password was changed. Other devices are signed out."
        )
        return redirect("account")
    return render(
        request,
        "people/account.html",
        {"form": form},
        status=422 if form.errors else 200,
    )


@never_cache
@require_POST
def password_link(request, key):
    """The link is shown once and never saved."""
    no_demo()
    admins_only(request)
    found = colleague(request, key)
    try:
        args = passwords.make_link(request.user, found)
    except PeopleError as error:
        messages.error(request, str(error))
        return redirect("person", key=key)
    link = request.build_absolute_uri(reverse("reset", args=args))
    return render(
        request, "people/password_link.html", {"person": found, "link": link}
    )


@never_cache
@login_not_required
def reset(request, who, token):
    """Where the link leads: choose a new password."""
    no_demo()
    found = passwords.person_for(who, token)
    if found is None:
        return used_link(request, who)
    if request.user.is_authenticated:
        return problem(request, 200)
    form = NewPasswordForm(found, posted(request))
    if form.is_valid():
        try:
            person = passwords.reset(who, token, form.cleaned_data["password"])
        except PeopleError:
            return redirect("reset", who=who, token=token)
        login(request, person)
        messages.success(request, "Your password was changed.")
        return redirect("requests")
    return render(
        request,
        "people/reset.html",
        {"form": form, "person": found},
        status=422 if form.errors else 200,
    )


def used_link(request, who):
    """Often a second press, after the first one worked."""
    key = who.partition("-")[0]
    if request.user.is_authenticated:
        if str(request.user.pk) == key:
            return redirect("requests")
    elif request.method == "POST" and key.isdecimal():
        person = Person.objects.filter(pk=key[:18]).first()
        account = SignInForm(
            request,
            {
                "username": person.email if person else "",
                "password": request.POST.get("password", ""),
            },
        )
        if account.is_valid():
            login(request, account.get_user())
            return redirect("requests")
    return problem(request, 404)


def problem(request, status):
    return render(
        request,
        "people/join_problem.html",
        {"signed_in": status == 200},
        status=status,
    )


def close(request):
    """Close the company, or see that it is closing."""
    no_demo()
    company = request.user.company
    if company.closes_at is None:
        admins_only(request)
    form = CloseForm(request.user, posted(request))
    if form.is_valid():
        try:
            company = closing.close(request.user)
        except PeopleError as error:
            form.add_error(None, str(error))
        else:
            if company.closes_at <= timezone.now():
                return closed(request)
            return redirect("close")
    alone = Person.objects.filter(company=company).count() == 1
    return render(
        request,
        "people/close.html",
        {
            "form": form,
            "alone": alone,
            "days": closing.NOTICE.days,
            "may_stop": closing.may_stop(request.user),
        },
        status=422 if form.errors else 200,
    )


@require_POST
def keep(request):
    no_demo()
    if not closing.may_stop(request.user):
        raise Http404
    try:
        closing.keep(request.user)
    except PeopleError as error:
        messages.error(request, str(error))
    else:
        messages.success(
            request, f"{request.user.company} stays open. Nothing was deleted."
        )
    return redirect("requests")
