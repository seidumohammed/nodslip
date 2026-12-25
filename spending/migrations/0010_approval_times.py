from django.db import migrations

# The history already knows when each request was approved. Entries from
# before rules existed do not say "final", because one yes was enough.
FILL = """
UPDATE spending_spendrequest AS request
SET approved_at = entry.created_at
FROM history_entry AS entry
WHERE entry.request_id = request.id
    AND request.status = 'approved'
    AND entry.action = 'approved'
    AND coalesce((entry.details ->> 'final')::boolean, true);
"""


class Migration(migrations.Migration):
    dependencies = [
        ("spending", "0009_budgets"),
        ("history", "0003_about_people"),
    ]

    operations = [migrations.RunSQL(FILL, migrations.RunSQL.noop)]
