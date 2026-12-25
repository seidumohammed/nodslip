from django.db import migrations

RULES = """
CREATE TRIGGER ruleset_permanent
    BEFORE UPDATE OR DELETE ON rules_ruleset
    FOR EACH ROW EXECUTE FUNCTION rows_are_permanent();
CREATE TRIGGER ruleset_not_emptied
    BEFORE TRUNCATE ON rules_ruleset
    FOR EACH STATEMENT EXECUTE FUNCTION rows_are_permanent();
ALTER TABLE rules_ruleset
    ADD CONSTRAINT ruleset_and_company UNIQUE (id, company_id);
"""

UNDO = """
ALTER TABLE rules_ruleset DROP CONSTRAINT ruleset_and_company;
DROP TRIGGER ruleset_not_emptied ON rules_ruleset;
DROP TRIGGER ruleset_permanent ON rules_ruleset;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("rules", "0001_initial"),
        ("history", "0002_permanent"),
    ]

    operations = [migrations.RunSQL(RULES, UNDO)]
