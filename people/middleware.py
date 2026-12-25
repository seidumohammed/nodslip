from django.contrib import messages
from django.contrib.auth import logout
from django.shortcuts import redirect
from django.utils import timezone

from mail import outbox

from . import closing


class ClosingMiddleware:
    """Deletes companies when their time has come.

    There is no timer. Any visit to the site does the work, and people
    of a company that has closed are never let in, whether or not it
    is deleted yet.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view, args, kwargs):
        if request.resolver_match.url_name == "health":
            return None
        closing.remove_closed_sometimes()
        outbox.look_sometimes()
        if not request.user.is_authenticated:
            return None
        closes_at = request.user.company.closes_at
        if closes_at is None or closes_at > timezone.now():
            return None
        return closed(request)


def closed(request):
    logout(request)
    closing.remove_closed()
    messages.success(
        request, "The company was closed and its data was deleted."
    )
    return redirect("sign-in")
