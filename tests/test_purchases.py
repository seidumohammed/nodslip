"""What was bought, its receipts and the check by finance."""

import hashlib
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from history.models import Entry
from spending import purchases, services
from spending.audit import problems
from spending.budgets import BudgetError, Quarter, room_for, set_budget
from spending.models import Receipt, ReceiptFile, SpendRequest
from spending.purchases import (
    add_receipt,
    check_purchase,
    record_purchase,
    remove_receipt,
    version_of,
)
from spending.services import RequestError

from .conftest import approve_all, make_company, sent, signed_in, text_of

pytestmark = pytest.mark.django_db
PNG = b"\x89PNG\r\n\x1a\n" + b"picture"
PDF = b"%PDF-1.7 paper"
Status = SpendRequest.Status
Review = SpendRequest.Review


def today():
    return timezone.localdate()


def approved(person, **changes):
    request = sent(person, **changes)
    approve_all(request)
    request.refresh_from_db()
    return request


def bought(person, pesewas=400_00, **changes):
    return record_purchase(
        person, approved(person, **changes), pesewas, today()
    )


@pytest.fixture
def ok(studio):
    return approved(studio.ama)


def test_a_purchase_gives_back_what_was_not_spent(studio, ok):
    def room():
        return room_for(studio.department, ok.needed_on)

    before = room()
    assert (before.promised, before.spent) == (420_00, 0)
    record_purchase(studio.ama, ok, 400_00, today())
    after = room()
    assert (after.promised, after.spent) == (0, 400_00)
    assert after.left == before.left + 20_00
    assert problems(studio.company) == []


def test_pressing_twice_records_once(studio, ok):
    for _ in range(2):
        record_purchase(studio.ama, ok, 400_00, today())
    assert Entry.objects.filter(action="bought").count() == 1


@pytest.mark.parametrize(
    "pesewas, days, message",
    [
        (420_01, 0, "difference"),
        (0, 0, "more than zero"),
        (400_00, 1, "in the future"),
        (400_00, -1, "in between"),
    ],
)
def test_the_approval_sets_the_limits(studio, ok, pesewas, days, message):
    with pytest.raises(RequestError, match=message):
        record_purchase(
            studio.ama, ok, pesewas, today() + timedelta(days=days)
        )
    ok.refresh_from_db()
    assert ok.status == Status.APPROVED


def test_only_an_approved_request_can_be_bought(studio):
    waiting = sent(studio.ama)
    with pytest.raises(RequestError, match="not approved"):
        record_purchase(studio.ama, waiting, 1_00, today())


def test_something_bought_in_time_may_be_recorded_late(studio):
    long_ago = timezone.now() - timedelta(days=70)
    request = sent(studio.ama)
    services.decide(studio.manager, request, "approved", at=long_ago)
    request.refresh_from_db()
    assert request.expired
    last = timezone.localdate(request.runs_out_at)
    with pytest.raises(RequestError, match="in between"):
        record_purchase(studio.ama, request, 1_00, last + timedelta(days=1))
    saved = record_purchase(studio.ama, request, 1_00, last)
    assert saved.status == Status.BOUGHT


def test_only_the_person_asking_records_it(studio, ok):
    for person in [studio.manager, studio.finance, studio.esi]:
        with pytest.raises(RequestError, match="Only the person asking"):
            record_purchase(person, ok, 1_00, today())
    studio.ama.is_active = False
    studio.ama.save()
    with pytest.raises(RequestError, match="Only the person asking"):
        record_purchase(studio.esi, ok, 1_00, today())
    record_purchase(studio.finance, ok, 1_00, today())
    ok.refresh_from_db()
    with pytest.raises(RequestError, match="cannot check"):
        check_purchase(studio.finance, ok, version_of(ok))
    check_purchase(studio.director, ok, version_of(ok))


def test_finance_checks_and_then_it_is_fixed(studio):
    request = bought(studio.ama)
    check_purchase(studio.finance, request, version_of(request))
    request.refresh_from_db()
    assert (request.review, request.checked_by) == (
        Review.CHECKED,
        studio.finance,
    )
    with pytest.raises(RequestError, match="already checked"):
        record_purchase(studio.ama, request, 300_00, today())
    with pytest.raises(RequestError, match="already checked"):
        add_receipt(studio.ama, request, "a.png", PNG)
    assert problems(studio.company) == []


def test_nobody_checks_their_own(studio):
    request = bought(studio.finance)
    with pytest.raises(RequestError, match="cannot check"):
        check_purchase(studio.finance, request, version_of(request))
    with pytest.raises(IntegrityError, match="nobody_checks_their_own"):
        with transaction.atomic():
            SpendRequest.objects.filter(pk=request.pk).update(
                review="checked", checked_by=studio.finance
            )


