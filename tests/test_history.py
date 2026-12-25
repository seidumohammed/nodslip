"""Attack the history, and check that it is refused or noticed."""

from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.db import DatabaseError, connections, transaction

from history.access import ADD_ONLY, unprotected_tables
from history.models import ChainHead, Entry
from history.services import record
from rules.changing import change_rules
from rules.starting import starting_rules
from spending import services
from spending.models import SpendRequest
from spending.workdays import after_working_days

from .conftest import (
    BOTH,
    approve_all,
    bought,
    make_company,
    owner,
    sent,
)

pytestmark = pytest.mark.django_db(databases=BOTH, transaction=True)


@pytest.fixture
def busy(saved):
    """A company with five entries in its history."""
    studio = make_company()
    first = sent(studio.ama)
    services.decide(studio.manager, first, "approved", "Good idea.")
    second = sent(studio.esi)
    services.decide(studio.manager, second, "refused", "Too soon.")
    studio.last = sent(studio.ama)
    studio.first = first
    return studio


def check():
    out = StringIO()
    call_command("check_history", stdout=out)
    return out.getvalue()


def tamper(sql, *params):
    """What someone who owns the database could do."""
    with (
        transaction.atomic(using="owner"),
        connections["owner"].cursor() as cursor,
    ):
        for table in ADD_ONLY:
            cursor.execute(f"ALTER TABLE {table} DISABLE TRIGGER USER")
        cursor.execute(sql, params)
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        for table in ADD_ONLY:
            cursor.execute(f"ALTER TABLE {table} ENABLE TRIGGER USER")


def test_an_honest_history_passes(busy):
    assert "6 entries checked" in check()


@pytest.mark.parametrize("table", ADD_ONLY)
@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE {} SET id = id",
        "DELETE FROM {}",
        "TRUNCATE {} CASCADE",
    ],
)
def test_neither_database_user_can_change_it(busy, table, sql):
    question = services.ask(busy.manager, busy.last, "Why?")
    services.reply(busy.ama, busy.last, question.pk, "Because.")
    bought(busy.ama)
    with pytest.raises(DatabaseError, match="permission denied"):
        with connections["default"].cursor() as cursor:
            cursor.execute(sql.format(table))
    with pytest.raises(DatabaseError, match="cannot be changed"):
        owner(sql.format(table))


def test_the_website_cannot_switch_the_protection_off(busy):
    for sql in [
        "SET nodslip.allow_delete = 'on'; DELETE FROM history_entry",
        "ALTER TABLE history_entry DISABLE TRIGGER USER",
        "DROP TRIGGER history_permanent ON history_entry",
        "GRANT UPDATE ON history_entry TO CURRENT_USER",
    ]:
        with connections["default"].cursor() as cursor:
            try:
                cursor.execute(sql)
            except DatabaseError:
                pass  # Refused, or for GRANT, sometimes only ignored.
            cursor.execute("RESET nodslip.allow_delete")
    assert unprotected_tables() == []
    assert Entry.objects.count() == 6
    with pytest.raises(DatabaseError, match="permission denied"):
        with connections["default"].cursor() as cursor:
            cursor.execute("UPDATE history_entry SET action = 'x'")


def test_a_sent_request_cannot_be_deleted(busy):
    with pytest.raises(DatabaseError, match="cannot be changed"):
        with connections["default"].cursor() as cursor:
            cursor.execute("DELETE FROM spending_spendrequest")


@pytest.mark.parametrize(
    "change, message",
    [
        (
            "UPDATE history_entry SET details = jsonb_set(details,"
            " '{reason}', '\"Fine.\"') WHERE position = 3",
            "Entry 3 was changed",
        ),
        (
            "UPDATE history_entry SET created_at = created_at"
            " - interval '1 day' WHERE position = 4",
            "Entry 4 was changed",
        ),
        (
            "UPDATE history_entry SET actor_id = (SELECT max(id) FROM"
            " people_person) WHERE position = 5",
            "Entry 5 was changed",
        ),
        ("DELETE FROM history_entry WHERE position = 3", "Entry 3 is missing"),
        ("DELETE FROM history_entry WHERE position = 6", "should end at"),
        (
            "UPDATE history_entry SET position = 11 - position"
            " WHERE position IN (5, 6)",
            "Entry 5 does not follow",
        ),
    ],
)
def test_damage_by_the_owner_is_noticed(busy, change, message):
    if "11 - position" in change:
        # Move them out of the way first, because positions are unique.
        tamper(
            "UPDATE history_entry SET position = position + 100"
            " WHERE position IN (5, 6)"
        )
        change = (
            "UPDATE history_entry SET position = 111 - position"
            " WHERE position > 100"
        )
    tamper(change)
    with pytest.raises(CommandError, match=message):
        check()


