from django.db import migrations

# The website may set closes_at, but the trigger refuses a moment that
# leaves people less than two weeks to stop it. One hour is allowed
# for slow pages and clocks. Someone who is alone may close at once.
# People who left count too: there was a history with them.
RULES = """
CREATE FUNCTION company_closes_with_notice()
RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF NEW.closes_at IS NOT NULL
        AND (TG_OP = 'INSERT' OR NEW.closes_at IS DISTINCT FROM OLD.closes_at)
        AND NEW.closes_at < now() + interval '14 days' - interval '1 hour'
        AND (TG_OP = 'INSERT' OR (
            SELECT count(*) FROM people_person WHERE company_id = NEW.id
        ) > 1)
    THEN
        RAISE EXCEPTION 'A company closes after two weeks of notice.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER company_closes_with_notice
    BEFORE INSERT OR UPDATE OF closes_at ON people_company
    FOR EACH ROW EXECUTE FUNCTION company_closes_with_notice();

CREATE FUNCTION remove_closed_companies()
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    closed bigint;
    removed integer := 0;
BEGIN
    FOR closed IN
        SELECT id FROM people_company
        WHERE closes_at <= now()
        FOR UPDATE SKIP LOCKED
    LOOP
        PERFORM remove_company(closed);
        removed := removed + 1;
    END LOOP;
    RETURN removed;
END $$;

REVOKE EXECUTE ON FUNCTION remove_closed_companies() FROM PUBLIC;
"""

UNDO = """
DROP FUNCTION remove_closed_companies();
DROP TRIGGER company_closes_with_notice ON people_company;
DROP FUNCTION company_closes_with_notice();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("demo", "0004_invitations"),
        ("people", "0005_company_closes_at"),
    ]

    operations = [migrations.RunSQL(RULES, UNDO)]
