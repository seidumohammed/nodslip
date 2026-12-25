from django.db import migrations, models

# Works out what the rules saw at the time: a supplier was new if none
# of its other requests had been approved when this one was last sent.
WORK_OUT = """
UPDATE spending_spendrequest r
SET new_supplier = NOT EXISTS (
    SELECT 1 FROM spending_spendrequest other
    WHERE other.supplier_id = r.supplier_id
        AND other.id <> r.id
        AND other.approved_at <= (
            SELECT min(s.created_at) FROM spending_step s
            WHERE s.request_id = r.id AND s.revision = r.revision
        )
)
WHERE r.status <> 'draft';
"""


class Migration(migrations.Migration):
    dependencies = [("spending", "0011_strict_approvals")]

    operations = [
        migrations.AddField(
            model_name="spendrequest",
            name="new_supplier",
            field=models.BooleanField(blank=True, null=True),
        ),
        migrations.RunSQL(WORK_OUT, migrations.RunSQL.noop),
    ]
