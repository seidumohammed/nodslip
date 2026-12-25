from django.db import migrations

# This holds for every database user, including the one that owns the
# table. The website's user is also refused earlier, because it was
# never given the right to change these rows (see history/access.py).
#
# The owner can clean up on purpose, by first running
#   SET LOCAL nodslip.allow_delete = 'on'
# The website's user can set that too, but it still has no right to
# delete.
RULES = """
CREATE FUNCTION rows_are_permanent()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'UPDATE'
        AND current_setting('nodslip.allow_delete', true) = 'on'
    THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION '% cannot be changed. Add a new row instead.',
        TG_TABLE_NAME
        USING ERRCODE = 'check_violation';
END $$;

CREATE TRIGGER history_permanent
    BEFORE UPDATE OR DELETE ON history_entry
    FOR EACH ROW EXECUTE FUNCTION rows_are_permanent();
CREATE TRIGGER history_not_emptied
    BEFORE TRUNCATE ON history_entry
    FOR EACH STATEMENT EXECUTE FUNCTION rows_are_permanent();
"""

UNDO = """
DROP TRIGGER history_not_emptied ON history_entry;
DROP TRIGGER history_permanent ON history_entry;
DROP FUNCTION rows_are_permanent();
"""


class Migration(migrations.Migration):
    dependencies = [("history", "0001_initial")]

    operations = [migrations.RunSQL(RULES, UNDO)]
