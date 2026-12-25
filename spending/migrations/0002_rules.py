from django.db import migrations

RULES = """
CREATE TRIGGER decision_permanent
    BEFORE UPDATE OR DELETE ON spending_decision
    FOR EACH ROW EXECUTE FUNCTION rows_are_permanent();
CREATE TRIGGER decision_not_emptied
    BEFORE TRUNCATE ON spending_decision
    FOR EACH STATEMENT EXECUTE FUNCTION rows_are_permanent();

-- Only a draft can be deleted.
CREATE TRIGGER sent_request_permanent
    BEFORE DELETE ON spending_spendrequest
    FOR EACH ROW WHEN (OLD.status <> 'draft')
    EXECUTE FUNCTION rows_are_permanent();

-- A decision must name the request's real requester. Without this, a
-- wrong name would get around "nobody_decides_their_own".
ALTER TABLE spending_spendrequest
    ADD CONSTRAINT request_and_requester UNIQUE (id, requester_id);
ALTER TABLE spending_decision
    ADD CONSTRAINT decision_names_the_requester
    FOREIGN KEY (request_id, requester_id)
    REFERENCES spending_spendrequest (id, requester_id);
"""

UNDO = """
ALTER TABLE spending_decision DROP CONSTRAINT decision_names_the_requester;
ALTER TABLE spending_spendrequest DROP CONSTRAINT request_and_requester;
DROP TRIGGER sent_request_permanent ON spending_spendrequest;
DROP TRIGGER decision_not_emptied ON spending_decision;
DROP TRIGGER decision_permanent ON spending_decision;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("spending", "0001_initial"),
        ("history", "0002_permanent"),
    ]

    operations = [migrations.RunSQL(RULES, UNDO)]
