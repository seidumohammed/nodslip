from django.db import migrations

# The same function as before, and it also removes invitations.
WITH_INVITATIONS = """
CREATE OR REPLACE FUNCTION remove_company(target bigint)
RETURNS void LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM set_config('nodslip.allow_delete', 'on', true);
    DELETE FROM history_chainhead WHERE company_id = target;
    DELETE FROM history_entry WHERE company_id = target;
    DELETE FROM spending_decision d USING spending_spendrequest r
        WHERE r.id = d.request_id AND r.company_id = target;
    DELETE FROM spending_answer a
        USING spending_question q, spending_spendrequest r
        WHERE q.id = a.question_id AND r.id = q.request_id
            AND r.company_id = target;
    DELETE FROM spending_question q USING spending_spendrequest r
        WHERE r.id = q.request_id AND r.company_id = target;
    DELETE FROM spending_step s USING spending_spendrequest r
        WHERE r.id = s.request_id AND r.company_id = target;
    DELETE FROM spending_spendrequest WHERE company_id = target;
    DELETE FROM spending_supplier WHERE company_id = target;
    DELETE FROM spending_budget WHERE company_id = target;
    DELETE FROM rules_ruleset WHERE company_id = target;
    DELETE FROM people_roleholder WHERE company_id = target;
    DELETE FROM people_deputy WHERE company_id = target;
    DELETE FROM people_invitation WHERE company_id = target;
    DELETE FROM people_person WHERE company_id = target;
    DELETE FROM people_department WHERE company_id = target;
    DELETE FROM demo_demo WHERE company_id = target;
    DELETE FROM people_company WHERE id = target;
    PERFORM set_config('nodslip.allow_delete', 'off', true);
END $$;
"""

BEFORE = """
CREATE OR REPLACE FUNCTION remove_company(target bigint)
RETURNS void LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM set_config('nodslip.allow_delete', 'on', true);
    DELETE FROM history_chainhead WHERE company_id = target;
    DELETE FROM history_entry WHERE company_id = target;
    DELETE FROM spending_decision d USING spending_spendrequest r
        WHERE r.id = d.request_id AND r.company_id = target;
    DELETE FROM spending_answer a
        USING spending_question q, spending_spendrequest r
        WHERE q.id = a.question_id AND r.id = q.request_id
            AND r.company_id = target;
    DELETE FROM spending_question q USING spending_spendrequest r
        WHERE r.id = q.request_id AND r.company_id = target;
    DELETE FROM spending_step s USING spending_spendrequest r
        WHERE r.id = s.request_id AND r.company_id = target;
    DELETE FROM spending_spendrequest WHERE company_id = target;
    DELETE FROM spending_supplier WHERE company_id = target;
    DELETE FROM spending_budget WHERE company_id = target;
    DELETE FROM rules_ruleset WHERE company_id = target;
    DELETE FROM people_roleholder WHERE company_id = target;
    DELETE FROM people_deputy WHERE company_id = target;
    DELETE FROM people_person WHERE company_id = target;
    DELETE FROM people_department WHERE company_id = target;
    DELETE FROM demo_demo WHERE company_id = target;
    DELETE FROM people_company WHERE id = target;
    PERFORM set_config('nodslip.allow_delete', 'off', true);
END $$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("demo", "0003_ready_copies"),
        ("people", "0004_invitation"),
    ]

    operations = [migrations.RunSQL(WITH_INVITATIONS, BEFORE)]
