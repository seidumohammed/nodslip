from .models import Question, SpendRequest
from .purchases import checks_purchases
from .routes import board, waiting_steps


def waiting_for_me(request):
    """The numbers beside the links at the top of every page."""
    person = getattr(request, "user", None)
    if person is None or not person.is_authenticated:
        return {}
    found = my_board(request)
    return {
        "to_decide_count": len(found.mine),
        "stuck_count": len(found.stuck),
        "question_count": len(my_questions(request) | my_sent_back(request)),
        "checks": my_checks(request) is not None,
        "check_count": my_checks(request),
    }


def my_waiting(request):
    """The company's waiting requests, read once for each page."""
    if not hasattr(request, "nodslip_waiting"):
        request.nodslip_waiting = waiting_steps(request.user.company_id)
    return request.nodslip_waiting


def my_board(request):
    """Worked out once for each page, however often it is needed."""
    if not hasattr(request, "nodslip_board"):
        request.nodslip_board = board(request.user, my_waiting(request))
    return request.nodslip_board


def my_questions(request):
    """Keys of my requests that have a question I should answer."""
    if not hasattr(request, "nodslip_questions"):
        request.nodslip_questions = {
            question.request_id
            for question in Question.objects.filter(
                request__requester=request.user,
                request__status=SpendRequest.Status.WAITING,
                answer__isnull=True,
            ).select_related("request")
            if question.revision == question.request.revision
        }
    return request.nodslip_questions


def my_sent_back(request):
    """Keys of my purchases that finance has a question about."""
    if not hasattr(request, "nodslip_sent_back"):
        request.nodslip_sent_back = set(
            SpendRequest.objects.filter(
                requester=request.user,
                review=SpendRequest.Review.SENT_BACK,
            ).values_list("pk", flat=True)
        )
    return request.nodslip_sent_back


def to_check(person):
    """Purchases that this person may check, but never their own."""
    return (
        SpendRequest.objects.filter(
            company_id=person.company_id,
            review=SpendRequest.Review.TO_CHECK,
        )
        .exclude(requester=person)
        .exclude(recorded_by=person)
    )


def my_checks(request):
    """How many purchases wait for me, or None if I check none."""
    if not hasattr(request, "nodslip_checks"):
        request.nodslip_checks = (
            to_check(request.user).count()
            if checks_purchases(request.user)
            else None
        )
    return request.nodslip_checks