def test_others_cannot_check(studio):
    request = bought(studio.ama)
    elsewhere = make_company("Bakery")
    for person in [studio.manager, studio.admin, elsewhere.finance]:
        with pytest.raises(RequestError, match="cannot check"):
            check_purchase(person, request, version_of(request))


def test_a_change_after_the_page_was_opened_stops_the_check(studio):
    request = bought(studio.ama)
    seen = version_of(request)
    add_receipt(studio.ama, request, "a.png", PNG)
    with pytest.raises(RequestError, match="was changed"):
        check_purchase(studio.finance, request, seen)


def test_sending_back_and_correcting(studio):
    request = bought(studio.ama)
    check_purchase(
        studio.finance, request, version_of(request), "Where is the receipt?"
    )
    request.refresh_from_db()
    assert request.review == Review.SENT_BACK
    with pytest.raises(RequestError, match="write a note"):
        record_purchase(studio.ama, request, 400_00, today())
    record_purchase(studio.ama, request, 400_00, today(), "The shop shut.")
    request.refresh_from_db()
    assert request.review == Review.TO_CHECK
    assert problems(studio.company) == []


def test_the_database_refuses_spending_above_the_approval(studio):
    request = bought(studio.ama)
    with pytest.raises(IntegrityError, match="bought_within"):
        with transaction.atomic():
            SpendRequest.objects.filter(pk=request.pk).update(
                spent_pesewas=500_00
            )


def test_giving_up_an_approved_request_frees_the_money(studio, ok):
    services.withdraw(studio.ama, ok)
    room = room_for(studio.department, ok.needed_on)
    assert (room.promised, room.spent) == (0, 0)
    assert problems(studio.company) == []
    with pytest.raises(RequestError, match="not approved"):
        record_purchase(studio.ama, ok, 1_00, today())


def test_a_bought_request_cannot_be_withdrawn(studio):
    with pytest.raises(RequestError, match="no longer waiting"):
        services.withdraw(studio.ama, bought(studio.ama))


def test_a_budget_cannot_go_below_what_was_spent(studio):
    request = bought(studio.ama)
    with pytest.raises(BudgetError, match="already spent"):
        set_budget(
            studio.director,
            studio.department,
            Quarter.of(request.needed_on),
            399_00,
            "Less.",
        )


# Receipts


def test_a_receipt_is_kept_with_its_fingerprint(studio):
    request = bought(studio.ama)
    for _ in range(2):  # Two presses.
        add_receipt(studio.ama, request, "C:\\x\\till\n slip.PNG", PNG)
    receipt = Receipt.objects.get()
    assert receipt.name == "till slip.PNG"
    assert receipt.kind == "image/png"
    assert receipt.sha256 == hashlib.sha256(PNG).hexdigest()
    assert bytes(receipt.file.contents) == PNG
    assert problems(studio.company) == []


@pytest.mark.parametrize(
    "contents, message",
    [
        (b"<html><script>", "Choose a PDF"),
        (b"", "Choose a PDF"),
        (b"%PDF-" + b"x" * (2 * 1024 * 1024), "larger than 2 MB"),
    ],
)
def test_other_files_are_refused(studio, contents, message):
    request = bought(studio.ama)
    with pytest.raises(RequestError, match=message):
        add_receipt(studio.ama, request, "receipt.pdf", contents)
    assert not Receipt.objects.exists()


def test_a_purchase_has_a_few_files_only(studio):
    request = bought(studio.ama)
    for number in range(purchases.MOST_FILES):
        add_receipt(studio.ama, request, "a.png", PNG + bytes([number]))
    with pytest.raises(RequestError, match="can have 5 files"):
        add_receipt(studio.ama, request, "a.png", PNG + b"more")


@pytest.mark.parametrize("limit", ["COMPANY_SPACE", "SITE_SPACE"])
def test_the_space_for_files_ends(studio, monkeypatch, limit):
    request = bought(studio.ama)
    monkeypatch.setattr(purchases, limit, len(PNG) + 5)
    add_receipt(studio.ama, request, "a.png", PNG)
    with pytest.raises(RequestError, match="no room"):
        add_receipt(studio.ama, request, "b.png", PNG + b"b")


