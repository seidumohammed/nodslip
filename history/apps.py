from django.apps import AppConfig
from django.db.models.signals import post_migrate


class HistoryConfig(AppConfig):
    name = "history"

    def ready(self):
        from .access import grant_website_access

        post_migrate.connect(grant_website_access, sender=self)
