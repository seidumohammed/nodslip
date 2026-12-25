"""What the website's database user may do.

Runs after every migration, so a new table is covered without anyone
remembering it.
"""

from django.db import connections

# The website may read and add rows here, and nothing else.
ADD_ONLY = [
    "history_entry",
    "rules_ruleset",
    "spending_step",
    "spending_decision",
    "spending_question",
    "spending_answer",
    "demo_demo",
]


def website_user():
    return connections["default"].settings_dict["USER"]


def grant_website_access(sender, using, **kwargs):
    connection = connections[using]
    user = website_user()
    if connection.settings_dict["USER"] == user:
        return  # One database user for everything: nothing to share out.
    quote = connection.ops.quote_name
    with connection.cursor() as cursor:
        cursor.execute(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES"
            f" IN SCHEMA public TO {quote(user)}"
        )
        cursor.execute(
            "GRANT USAGE, SELECT ON ALL SEQUENCES"
            f" IN SCHEMA public TO {quote(user)}"
        )
        # One company can be removed by the owner. The website may only
        # ask for the demos that have ended.
        cursor.execute("SELECT to_regprocedure('remove_ended_demos()')")
        if cursor.fetchone()[0]:
            cursor.execute(
                "GRANT EXECUTE ON FUNCTION remove_ended_demos()"
                f" TO {quote(user)}"
            )
        existing = connection.introspection.table_names(cursor)
        for table in ADD_ONLY:
            if table in existing:
                cursor.execute(
                    f"REVOKE UPDATE, DELETE, TRUNCATE ON {quote(table)}"
                    f" FROM {quote(user)}"
                )


def unprotected_tables():
    """Add-only tables that the website could change after all."""
    with connections["default"].cursor() as cursor:
        found = []
        for table in ADD_ONLY:
            cursor.execute(
                "SELECT has_table_privilege(%s, 'UPDATE, DELETE, TRUNCATE')",
                [table],
            )
            if cursor.fetchone()[0]:
                found.append(table)
        return found
