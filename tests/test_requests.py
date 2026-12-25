"""The life of a request, and who may do what to it."""

from datetime import timedelta
from uuid import uuid4

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from history.models import Entry
from spending import services
from spending.models import Decision, SpendRequest, Supplier
from spending.services import RequestError

from .conftest import BOTH, contents, draft, make_company, sent

pytestmark = pytest.mark.django_db(databases=BOTH)


def test_a_request_is_sent_and_approved(studio):
    request = sent(studio.ama)
    assert (request.status, request.reference) == ("waiting", "NS-0001")
    request = services.decide(studio.manager, request, "approved")
    assert request.status == "approved"
    assert [e.action for e in request.history.all()] == ["sent", "approved"]


def test_numbers_start_at_sending_and_have_no_gaps(studio):
    draft(studio.ama)
    assert sent(studio.esi).number == 1
    with pytest.raises(RequestError):
        services.send(studio.ama, draft(studio.ama, reason=""))
    assert sent(studio.ama).number == 2


def test_each_company_has_its_own_numbers(studio):
    sent(studio.ama)
    assert sent(make_company("Rival").ama).number == 1


@pytest.mark.parametrize(
    "missing",
    ["reason", "supplier", "category", "amount_pesewas", "needed_on"],
)
def test_nothing_is_sent_half_filled(studio, missing):
    empty = "" if missing in ("reason", "category") else None
    request = draft(studio.ama, **{missing: empty})
    with pytest.raises(RequestError, match="every field"):
        services.send(studio.ama, request)


def test_a_date_in_the_past_cannot_be_sent(studio):
    yesterday = timezone.localdate() - timedelta(days=1)
    with pytest.raises(RequestError, match="has passed"):
        services.send(studio.ama, draft(studio.ama, needed_on=yesterday))


def test_a_manager_who_left_cannot_be_asked_or_decide(studio):
    request = sent(studio.ama)
    studio.manager.is_active = False
    studio.manager.save()
    with pytest.raises(RequestError, match="not waiting for you"):
        services.decide(studio.manager, request, "approved")
    with pytest.raises(RequestError, match="Nobody can answer as manager"):
        sent(studio.esi)


def test_a_new_manager_takes_over_waiting_requests(studio):
    request = sent(studio.ama)
    studio.ama.manager = studio.other
    studio.ama.save()
    with pytest.raises(RequestError, match="not waiting for you"):
        services.decide(studio.manager, request, "approved")
    services.decide(studio.other, request, "approved")


@pytest.mark.parametrize("who", ["chief", "esi", "other"])
def test_only_the_manager_decides(studio, who):
    with pytest.raises(RequestError, match="not waiting for you"):
        services.decide(getattr(studio, who), sent(studio.ama), "approved")


def test_nobody_decides_their_own(studio):
    with pytest.raises(RequestError, match="your own"):
        services.decide(studio.ama, sent(studio.ama), "approved")


def test_a_refusal_needs_a_reason(studio):
    request = sent(studio.ama)
    with pytest.raises(RequestError, match="reason"):
        services.decide(studio.manager, request, "refused", "  ")
    services.decide(studio.manager, request, "refused", "Too soon.")


def test_pressing_a_button_twice_does_it_once(studio):
    request = draft(studio.ama)
    services.send(studio.ama, request)
    services.send(studio.ama, request)
    services.decide(studio.manager, request, "approved")
    services.decide(studio.manager, request, "approved")
    assert request.history.count() == 2


def test_a_decision_cannot_be_reversed(studio):
    request = sent(studio.ama)
    services.decide(studio.manager, request, "approved")
    with pytest.raises(RequestError, match="already answered"):
        services.decide(studio.manager, request, "refused", "Oops.")


def test_the_decision_is_for_the_revision_that_was_read(studio):
    request = sent(studio.ama)
    SpendRequest.objects.filter(pk=request.pk).update(revision=2)
    with pytest.raises(RequestError, match="changed after"):
        services.decide(studio.manager, request, "approved", revision=1)


def test_withdrawing(studio):
    request = sent(studio.ama)
    with pytest.raises(RequestError):
        services.withdraw(studio.manager, request)
    services.withdraw(studio.ama, request)
    services.withdraw(studio.ama, request)
    with pytest.raises(RequestError, match="no longer waiting"):
        services.decide(studio.manager, request, "approved")
    assert request.history.count() == 2


def test_a_sent_request_cannot_be_edited_or_deleted(studio):
    request = sent(studio.ama)
    with pytest.raises(RequestError, match="already sent"):
        services.save_draft(studio.ama, request.pk, contents(studio.ama))
    with pytest.raises(RequestError):
        services.delete_draft(studio.ama, request)


def test_nobody_can_write_in_someone_elses_draft(studio):
    request = draft(studio.ama)
    with pytest.raises(RequestError):
        services.save_draft(studio.esi, request.pk, contents(studio.esi))
    with pytest.raises(RequestError):
        services.delete_draft(studio.esi, request)
    with pytest.raises(RequestError):
        services.send(studio.esi, request)


def test_suppliers_are_matched_whatever_the_capitals(studio):
    first = services.supplier_named(studio.company, "Oakline Hire")
    again = services.supplier_named(studio.company, " oakline  HIRE ")
    assert first == again
    assert Supplier.objects.count() == 1


def test_a_failed_history_undoes_the_change(studio, monkeypatch):
    request = draft(studio.ama)

    def fail(*args, **kwargs):
        raise RuntimeError

    monkeypatch.setattr(services, "record", fail)
    with pytest.raises(RuntimeError), transaction.atomic():
        services.send(studio.ama, request)
    request.refresh_from_db()
    assert request.status == "draft"
    studio.company.refresh_from_db()
    assert studio.company.last_request_number == 0
    assert not Entry.objects.filter(request__isnull=False).exists()


def test_the_database_refuses_a_self_approval(studio):
    """Even when code forgets the check, or lies about the requester."""
    request = sent(studio.ama)
    row = {
        "request": request,
        "step": request.steps.get(),
        "decided_by": studio.ama,
        "revision": 1,
        "outcome": "approved",
        "created_at": timezone.now(),
    }
    with pytest.raises(IntegrityError, match="nobody_decides_their_own"):
        with transaction.atomic():
            Decision.objects.create(requester=studio.ama, **row)
    with pytest.raises(IntegrityError, match="decision_names_the_requester"):
        with transaction.atomic():
            Decision.objects.create(requester=studio.esi, **row)


def test_the_database_refuses_a_half_empty_request(studio):
    request = sent(studio.ama)
    with pytest.raises(IntegrityError, match="sent_request_is_complete"):
        with transaction.atomic():
            SpendRequest.objects.filter(pk=request.pk).update(reason="")


def test_a_wrong_key_does_not_create_a_second_draft(studio):
    key = uuid4()
    for title in ["First", "Second"]:
        services.save_draft(studio.ama, key, contents(studio.ama, title=title))
    assert [r.title for r in SpendRequest.objects.all()] == ["Second"]
