"""Pages about people: being away, leaving, and who holds a post."""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.views import LoginView
from django.core.cache import cache
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from spending.context import my_board

from . import services
from .forms import (
    AppointForm,
    DeputyForm,
    LeaveForm,
    SignInForm,
    SignUpForm,
)
from .models import Department, Deputy, Invitation, Person
from .services import EmailTakenError, PeopleError

COMPANIES_PER_HOUR = 20  # For the whole site, against automatic sign-ups.


@login_not_required
def sign_in(request):
    """With email and password. The public demo has no passwords."""
    if settings.DEMO:
        raise Http404
    return LoginView.as_view(
        template_name="sign_in.html",
        authentication_form=SignInForm,
        redirect_authenticated_user=True,
    )(request)


@login_not_required
def sign_up(request):
    """Anyone can create a company, and then looks after it."""
    if settings.DEMO:
        raise Http404
    if request.user.is_authenticated:
        return redirect("requests")
    form = SignUpForm(posted(request))
    if form.is_valid():
        answer = create_company(request, form)
        if answer:
            return answer
    return render(
        request,
        "sign_up.html",
        {"form": form},
        status=422 if form.errors else 200,
    )


def create_company(request, form):
    """Sign the founder in, or add the problem to the form."""
    typed = form.cleaned_data
    if Person.objects.filter(email=typed["email"]).exists():
        return already_here(request, form)
    if too_many_companies():
        form.add_error(
            None, "Many companies joined in the last hour. Try again later."
        )
        return None
    try:
        founder = services.start_company(
            name=typed["company"],
            department=typed["department"],
            email=typed["email"],
            password=typed["password"],
            person=typed["person"],
            job_title=typed["job_title"],
        )
    except EmailTakenError:
        return already_here(request, form)
    login(request, founder)
    messages.success(request, f"{founder.company} was created.")
    return redirect("requests")


def already_here(request, form):
    """The email is in use. Often the button was pressed twice.

    With the right password they are signed in. The check is the one on
    the sign-in page, so guessing is slowed down here as well.
    """
    typed = form.cleaned_data
    account = SignInForm(
        request, {"username": typed["email"], "password": typed["password"]}
    )
    if not account.is_valid():
        form.add_error(
            "email", "This email already has an account. Sign in instead."
        )
        return None
    person = account.get_user()
    login(request, person)
    if person.company.name != typed["company"]:
        messages.success(
            request,
            "You already had an account, so you were signed in."
            " No new company was created.",
        )
    return redirect("requests")


def too_many_companies():
    cache.add("companies", 0, 60 * 60)
    return cache.incr("companies") > COMPANIES_PER_HOUR


def posted(request):
    return request.POST if request.method == "POST" else None


def colleague(request, key):
    return get_object_or_404(
        Person.objects.select_related("department", "manager"),
        pk=key,
        company_id=request.user.company_id,
        is_active=True,
    )


def periods(person):
    """Deputies now and later. Past ones stay in the history."""
    return person.deputies.filter(
        cancelled_at__isnull=True, ends_on__gte=timezone.localdate()
    ).select_related("deputy")


def save_deputy(request, form, person):
    """True when saved. A problem is added to the form."""
    if not form.is_valid():
        return False
    try:
        services.name_deputy(request.user, person, **form.cleaned_data)
    except PeopleError as error:
        form.add_error(None, str(error))
        return False
    name = form.cleaned_data["deputy"].name
    messages.success(request, f"{name} can answer on those days.")
    return True


def away(request):
    person = request.user
    form = DeputyForm(person, request.user, posted(request))
    if request.method == "POST" and save_deputy(request, form, person):
        return redirect("away")
    standing_in = Deputy.objects.filter(
        deputy=person,
        cancelled_at__isnull=True,
        ends_on__gte=timezone.localdate(),
    ).select_related("person")
    return render(
        request,
        "people/away.html",
        {
            "form": form,
            "periods": periods(person),
            "standing_in": standing_in,
        },
        status=422 if form.errors else 200,
    )


@require_POST
def cancel_deputy(request, key):
    period = get_object_or_404(
        Deputy, pk=key, company_id=request.user.company_id
    )
    if period.person_id != request.user.pk and not request.user.is_admin:
        raise Http404
    try:
        services.cancel_deputy(request.user, period)
    except PeopleError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "The deputy was cancelled.")
    if period.person_id == request.user.pk:
        return redirect("away")
    return redirect("person", key=period.person_id)


def admins_only(request):
    if not request.user.is_admin:
        raise Http404


def needs_someone(key, name, holder):
    """Somebody at the top has no manager, so that is not a gap."""
    if key.startswith("manager:") and holder is None:
        return False
    return not (holder and holder.is_active)


@require_GET
def people(request):
    admins_only(request)
    staff = {
        person.pk: person
        for person in Person.objects.filter(company_id=request.user.company_id)
        .select_related("department")
        .order_by("name")
    }
    posts = [
        (key, name, staff.get(holder))
        for key, name, holder in services.posts_of(request.user.company_id)
    ]
    return render(
        request,
        "people/people.html",
        {
            "staff": [p for p in staff.values() if p.is_active],
            "posts": [
                p
                for p in posts
                if not p[0].startswith("manager:") and not needs_someone(*p)
            ],
            "empty": [p for p in posts if needs_someone(*p)],
            "departments": Department.objects.filter(
                company_id=request.user.company_id
            ).order_by("name"),
            "invitations": Invitation.objects.open().filter(
                company_id=request.user.company_id
            ),
            "now": timezone.now(),
            "stuck": my_board(request).stuck,
        },
    )


def person(request, key):
    """Everything an administrator can do for one colleague."""
    admins_only(request)
    found = colleague(request, key)
    data = posted(request)
    deputy = DeputyForm(
        found, request.user, data if data and "deputise" in data else None
    )
    leaving = LeaveForm(
        found, request.user, data if data and "leave" in data else None
    )
    if deputy.is_bound and save_deputy(request, deputy, found):
        return redirect("person", key=key)
    if leaving.is_bound and leaving.is_valid():
        try:
            services.leave(
                request.user, found, leaving.cleaned_data["successor"]
            )
        except PeopleError as error:
            leaving.add_error(None, str(error))
        else:
            messages.success(request, f"{found.name} can no longer sign in.")
            return redirect("people")
    held = [
        name
        for _, name, holder in services.posts_of(request.user.company_id)
        if holder == found.pk
    ]
    return render(
        request,
        "people/person.html",
        {
            "person": found,
            "deputy_form": deputy,
            "leave_form": leaving,
            "periods": periods(found),
            "held": held,
            "manager_post": f"manager:{found.pk}",
        },
        status=422 if deputy.errors or leaving.errors else 200,
    )


def appoint(request, post):
    admins_only(request)
    posts = {
        key: (name, holder)
        for key, name, holder in services.posts_of(request.user.company_id)
    }
    if post not in posts:
        raise Http404
    name, holder = posts[post]
    form = AppointForm(request.user, posted(request), holder=holder)
    if request.method == "POST" and form.is_valid():
        try:
            services.appoint(request.user, post, form.cleaned_data["person"])
        except PeopleError as error:
            form.add_error(None, str(error))
        else:
            messages.success(
                request, f"{name}: {form.cleaned_data['person'].name}."
            )
            return redirect("people")
    return render(
        request,
        "people/appoint.html",
        {"form": form, "name": name},
        status=422 if form.errors else 200,
    )