def test_a_request_changed_behind_the_history_is_noticed(busy):
    SpendRequest.objects.filter(pk=busy.first.pk).update(amount_pesewas=1_00)
    with pytest.raises(CommandError, match="NS-0001 .*: amount_pesewas"):
        check()


def test_a_removed_decision_is_noticed(busy):
    tamper(
        "DELETE FROM spending_decision WHERE request_id = %s", busy.first.pk
    )
    with pytest.raises(CommandError, match="NS-0001 has decisions"):
        check()


def test_a_changed_route_is_noticed(busy):
    tamper(
        "UPDATE spending_step SET role = 'it_lead' WHERE request_id = %s",
        busy.first.pk,
    )
    with pytest.raises(CommandError, match="NS-0001 has steps"):
        check()


def test_a_changed_question_is_noticed(busy):
    services.ask(busy.manager, busy.last, "Why?")
    tamper("UPDATE spending_question SET text = 'Fine.'")
    with pytest.raises(CommandError, match="NS-0003 has questions"):
        check()


def test_a_changed_receipt_is_noticed(busy):
    bought(busy.ama)
    changed = "UPDATE spending_receiptfile SET contents = 'x'"
    with pytest.raises(DatabaseError, match="permission denied"):
        with connections["default"].cursor() as cursor:
            cursor.execute(changed)
    with pytest.raises(DatabaseError, match="cannot be changed"):
        owner(changed)
    tamper(
        "ALTER TABLE spending_receiptfile DISABLE TRIGGER USER;"
        f"{changed};"
        "ALTER TABLE spending_receiptfile ENABLE TRIGGER USER"
    )
    with pytest.raises(CommandError, match="NS-0004 has receipts"):
        check()


def test_a_changed_purchase_is_noticed(busy):
    request = bought(busy.ama)
    SpendRequest.objects.filter(pk=request.pk).update(spent_pesewas=1_00)
    with pytest.raises(CommandError, match="NS-0004 .*: spent_pesewas"):
        check()


def test_hiding_who_answered_for_whom_is_noticed(busy):
    late = after_working_days(busy.last.sent_at, 3)
    services.decide(busy.head, busy.last, "approved", at=late)
    assert "7 entries checked" in check()
    tamper(
        "UPDATE spending_decision SET capacity = 'holder',"
        " on_behalf_of_id = NULL WHERE request_id = %s",
        busy.last.pk,
    )
    with pytest.raises(CommandError, match="NS-0003 has decisions"):
        check()


def test_a_long_route_can_be_rebuilt_from_history(busy):
    approve_all(sent(busy.ama, amount_pesewas=30_000_00))
    busy.ama.manager = busy.head
    busy.ama.save()
    approve_all(sent(busy.ama, amount_pesewas=30_000_00))
    assert "The history is intact" in check()


def test_history_needs_a_transaction(busy):
    with pytest.raises(RuntimeError, match="together"):
        record(busy.first, busy.ama, "sent")


def test_lost_protection_is_noticed(busy):
    user = connections["default"].settings_dict["USER"]
    owner(f"GRANT UPDATE ON history_entry TO {user}")
    try:
        with pytest.raises(CommandError, match="can change history_entry"):
            check()
    finally:
        owner(f"REVOKE UPDATE ON history_entry FROM {user}")


def test_companies_have_separate_histories(busy):
    rival = make_company("Rival")
    sent(rival.ama)
    assert ChainHead.objects.get(company=rival.company).position == 2
    assert "8 entries checked" in check()


def test_rules_changed_behind_the_history_are_noticed(busy):
    change_rules(busy.admin, 1, starting_rules(small=1_00), None, "Test.")
    assert "7 entries checked" in check()
    tamper("UPDATE rules_ruleset SET two_people_above = 1 WHERE version = 2")
    with pytest.raises(CommandError, match="Version 2 of the rules does not"):
        check()
