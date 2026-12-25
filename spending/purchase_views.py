"""Recording a purchase, its receipts, and the check by finance."""

from io import BytesIO

from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.csp import CSP
from django.views.decorators.cache import never_cache
from django.views.decorators.csp import csp_override
from django.views.decorators.http import require_GET, require_POST

from . import purchases
from .budgets import holding
from .context import to_check
from .forms import CheckForm, PurchaseForm, ReceiptForm
from .models import Receipt, ReceiptFile, SpendRequest
from .money import cedis
from .services import RequestError
from .views import find, show_request

Status = SpendRequest.Status
Review = SpendRequest.Review
PER_PAGE = 100


@require_POST
def record(request, key):
    """The purchase and its first receipt, or neither of them."""
    found = find(request.user, key)
    form = PurchaseForm(
        request.POST,
        request.FILES,
        correcting=found.status == Status.BOUGHT,
    )
    if form.is_valid():
        typed = form.cleaned_data
        try:
            with transaction.atomic():
                saved = purchases.record_purchase(
                    request.user,
                    found,
                    typed["spent_pesewas"],
                    typed["bought_on"],
                    typed["note"],
                )
                if typed.get("receipt"):
                    add_file(request.user, saved, typed["receipt"])
        except RequestError as error:
            form.add_error(None, str(error))
        else:
            messages.success(
                request,
                f"Recorded: {cedis(saved.spent_pesewas)} for"
                f" {saved.reference}.",
            )
            return redirect("request", key=key)
    return show_request(request, found, status=422, purchase_form=form)


def add_file(person, found, file):
    # Too large to be kept, so there is nothing to read.
    if file.size > purchases.LARGEST_FILE:
        raise RequestError("The file is larger than 2 MB.")
    return purchases.add_receipt(person, found, file.name, file.read())


@require_POST
def add_receipt(request, key):
    found = find(request.user, key)
    form = ReceiptForm(request.POST, request.FILES)
    if form.is_valid():
        try:
            add_file(request.user, found, form.cleaned_data["receipt"])
        except RequestError as error:
            form.add_error("receipt", str(error))
        else:
            messages.success(request, "The receipt was added.")
            return redirect("request", key=key)
    return show_request(request, found, status=422, receipt_form=form)


@require_POST
def remove_receipt(request, key, receipt):
    found = find(request.user, key)
    try:
        purchases.remove_receipt(request.user, found, receipt)
    except RequestError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "The file was removed.")
    return redirect("request", key=key)


@require_GET
@never_cache
@csp_override({"default-src": [CSP.NONE], "sandbox": True})
def receipt(request, key, receipt):
    """The file, for people who may see the request.

    Pictures open in the browser and anything else is downloaded. The
    type is the one found inside the file, never what the sender said.
    """
    found = find(request.user, key)
    file = get_object_or_404(
        ReceiptFile.objects.select_related("receipt"),
        receipt_id=receipt,
        receipt__request=found,
    )
    return FileResponse(
        BytesIO(bytes(file.contents)),
        content_type=file.receipt.kind,
        as_attachment=file.receipt.kind == Receipt.Kind.PDF,
        filename=file.receipt.name,
    )


@require_POST
def check(request, key):
    found = find(request.user, key)
    form = CheckForm(request.POST)
    problem = ""
    why = request.POST.get("why", "").strip()
    sending_back = "back" in request.POST
    if not form.is_valid():
        problem = next(iter(form.errors.values()))[0]
    elif sending_back and not why:
        problem = "Say what is missing, so they know what to do."
    elif why and not sending_back:
        problem = "You wrote a reason. Send it back, or clear the reason."
    if not problem:
        try:
            purchases.check_purchase(
                request.user,
                found,
                form.cleaned_data["version"],
                form.cleaned_data["why"],
            )
        except RequestError as error:
            problem = str(error)
    if problem:
        return show_request(
            request,
            find(request.user, key),
            status=422,
            check_error=problem,
            why=why,
        )
    done = "was sent back" if sending_back else "is checked"
    messages.success(request, f"{found.reference} {done}.")
    return redirect("purchases")


@require_GET
def purchases_list(request):
    """What finance follows up: checks, and money not used yet."""
    if not purchases.checks_purchases(request.user):
        raise Http404
    ours = SpendRequest.objects.filter(company_id=request.user.company_id)
    kinds = [
        ("", "To check", to_check(request.user)),
        ("back", "Sent back", ours.filter(review=Review.SENT_BACK)),
        ("open", "Not bought yet", ours.filter(holding())),
        ("done", "Checked", ours.filter(review=Review.CHECKED)),
    ]
    wanted = request.GET.get("show", "")
    shown = {value: found for value, _, found in kinds}.get(wanted)
    if shown is None:
        raise Http404
    order = "approved_at" if wanted == "open" else "bought_on"
    return render(
        request,
        "spending/purchases.html",
        {
            "tabs": [(v, label, found.count()) for v, label, found in kinds],
            "wanted": wanted,
            "purchases": shown.select_related("requester", "supplier")
            .annotate(
                files=Count("receipts", filter=Q(receipts__file__isnull=False))
            )
            .order_by("-bought_on" if wanted == "done" else order)[:PER_PAGE],
        },
    )
