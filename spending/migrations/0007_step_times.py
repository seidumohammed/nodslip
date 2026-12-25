from django.db import migrations

# A step now remembers when it was added. Until this stage every step
# was added when its request was sent.
FILL = """
SET CONSTRAINTS ALL IMMEDIATE;
ALTER TABLE spending_step DISABLE TRIGGER step_permanent;
UPDATE spending_step AS step
SET created_at = request.sent_at
FROM spending_spendrequest AS request
WHERE request.id = step.request_id;
SET CONSTRAINTS ALL IMMEDIATE;
ALTER TABLE spending_step ENABLE TRIGGER step_permanent;
"""


class Migration(migrations.Migration):
    dependencies = [("spending", "0006_questions")]

    operations = [migrations.RunSQL(FILL, migrations.RunSQL.noop)]
