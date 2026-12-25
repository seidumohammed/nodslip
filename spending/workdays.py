"""Working days are Monday to Friday. Holidays are not counted."""

from datetime import timedelta

from django.utils import timezone


def after_working_days(start, days):
    """The same time of day, this many working days later.

    Something that arrives at the weekend starts on Monday morning.
    """
    moment = timezone.localtime(start)
    if moment.weekday() > 4:
        moment += timedelta(days=7 - moment.weekday())
        moment = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    while days:
        moment += timedelta(days=1)
        if moment.weekday() < 5:
            days -= 1
    return moment