def test_a_wrong_file_goes_but_its_record_stays(studio):
    request = bought(studio.ama)
    receipt = add_receipt(studio.ama, request, "a.png", PNG)
    with pytest.raises(RequestError, match="Only the person"):
        remove_receipt(studio.finance, request, receipt.pk)
    for _ in range(2):
        remove_receipt(studio.ama, request, receipt.pk)
    assert not ReceiptFile.objects.exists()
    assert Receipt.objects.count() == 1
    assert Entry.objects.filter(action="receipt removed").count() == 1
    assert problems(studio.company) == []


# Pages


def post(person, name, *args, **data):
    return signed_in(person).post(reverse(name, args=args), data)


def upload(contents=PNG, name="slip.png"):
    return SimpleUploadedFile(name, contents, "text/html")


def test_recording_on_the_page_with_a_receipt(studio, ok):
    data = {"spent_pesewas": "400", "bought_on": today().isoformat()}
    bad = post(
        studio.ama, "purchase", ok.pk, **data, receipt=upload(b"nothing")
    )
    assert bad.status_code == 422
    assert "Choose a PDF" in text_of(bad)
    ok.refresh_from_db()
    assert ok.status == Status.APPROVED  # Both or neither.
    assert (
        post(
            studio.ama, "purchase", ok.pk, **data, receipt=upload()
        ).status_code
        == 302
    )
    page = text_of(signed_in(studio.ama).get(reverse("request", args=[ok.pk])))
    assert "slip.png" in page
    assert "GH₵\N{NO-BREAK SPACE}20.00 went back to the budget" in page


def test_a_large_upload_is_refused_without_being_kept(studio):
    request = bought(studio.ama)
    big = upload(b"%PDF-" + b"x" * (3 * 1024 * 1024), "big.pdf")
    answer = post(studio.ama, "add-receipt", request.pk, receipt=big)
    assert answer.status_code == 422
    assert "larger than 2 MB" in text_of(answer)


def test_who_can_open_a_receipt(studio):
    request = bought(studio.ama)
    receipt = add_receipt(studio.ama, request, "a.png", PNG)
    address = reverse("receipt", args=[request.pk, receipt.pk])
    elsewhere = make_company("Bakery")
    for person, status in [
        (studio.ama, 200),
        (studio.manager, 200),
        (studio.finance, 200),
        (studio.esi, 404),
        (elsewhere.finance, 404),
    ]:
        assert signed_in(person).get(address).status_code == status
    other = bought(studio.esi)
    swapped = reverse("receipt", args=[other.pk, receipt.pk])
    assert signed_in(studio.esi).get(swapped).status_code == 404


def test_a_receipt_cannot_act_as_a_page(studio):
    request = bought(studio.ama)
    picture = add_receipt(studio.ama, request, "a.png", PNG)
    paper = add_receipt(studio.ama, request, "b.html", PDF)
    client = signed_in(studio.ama)
    answer = client.get(reverse("receipt", args=[request.pk, picture.pk]))
    assert b"".join(answer.streaming_content) == PNG
    assert answer["Content-Type"] == "image/png"
    assert answer["X-Content-Type-Options"] == "nosniff"
    assert "sandbox" in answer["Content-Security-Policy"]
    assert "default-src 'none'" in answer["Content-Security-Policy"]
    assert "no-store" in answer["Cache-Control"]
    answer = client.get(reverse("receipt", args=[request.pk, paper.pk]))
    assert answer["Content-Disposition"].startswith("attachment")


def test_finance_follows_up_on_one_page(studio):
    request = bought(studio.ama)
    own = bought(studio.finance, title="My own chair")
    page = text_of(signed_in(studio.finance).get(reverse("purchases")))
    assert "Cable covers" in page
    assert "No receipt" in page
    assert own.title not in page
    assert (
        signed_in(studio.manager).get(reverse("purchases")).status_code == 404
    )
    detail = signed_in(studio.finance).get(
        reverse("request", args=[request.pk])
    )
    version = detail.context["version"]
    empty = post(
        studio.finance, "check", request.pk, version=version, back="1"
    )
    assert "Say what is missing" in text_of(empty)
    mixed = post(
        studio.finance,
        "check",
        request.pk,
        version=version,
        agree="1",
        why="Hm",
    )
    assert "You wrote a reason" in text_of(mixed)
    post(
        studio.finance,
        "check",
        request.pk,
        version=version,
        back="1",
        why="No receipt",
    )
    mine = text_of(signed_in(studio.ama).get(reverse("requests")))
    assert "Finance sent this purchase back" in mine
    for show in ["", "back", "open", "done"]:
        found = signed_in(studio.finance).get(
            reverse("purchases"), {"show": show}
        )
        assert found.status_code == 200
