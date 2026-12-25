from django.conf import settings
from django.db import models


class Message(models.Model):
    """An email to send, saved together with the change it is about.

    Holds what happened and not the text. The text is written when it
    is sent, so no working link is ever in the database, and an email
    that is no longer true is dropped.
    """

    company = models.ForeignKey("people.Company", on_delete=models.PROTECT)
    kind = models.CharField(max_length=30)
    # The same key is never added twice, so asking again is safe.
    key = models.CharField(max_length=150, unique=True)
    person = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    invitation = models.ForeignKey(
        "people.Invitation",
        null=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    request = models.ForeignKey(
        "spending.SpendRequest",
        null=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField()
    next_try_at = models.DateTimeField()
    attempts = models.PositiveIntegerField(default=0)
    # One of these is set when there is nothing left to do.
    sent_at = models.DateTimeField(null=True)
    dropped_at = models.DateTimeField(null=True)
    problem = models.CharField(max_length=200, blank=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["next_try_at"],
                condition=models.Q(sent_at=None, dropped_at=None),
                name="message_to_send",
            )
        ]

    def __str__(self):
        return f"{self.kind} {self.pk}"
