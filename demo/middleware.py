from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.shortcuts import redirect
from django.utils import timezone

from . import services
from .models import Demo

# These change nothing in the copy itself.
ALWAYS_ALLOWED = {"demo", "demo-begin", "demo-switch", "demo-leave", "route"}


class DemoMiddleware:
    """Closes a copy when its time is up, and limits changes to it."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.demo = None
        return self.get_response(request)

    def process_view(self, request, view, args, kwargs):
        if not settings.DEMO or not request.user.is_authenticated:
            return None
        services.clean_up_sometimes()
        demo = Demo.objects.filter(company_id=request.user.company_id).first()
        if demo is None:
            return None
        if demo.ends_at <= timezone.now():
            logout(request)
            request.session["demo"] = True
            return redirect("demo")
        request.demo = demo
        allowed = request.resolver_match.url_name in ALWAYS_ALLOWED
        if request.method != "POST" or allowed:
            return None
        if demo.view_only:
            problem = "This copy is for looking only, so nothing was changed."
        elif not services.changes_left(demo):
            problem = "This copy has reached its limit. Start a new one."
        else:
            return None
        messages.error(request, problem)
        return redirect("requests")
