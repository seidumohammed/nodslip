from django.db import migrations, models

TABLES = ["spending_question", "spending_answer"]
RULES = "".join(
    f"""
CREATE TRIGGER row_permanent
    BEFORE UPDATE OR DELETE ON {table}
    FOR EACH ROW EXECUTE FUNCTION rows_are_permanent();
CREATE TRIGGER table_not_emptied
    BEFORE TRUNCATE ON {table}
    FOR EACH STATEMENT EXECUTE FUNCTION rows_are_permanent();
"""
    for table in TABLES
)
UNDO = "".join(
    f"""
DROP TRIGGER table_not_emptied ON {table};
DROP TRIGGER row_permanent ON {table};
"""
    for table in TABLES
)


class Migration(migrations.Migration):
    dependencies = [("spending", "0007_step_times")]

    operations = [
        migrations.AlterField(
            model_name="step",
            name="created_at",
            field=models.DateTimeField(),
        ),
        migrations.RunSQL(RULES, UNDO),
    ]
