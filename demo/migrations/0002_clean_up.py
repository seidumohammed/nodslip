from django.db import migrations

# Deleting history needs the owner's rights. SECURITY DEFINER runs a
# function with the rights of the user who made it, so the website can
# call remove_ended_demos() without being able to delete anything
# itself. It takes no arguments: the database decides what has ended.
#
# This works only because a demo is marked while its company is still
# empty, and the mark can never be added to a company with people.
#
# A new table that belongs to a company must be added here. Until then
# removing a company fails, because of the foreign keys.
RULES = """
CREATE FUNCTION demo_starts_empty()
RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM people_person WHERE company_id = NEW.company_id
    ) OR EXISTS (
        SELECT 1 FROM history_entry WHERE company_id = NEW.company_id
    ) THEN
        RAISE EXCEPTION 'Only an empty company can become a demo.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER demo_starts_empty
    BEFORE INSERT OR UPDATE ON demo_demo
    FOR EACH ROW EXECUTE FUNCTION demo_starts_empty();

CREATE FUNCTION remove_company(target bigint)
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

-- Waits five minutes after a demo ends, so a page that is still being
-- made can finish. A copy without people was never finished.
CREATE FUNCTION remove_ended_demos()
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    ended bigint;
    removed integer := 0;
BEGIN
    FOR ended IN
        SELECT d.company_id FROM demo_demo d
        WHERE d.ends_at < now() - interval '5 minutes'
            OR (
                d.started_at < now() - interval '10 minutes'
                AND NOT EXISTS (
                    SELECT 1 FROM people_person p
                    WHERE p.company_id = d.company_id
                )
            )
        FOR UPDATE SKIP LOCKED
    LOOP
        PERFORM remove_company(ended);
        removed := removed + 1;
    END LOOP;
    RETURN removed;
END $$;

-- Every database user may run a new function unless told otherwise.
REVOKE EXECUTE ON FUNCTION remove_company(bigint) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION remove_ended_demos() FROM PUBLIC;
"""

UNDO = """
DROP FUNCTION remove_ended_demos();
DROP FUNCTION remove_company(bigint);
DROP TRIGGER demo_starts_empty ON demo_demo;
DROP FUNCTION demo_starts_empty();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("demo", "0001_initial"),
        ("history", "0003_about_people"),
        ("rules", "0002_permanent"),
        ("spending", "0011_strict_approvals"),
    ]

    operations = [migrations.RunSQL(RULES, UNDO)]
