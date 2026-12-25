"""Pages for administrators: departments, details and invitations."""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_not_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from . import invitations, passwords, services
from .forms import (
    DepartmentForm,
    DetailsForm,
    InviteForm,
    JoinForm,
    SignInForm,
)
from .models import Department, Invitation
from .services import EmailTakenError, PeopleError
from .views import admins_only, colleague, posted


def form_page(request, form, title, button, note=""):
    return render(
        request,
        "people/form.html",
        {"form": form, "title": title, "button": button, "note": note},
        status=422 if form.errors else 200,
    )


def department(request, key=None):
    """Add a department, or rename one."""
    admins_only(request)
    found = key and get_object_or_404(
        Department, pk=key, company_id=request.user.company_id
    )
    form = DepartmentForm(
        posted(request), initial={"name": found.name} if found else None
    )
    if form.is_valid():
        name = form.cleaned_data["name"]
        try:
            if found:
                services.rename_department(request.user, found, name)
            else:
                services.add_department(request.user, name)
        except PeopleError as error:
            form.add_error("name", str(error))
        else:
            messages.success(request, f"{name} was saved.")
            return redirect("people")
    if found:
        return form_page(request, form, f"Rename {found.name}", "Save")
    return form_page(request, form, "Add a department", "Add department")


def details(request, key):
    """Correct someone's name, job title or department."""
    admins_only(request)
    found = colleague(request, key)
    form = DetailsForm(
        request.user,
        posted(request),
        initial={
            "name": found.name,
            "job_title": found.job_title,
            "department": found.department,
        },
    )
    if form.is_valid():
        try:
            services.change_details(request.user, found, **form.cleaned_data)
        except PeopleError as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, "The details were saved.")
            return redirect("person", key=key)
    return form_page(
        request,
        form,
        f"Details of {found.name}",
        "Save",
        "Requests that were already sent stay with the old department.",
    )


@require_POST
def administrator(request, key):
    """Share the job of looking after people, or take it back."""
    admins_only(request)
    found = colleague(request, key)
    on = request.POST.get("on") == "1"
    try:
        services.set_administrator(request.user, found, on)
    except PeopleError as error:
        messages.error(request, str(error))
    else:
        can = "can now" if on else "can no longer"
        messages.success(request, f"{found.name} {can} look after people.")
    return redirect("person", key=key)


def invite(request):
    admins_only(request)
    form = InviteForm(request.user, posted(request))
    if form.is_valid():
        try:
            found = invitations.invite(request.user, **form.cleaned_data)
        except PeopleError as error:
            form.add_error(None, str(error))
        else:
            return redirect("invitation", key=found.pk)
    return form_page(
        request,
        form,
        "Invite a colleague",
        "Make the link",
        "You get a link to send them yourself."
        if not settings.MAIL_ON
        else "On the next page you can email the link, or copy it.",
    )


@never_cache
def invitation(request, key):
    """The link to send, with buttons to replace or cancel it."""
    admins_only(request)
    found = get_object_or_404(
        Invitation.objects.open().select_related("department", "manager"),
        pk=key,
        company_id=request.user.company_id,
    )
    if request.method == "POST":
        return change_invitation(request, found)
    address = reverse("join", args=[invitations.token_of(found)])
    return render(
        request,
        "people/invitation.html",
        {
            "invitation": found,
            "ended": found.ends_at <= timezone.now(),
            "link": request.build_absolute_uri(address),
        },
    )


def change_invitation(request, found):
    try:
        if "email" in request.POST and settings.MAIL_ON:
            invitations.send_by_email(request.user, found)
            messages.success(
                request, f"The invitation is on its way to {found.email}."
            )
            return redirect("invitation", key=found.pk)
        if "cancel" in request.POST:
            invitations.cancel(request.user, found)
            messages.success(request, "The invitation was cancelled.")
            return redirect("people")
        invitations.renew(request.user, found)
    except PeopleError as error:
        messages.error(request, str(error))
        return redirect("people")
    messages.success(request, "This is a new link. The old one stopped.")
    return redirect("invitation", key=found.pk)


@never_cache
@login_not_required
def join(request, token):
    """Where the link leads: choose a password and start."""
    found = invitations.find(token)
    if found and found.person_id:
        return joined(request, found)
    if (
        found is None
        or found.cancelled_at
        or found.ends_at <= timezone.now()
        or request.user.is_authenticated
    ):
        works = found and request.user.is_authenticated
        return render(
            request,
            "people/join_problem.html",
            {"signed_in": works},
            status=200 if works else 404,
        )
    form = JoinForm(found, posted(request))
    if form.is_valid():
        try:
            person = invitations.join(
                found,
                form.cleaned_data["password"],
                by_email=invitations.was_emailed(token),
            )
        except PeopleError:
            return redirect("join", token=token)  # It explains why.
        except EmailTakenError:
            form.add_error(
                None,
                "This email already has an account. Ask for an invitation"
                " to another address.",
            )
        else:
            login(request, person)
            passwords.ask_to_confirm(person)
            messages.success(request, f"Welcome to {found.company}.")
            return redirect("requests")
    return render(
        request,
        "people/join.html",
        {"form": form, "invitation": found},
        status=422 if form.errors else 200,
    )


def joined(request, found):
    """The link was used. Often the button was pressed twice."""
    if request.user.is_authenticated:
        if request.user.pk == found.person_id:
            return redirect("requests")
    elif request.method == "POST":
        account = SignInForm(
            request,
            {
                "username": found.email,
                "password": request.POST.get("password", ""),
            },
        )
        if account.is_valid():
            login(request, account.get_user())
            return redirect("requests")
    return render(
        request, "people/join_problem.html", {"used": True}, status=404
    )
