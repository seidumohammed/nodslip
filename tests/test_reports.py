"""Reports, compared with numbers worked out by hand."""

import csv
import io
from datetime import date, timedelta
from uuid import uuid4

import pytest
from django.urls import reverse
from django.utils import timezone

from people.models import Department
from spending import services
from spending.budgets import Quarter, room_for, set_budget
from spending.purchases import record_purchase
from spending.reports import HEADINGS, Period, in_words, report

from .conftest import (
    approve_all,
    make_company,
    sent,
    signed_in,
    soon,
    text_of,
)

pytestmark = pytest.mark.django_db


def buy(person, asked, spent, **changes):
    request = sent(person, amount_pesewas=asked, **changes)
    approve_all(request)
    return record_purchase(person, request, spent, timezone.localdate())


def period():
    return Period.read(Quarter.of(soon()).key)


@pytest.fixture
def busy(studio):
    """Spent 300 + 150 = 450, promised 200, waiting 90."""
    other = services.supplier_named(studio.company, "Harbour Sound")
    buy(studio.ama, 320_00, 300_00)
    buy(studio.esi, 150_00, 150_00, supplier=other, category="venue")
    approve_all(sent(studio.ama, amount_pesewas=200_00, title="Lamps"))
    sent(studio.esi, amount_pesewas=90_00, title="=1+1")
    buy(make_company("Bakery").ama, 100_00, 100_00)
    return studio


def test_the_totals(busy):
    found = report([busy.department], period())
    total = found.total
    assert (total.spent, total.promised, total.requests) == (450_00, 200_00, 4)
    assert total.budget == 1_000_000_00
    assert total.left == 1_000_000_00 - 650_00
    assert [(s.name, s.spent, s.share) for s in found.suppliers] == [
        ("Brightwell", 300_00, 100),
        ("Harbour Sound", 150_00, 50),
    ]
    assert [c.spent for c in found.categories] == [300_00, 150_00]


def test_the_report_agrees_with_the_budget(busy):
    line = report([busy.department], period()).departments[0]
    room = room_for(busy.department, soon())
    assert (line.budget, line.spent, line.promised, line.left) == (
        room.amount,
        room.spent,
        room.promised,
        room.left,
    )


def test_a_year_is_its_four_quarters(busy):
    year = Period(period().year)
    found = report([busy.department], year)
    assert len(found.quarters) == 4
    assert sum(q.spent for q in found.quarters) == found.total.spent
    assert sum(q.budget for q in found.quarters) == found.total.budget


def test_an_old_approval_promises_nothing(studio):
    request = sent(studio.ama)
    long_ago = timezone.now() - timedelta(days=61)
    services.decide(studio.manager, request, "approved", at=long_ago)
    assert report([studio.department], period()).total.promised == 0


def test_nothing_at_all(studio):
    found = report([studio.department], Period(2001))
    assert (found.total.spent, found.suppliers, found.waits) == (0, [], [])
    assert report([], period()).total.requests == 0


def test_how_long_answers_take(studio):
    start = timezone.now() - timedelta(days=5)
    for hours in [1, 5, 30]:
        request = services.send(
            studio.ama,
            services.save_draft(
                studio.ama,
                uuid4(),
                {
                    "title": "Rope",
                    "reason": "Needed.",
                    "supplier": services.supplier_named(
                        studio.company, "Brightwell"
                    ),
                    "category": "equipment",
                    "amount_pesewas": 10_00,
                    "needed_on": soon(),
                },
            ),
            at=start,
        )
        services.decide(
            studio.manager,
            request,
            "approved",
            at=start + timedelta(hours=hours),
        )
    [(role, answers, usual)] = report([studio.department], period()).waits
    assert (answers, usual) == (3, "5 hours")


def test_words_for_time():
    assert in_words(100) == "less than an hour"
    assert in_words(3600) == "1 hour"
    assert in_words(3 * 86400) == "3 days"


@pytest.mark.parametrize("text", ["", "x", "2027-5", "99999", "2027-1-1"])
def test_strange_periods(studio, text):
    client = signed_in(studio.finance)
    answer = client.get(reverse("reports"), {"period": text})
    assert answer.status_code == 404


def test_periods():
    assert Period.read("2027").after == date(2028, 1, 1)
    assert Period.read("2027-4").next == Period(2028, 1)
    assert Period(2027).previous == Period(2026)


# The page and the file


def rows(answer):
    text = answer.content.decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text)))


def test_the_file(busy):
    answer = signed_in(busy.finance).get(reverse("download"))
    assert answer.content.startswith(b"\xef\xbb\xbf")
    assert "attachment" in answer["Content-Disposition"]
    found = rows(answer)
    assert list(found[0]) == HEADINGS
    assert len(found) == 4  # And none from the other company.
    assert found[0]["Amount spent (GHS)"] == "300.00"
    assert found[0]["Finance check"] == "To check"
    assert found[3]["Title"] == "'=1+1"
    assert found[3]["Amount spent (GHS)"] == ""


def test_the_file_for_one_period(busy):
    client = signed_in(busy.finance)
    address = reverse("download")
    assert len(rows(client.get(address, {"period": period().key}))) == 4
    assert rows(client.get(address, {"period": "2001"})) == []


def test_who_gets_what(busy):
    office = Department.objects.create(company=busy.company, name="Office")
    set_budget(busy.director, office, Quarter.of(soon()), 5_000_00)
    now = {"period": period().key}

    def page(person):
        return text_of(signed_in(person).get(reverse("reports"), now))

    for person in [busy.finance, busy.director, busy.chief]:
        assert "Office" in page(person)
        assert "Download CSV" in page(person)
    assert "Office" not in page(busy.head)
    assert "Harbour Sound" in page(busy.head)
    assert "Harbour Sound" not in page(busy.ama)
    assert "Download CSV" not in page(busy.ama)
    for person, status in [
        (busy.head, 200),
        (busy.ama, 404),
        (busy.admin, 404),
    ]:
        answer = signed_in(person).get(reverse("download"))
        assert answer.status_code == status
