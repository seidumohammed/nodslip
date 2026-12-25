from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from mail import outbox
from mail.reminders import find_reminders


class Command(BaseCommand):
    help = "Send emails and reminders that are due. Safe to run twice."

    def handle(self, **options):
        if not settings.MAIL_ON:
            raise CommandError("This site cannot send email yet.")
        with outbox.busy:
            find_reminders()
        self.stdout.write(f"{outbox.send_waiting()} emails sent.")
