from django.db import migrations

# Before rules existed, the manager decided everything. That becomes
# version 1, and every request already sent gets the route it really
# had. The history itself is not touched.
#
# Decisions are permanent, so their trigger is switched off for one
# statement. Only the owner can do that, and all of this is saved
# together or not at all.
CARRY_OVER = """
INSERT INTO rules_ruleset
    (company_id, version, rules, note, published_at)
SELECT id, 1, '[{"role": "manager"}]', 'The manager decides.', now()
FROM people_company;

UPDATE spending_spendrequest AS request
SET rule_set_id = rules.id, counted_pesewas = request.amount_pesewas
FROM rules_ruleset AS rules
WHERE rules.company_id = request.company_id AND request.status <> 'draft';

INSERT INTO spending_step (request_id, revision, position, role, reasons)
SELECT id, revision, 1, 'manager', '["every request"]'
FROM spending_spendrequest WHERE status <> 'draft';

SET CONSTRAINTS ALL IMMEDIATE;
ALTER TABLE spending_decision DISABLE TRIGGER decision_permanent;
UPDATE spending_decision AS decision
SET step_id = step.id
FROM spending_step AS step
WHERE step.request_id = decision.request_id
    AND step.revision = decision.revision;
SET CONSTRAINTS ALL IMMEDIATE;
ALTER TABLE spending_decision ENABLE TRIGGER decision_permanent;
"""


class Migration(migrations.Migration):
    dependencies = [("spending", "0003_routes")]

    operations = [migrations.RunSQL(CARRY_OVER)]
