from django.db import migrations, models

# take_ready_demo() gives one finished copy to a visitor and starts its
# two hours. It takes no arguments and only touches copies that nobody
# has used, so the website still cannot give a running copy more time.
# SKIP LOCKED lets two visitors take two different copies at once.
RULES = """
-- The times may change now, but never the company.
CREATE OR REPLACE TRIGGER demo_starts_empty
    BEFORE INSERT OR UPDATE OF company_id ON demo_demo
    FOR EACH ROW EXECUTE FUNCTION demo_starts_empty();

CREATE FUNCTION take_ready_demo()
RETURNS bigint LANGUAGE sql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $$
    UPDATE demo_demo
    SET waiting = false,
        started_at = now(),
        ends_at = now() + interval '2 hours'
    WHERE company_id = (
        SELECT d.company_id FROM demo_demo d
        WHERE d.waiting AND d.ends_at > now()
            AND EXISTS (
                SELECT 1 FROM people_person p
                WHERE p.company_id = d.company_id
            )
        ORDER BY d.started_at
        LIMIT 1
        FOR UPDATE SKIP LOCKED
    )
    RETURNING company_id
$$;

REVOKE EXECUTE ON FUNCTION take_ready_demo() FROM PUBLIC;
"""

UNDO = """
DROP FUNCTION take_ready_demo();
CREATE OR REPLACE TRIGGER demo_starts_empty
    BEFORE INSERT OR UPDATE ON demo_demo
    FOR EACH ROW EXECUTE FUNCTION demo_starts_empty();
"""


class Migration(migrations.Migration):
    dependencies = [("demo", "0002_clean_up")]

    operations = [
        migrations.AddField(
            model_name="demo",
            name="waiting",
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.RunSQL(RULES, UNDO),
    ]
