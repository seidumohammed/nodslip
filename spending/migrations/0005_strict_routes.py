import django.db.models.deletion
from django.db import migrations, models

RULES = """
CREATE TRIGGER step_permanent
    BEFORE UPDATE OR DELETE ON spending_step
    FOR EACH ROW EXECUTE FUNCTION rows_are_permanent();
CREATE TRIGGER step_not_emptied
    BEFORE TRUNCATE ON spending_step
    FOR EACH STATEMENT EXECUTE FUNCTION rows_are_permanent();

-- A decision answers a step of its own request and revision.
ALTER TABLE spending_step
    ADD CONSTRAINT step_request_and_revision
    UNIQUE (id, request_id, revision);
ALTER TABLE spending_decision
    ADD CONSTRAINT decision_answers_its_own_request
    FOREIGN KEY (step_id, request_id, revision)
    REFERENCES spending_step (id, request_id, revision);

-- A request follows the rules of its own company.
ALTER TABLE spending_spendrequest
    ADD CONSTRAINT request_follows_its_own_company
    FOREIGN KEY (rule_set_id, company_id)
    REFERENCES rules_ruleset (id, company_id);
"""

UNDO = """
ALTER TABLE spending_spendrequest
    DROP CONSTRAINT request_follows_its_own_company;
ALTER TABLE spending_decision
    DROP CONSTRAINT decision_answers_its_own_request;
ALTER TABLE spending_step DROP CONSTRAINT step_request_and_revision;
DROP TRIGGER step_not_emptied ON spending_step;
DROP TRIGGER step_permanent ON spending_step;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("spending", "0004_carry_over"),
        ("rules", "0002_permanent"),
    ]

    operations = [
        migrations.AlterField(
            model_name="decision",
            name="step",
            field=models.OneToOneField(
                on_delete=django.db.models.deletion.PROTECT,
                to="spending.step",
            ),
        ),
        migrations.AddConstraint(
            model_name="spendrequest",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("number", None),
                        ("sent_at", None),
                        ("status", "draft"),
                    ),
                    models.Q(
                        models.Q(("status", "draft"), _negated=True),
                        models.Q(("reason", ""), _negated=True),
                        models.Q(("category", ""), _negated=True),
                        ("amount_pesewas__isnull", False),
                        ("counted_pesewas__gte", models.F("amount_pesewas")),
                        ("needed_on__isnull", False),
                        ("number__isnull", False),
                        ("rule_set__isnull", False),
                        ("sent_at__isnull", False),
                        ("supplier__isnull", False),
                    ),
                    _connector="OR",
                ),
                name="sent_request_is_complete",
            ),
        ),
        migrations.RunSQL(RULES, UNDO),
    ]
