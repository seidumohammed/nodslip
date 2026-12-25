"""Only migrations are left here.

Until December 2026 the live site was a public demo. The database still
needs these migrations, because later ones build on them. The function
that deletes a closed company was made here too.
"""

from django.apps import AppConfig


class DemoConfig(AppConfig):
    name = "demo"
