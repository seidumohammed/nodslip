"""What was really bought, its receipts, and finance's check.

One request has one purchase, which ends it. The part of the approved
amount that was not spent goes back to the budget by itself, because
only what was spent is added up from then on. The locks are the ones
in services.py.
"""

import hashlib

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from history.services import record
from mail import news
from people.services import fresh, hold_company

from .budgets import lock_room, sees_all_money
from .models import Receipt, ReceiptFile, SpendRequest
from .money import cedis
from .services import RequestError, lock_request

Status = SpendRequest.Status
Review = SpendRequest.Review
MB = 1024 * 1024
LARGEST_FILE = 2 * MB
MOST_FILES = 5  # For each purchase.
COMPANY_SPACE = 50 * MB
SITE_SPACE = 300 * MB  # The free database holds 500.
STARTS = {
    b"%PDF-": Receipt.Kind.PDF,
    b"\xff\xd8\xff": Receipt.Kind.JPEG,
    b"\x89PNG\r\n\x1a\n": Receipt.Kind.PNG,
}


def kind_of(contents):
    """Looks inside. A name or a browser can say anything."""
    for start, kind in STARTS.items():
        if contents.startswith(start):
            return kind
    return None


def checks_purchases(person):
    return sees_all_money(person)


def may_record(person, request):
    """The person who asked. Finance, once that person has left."""
    if request.requester_id == person.pk:
        return True
    return (
        request.company_id == person.company_id
        and not request.requester.is_active
        and checks_purchases(person)
    )


def may_check(person, request):
    return (
        request.company_id == person.company_id
        and person.pk not in (request.requester_id, request.recorded_by_id)
        and checks_purchases(person)
    )


def _start(person, request):
    """Lock the request, and keep people and roles as they are."""
    request = lock_request(request)
    hold_company(request.company_id)
    if fresh(person, person) is None:
        raise RequestError("Your account is switched off.")
    return request


def _start_recording(person, request):
    request = _start(person, request)
    if not may_record(person, request):
        raise RequestError("Only the person asking can record this.")
    return request


@transaction.atomic
def record_purchase(person, request, pesewas, bought_on, note="", at=None):
    """Record what was bought, or correct it until it is checked.

    Something bought in time may be recorded late. The money is gone
    either way, and hiding that would make the budget wrong.
    """
    now = at or timezone.now()
    request = _start_recording(person, request)
    if request.status not in (Status.APPROVED, Status.BOUGHT):
        raise RequestError("This request is not approved.")
    note = note.strip()
    if (request.spent_pesewas, request.bought_on) == (pesewas, bought_on):
        last = last_note(request)
        if note == last and request.review != Review.SENT_BACK:
            return request  # The button was pressed twice.
        if not note or note == last:
            raise RequestError(
                "Add a receipt, or write a note that explains it."
            )
    if request.review == Review.CHECKED:
        raise RequestError("Finance has already checked this purchase.")
    if pesewas <= 0:
        raise RequestError("The amount must be more than zero.")
    if pesewas > request.amount_pesewas:
        allowed = cedis(request.amount_pesewas)
        raise RequestError(
            f"Only {allowed} was approved. Make a new request for the"
            f" difference, and record {allowed} here."
        )
    first = timezone.localdate(request.approved_at)
    last = timezone.localdate(request.runs_out_at)
    if bought_on > timezone.localdate(now):
        raise RequestError("The day it was bought cannot be in the future.")
    if not first <= bought_on <= last:
        raise RequestError(
            f"This was approved for {first:%d/%m/%Y} to {last:%d/%m/%Y}."
            " Choose a day in between."
        )
    # Someone may be changing the budget at this moment.
    lock_room(request.department, request.needed_on, now)
    action = (
        "bought" if request.status == Status.APPROVED else "purchase corrected"
    )
    request.status = Status.BOUGHT
    request.spent_pesewas = pesewas
    request.bought_on = bought_on
    request.recorded_by = person
    request.review = Review.TO_CHECK
    request.save()
    record(
        request,
        person,
        action,
        {
            "spent_pesewas": pesewas,
            "bought_on": bought_on.isoformat(),
            "note": note,
        },
        now,
    )
    return request


