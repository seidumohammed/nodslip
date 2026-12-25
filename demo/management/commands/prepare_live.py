from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from demo import services
from spending.audit import protection_problems


class Command(BaseCommand):
    help = "Check a live server before it takes visitors."

    def handle(self, **options):
        """Refuse to start if the website could change the history."""
        if problems := protection_problems():
            raise CommandError("\n".join(problems))
        self.stdout.write("The website's user cannot change the history.")
        if settings.DEMO:
            removed = services.clean_up()
            services.shared()
            self.stdout.write(
                f"Demo ready. {removed} old copies were removed."
            )
