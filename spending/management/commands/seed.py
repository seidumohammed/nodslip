from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connections, transaction

from demo.sample import COMPANY, fill
from people.models import Company
from people.services import create_company

PASSWORD = "nodslip-demo-2026"  # noqa: S105 Local development only.


class Command(BaseCommand):
    help = "Create a made-up company with people and requests."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Remove the sample company first. Development only.",
        )

    def handle(self, reset=False, **options):
        if not settings.DEBUG:
            raise CommandError("Sample data is for development only.")
        found = Company.objects.filter(name=COMPANY, demo__isnull=True)
        if reset:
            for company in list(found):
                remove(company)
        if found.all().exists():
            raise CommandError(
                f"{COMPANY} already exists. Use --reset to start again."
            )
        with transaction.atomic():
            fill(create_company(COMPANY), PASSWORD)
        self.stdout.write(f"{COMPANY} is ready.")


def remove(company):
    """Only the owner can do this. The website's user is refused."""
    with connections["owner"].cursor() as cursor:
        cursor.execute("SELECT remove_company(%s)", [company.pk])