def last_note(request):
    """What the person wrote when they last recorded the purchase."""
    entry = request.history.filter(
        action__in=["bought", "purchase corrected"]
    ).last()
    return entry.details["note"] if entry else ""


def file_facts(name, contents):
    return {
        "name": name,
        "kind": str(kind_of(contents)),
        "size": len(contents),
        "sha256": hashlib.sha256(contents).hexdigest(),
    }


def tidy_name(name):
    """Without control characters or a folder, and not too long."""
    name = name.replace("\\", "/").rpartition("/")[2]
    name = " ".join(
        "".join(c if c.isprintable() else " " for c in name).split()
    )
    stem, dot, ending = name.rpartition(".")
    if dot and len(ending) <= 5:
        return f"{stem[:100] or 'receipt'}.{ending}"
    return name[:100] or "receipt"


@transaction.atomic
def add_receipt(person, request, name, contents, at=None):
    now = at or timezone.now()
    request = _start_recording(person, request)
    if request.status != Status.BOUGHT:
        raise RequestError("Record the purchase first.")
    details = file_facts(tidy_name(name), contents)
    here = request.receipts.filter(file__isnull=False)
    same = here.filter(sha256=details["sha256"]).first()
    if same:
        return same  # The button was pressed twice.
    if request.review == Review.CHECKED:
        raise RequestError("Finance has already checked this purchase.")
    if len(contents) > LARGEST_FILE:
        raise RequestError("The file is larger than 2 MB.")
    if kind_of(contents) is None:
        raise RequestError("Choose a PDF, a JPEG photo or a PNG picture.")
    if here.count() >= MOST_FILES:
        raise RequestError(f"A purchase can have {MOST_FILES} files.")
    check_space(request.company_id, len(contents))
    receipt = Receipt.objects.create(
        request=request, added_by=person, created_at=now, **details
    )
    ReceiptFile.objects.create(receipt=receipt, contents=contents)
    request.review = Review.TO_CHECK
    request.save()
    record(
        request,
        person,
        "receipt added",
        details | {"receipt": receipt.pk},
        now,
    )
    return receipt


def check_space(company_id, more):
    """One company must not fill the database for everyone."""
    kept = Receipt.objects.filter(file__isnull=False)
    ours = kept.filter(request__company_id=company_id)
    for files, space in [(ours, COMPANY_SPACE), (kept, SITE_SPACE)]:
        used = files.aggregate(total=Sum("size"))["total"] or 0
        if used + more > space:
            raise RequestError(
                "There is no room for more files. Keep this receipt"
                " yourself, and tell finance."
            )


@transaction.atomic
def remove_receipt(person, request, receipt, at=None):
    """Take a wrong file away. The history still names it."""
    request = _start_recording(person, request)
    file = ReceiptFile.objects.filter(
        receipt=receipt, receipt__request=request
    )
    if not file.exists():
        return  # The button was pressed twice.
    if request.review == Review.CHECKED:
        raise RequestError("Finance has already checked this purchase.")
    file.delete()
    request.review = Review.TO_CHECK
    request.checked_by = None
    request.save()
    record(request, person, "receipt removed", {"receipt": receipt}, at)


@transaction.atomic
def check_purchase(person, request, version, why="", at=None):
    """Finance agrees, or sends it back with a reason.

    `version` says what the person was looking at, so nobody agrees to
    a purchase that was corrected a moment earlier.
    """
    request = _start(person, request)
    why = why.strip()
    if request.status != Status.BOUGHT or not may_check(person, request):
        raise RequestError("You cannot check this purchase.")
    wanted = Review.SENT_BACK if why else Review.CHECKED
    if version != version_of(request):
        raise RequestError("This purchase was changed. Look at it again.")
    if request.review == wanted == Review.CHECKED:
        return request  # The button was pressed twice.
    request.review = wanted
    request.checked_by = None if why else person
    request.save()
    entry = record(
        request,
        person,
        "purchase sent back" if why else "purchase checked",
        {"why": why} if why else {},
        at,
    )
    if why:
        news.tell_sent_back(request, entry, entry.created_at)
    return request


def version_of(request):
    """Changes whenever the purchase or its files do."""
    files = request.receipts.filter(file__isnull=False).values_list(
        "sha256", flat=True
    )
    parts = [
        request.spent_pesewas,
        request.bought_on,
        last_note(request),
        *files,
    ]
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:16]
