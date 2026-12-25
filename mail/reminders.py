"""Finds what people should be told, without an event to start it.

Running it twice adds nothing, because each email has its own key. It
also tells people whose turn began in another way: a deputy whose first
day it is, or the successor of someone who left.
"""

from datetime import timedelta

from django.utils import timezone

from people.models import Company
from spending.models import SpendRequest
from spending.routes import waiting_steps

from . import news, outbox

Status = SpendRequest.Status
BEFORE_THE_END = timedelta(days=7)


def find_reminders():
    now = timezone.now()
    for company in Company.objects.filter(
        spendrequest__status=Status.WAITING
    ).distinct():
        if company.closes_at and company.closes_at <= now:
            continue
        for request, step in waiting_steps(company.pk):
            news.tell(request, step, now)
    begun = now - SpendRequest.APPROVAL_LASTS
    for request in SpendRequest.objects.filter(
        status=Status.APPROVED,
        approved_at__gt=begun,
        approved_at__lte=begun + BEFORE_THE_END,
    ):
        news.add("ending", request.pk, request, request.requester_id, now)
    outbox.forget_old()
