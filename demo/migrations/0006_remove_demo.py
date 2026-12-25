from django.db import migrations

# Deletes every copy that visitors used, and then what made copies
# possible. Only marked companies are touched, and the database never
# let a company with people be marked.
#
# The old version of the site still runs during an update. The lock on
# the table stops it from starting copies, and the lock on each company
# waits for a copy that is being filled. If they get in each other's
# way, everything is undone, and starting again is safe.
REMOVE = """
LOCK TABLE demo_demo IN ACCESS EXCLUSIVE MODE;

DO $$
DECLARE
    old bigint;
BEGIN
    FOR old IN SELECT company_id FROM demo_demo LOOP
        PERFORM 1 FROM people_company WHERE id = old FOR UPDATE;
        PERFORM remove_company(old);
    END LOOP;
END $$;

-- Check the foreign keys now. A table cannot be dropped before that.
SET CONSTRAINTS ALL IMMEDIATE;

DROP FUNCTION remove_ended_demos();
DROP FUNCTION take_ready_demo();
DROP TRIGGER demo_starts_empty ON demo_demo;
DROP FUNCTION demo_starts_empty();

-- As before, without the table that goes away. A new table that
-- belongs to a company must be added in a later version of this.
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
    DELETE FROM people_company WHERE id = target;
    PERFORM set_config('nodslip.allow_delete', 'off', true);
END $$;
"""


class Migration(migrations.Migration):
    dependencies = [("demo", "0005_closed_companies")]

    operations = [
        migrations.RunSQL(REMOVE),  # Deleted copies cannot come back.
        migrations.DeleteModel("Demo"),
    ]
