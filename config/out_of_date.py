"""What people see when a page is too old for its buttons to work.

Each form carries a hidden token, so another website cannot press a
button for someone. Signing in changes the token, and a page that was
already open still has the old one. Nothing is done with the request:
the person goes to a fresh page and is asked to try again.
"""

from urllib.parse import urlsplit

from django.conf import settings
from django.contrib import messages
from django.http import HttpResponseForbidden
from django.shortcuts import redirect
from django.urls import reverse

TRY_AGAIN = (
    "This page was out of date, so nothing was changed. Please try again."
)


def out_of_date(request, reason=""):
    if request.headers.get("HX-Request"):
        return HttpResponseForbidden()  # Only a check while typing.
    if settings.DEMO and request.path == reverse("demo-begin"):
        # A second press. The page shows the copy if there is one.
        return redirect("demo")
    signing_in = request.path in (reverse("sign-in"), reverse("sign-up"))
    if signing_in and request.user.is_authenticated:
        return redirect("requests")  # The first press worked.
    if request.resolver_match.url_name in ("join", "reset"):
        return redirect(request.path)  # It knows if the first press worked.
    messages.error(request, TRY_AGAIN)
    came_from = urlsplit(request.headers.get("Referer", ""))
    if came_from.netloc != request.get_host():
        return redirect("requests")
    # Two slashes at the start would lead to another website.
    path = "/" + came_from.path.lstrip("/")
    return redirect(path + (f"?{came_from.query}" if came_from.query else ""))
