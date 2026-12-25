from importlib import import_module

from django.db import migrations

# remove_company, as in the migration before, with the tables that came
# later: receipts, their files, and emails.
BEFORE = import_module("demo.migrations.0006_remove_demo").REMOVE
FUNCTION = BEFORE[BEFORE.index("CREATE OR REPLACE FUNCTION") :]
FIRST = "    DELETE FROM history_chainhead WHERE company_id = target;\n"
NEW = """\
    DELETE FROM mail_message WHERE company_id = target;
    DELETE FROM spending_receiptfile f
        USING spending_receipt c, spending_spendrequest r
        WHERE c.id = f.receipt_id AND r.id = c.request_id
            AND r.company_id = target;
    DELETE FROM spending_receipt c USING spending_spendrequest r
        WHERE r.id = c.request_id AND r.company_id = target;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("demo", "0006_remove_demo"),
        ("mail", "0001_initial"),
        ("spending", "0013_purchases"),
    ]

    operations = [
        migrations.RunSQL(FUNCTION.replace(FIRST, NEW + FIRST), FUNCTION),
    ]
