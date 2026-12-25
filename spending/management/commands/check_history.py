from django.core.management.base import BaseCommand, CommandError

from history.models import Entry
from people.models import Company
from spending.audit import problems, protection_problems


class Command(BaseCommand):
    help = "Check that the history is intact and matches every request."

    def handle(self, **options):
        found = protection_problems()
        for company in Company.objects.order_by("pk"):
            found += [f"{company}: {text}" for text in problems(company)]
        if found:
            raise CommandError("\n".join(found))
        self.stdout.write(
            f"The history is intact. {Entry.objects.count()} entries checked."
        )
