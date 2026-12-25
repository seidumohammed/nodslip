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
    "spending_receipt",
]

# These may also be deleted, but what they hold never changes.
NO_CHANGES = [
    "spending_receiptfile",
]

# The website may ask for this, without any choice in it: delete the
# companies whose notice has ended.
WEBSITE_FUNCTIONS = [
    "remove_closed_companies()",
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
        for function in WEBSITE_FUNCTIONS:
            cursor.execute("SELECT to_regprocedure(%s)", [function])
            if cursor.fetchone()[0]:
                cursor.execute(
                    f"GRANT EXECUTE ON FUNCTION {function} TO {quote(user)}"
                )
        existing = connection.introspection.table_names(cursor)
        for tables, rights in [
            (ADD_ONLY, "UPDATE, DELETE, TRUNCATE"),
            (NO_CHANGES, "UPDATE, TRUNCATE"),
        ]:
            for table in set(tables) & set(existing):
                cursor.execute(
                    f"REVOKE {rights} ON {quote(table)} FROM {quote(user)}"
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
