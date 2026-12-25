"""Pages that need no account."""

from django.contrib.auth.decorators import login_not_required
from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from spending.views import my_requests


@login_not_required
@require_safe
def health(request):
    """Says that the site is running, without waking the database."""
    return HttpResponse("ok", content_type="text/plain")


@login_not_required
@require_safe
@never_cache  # After signing out, Back must not show the old page.
def home(request):
    """The first page for visitors, and for staff their own requests."""
    if request.user.is_authenticated:
        return my_requests(request)
    return render(request, "welcome.html")


@login_not_required
@require_safe
def privacy(request):
    return render(request, "privacy.html")
