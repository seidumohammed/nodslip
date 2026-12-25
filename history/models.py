from django.conf import settings
from django.db import models


class Entry(models.Model):
    """One thing that happened. Added once and never changed.

    `details` holds plain facts and the numbers of people, not names or
    email addresses, so personal details can be removed elsewhere
    without breaking the chain.
    """

    company = models.ForeignKey("people.Company", on_delete=models.PROTECT)
    position = models.PositiveIntegerField()
    # Empty when the entry is about people, such as a new deputy.
    request = models.ForeignKey(
        "spending.SpendRequest",
        null=True,
        on_delete=models.PROTECT,
        related_name="history",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    action = models.CharField(max_length=40)
    details = models.JSONField()
    created_at = models.DateTimeField()
    previous = models.CharField(max_length=64, blank=True)
    fingerprint = models.CharField(max_length=64)

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "position"], name="one_entry_per_position"
            )
        ]

    def __str__(self):
        return f"{self.position}: {self.action}"


class ChainHead(models.Model):
    """The end of a company's history.

    Locked while an entry is added, so entries form one line. It also
    shows when the newest entries have been removed.
    """

    company = models.OneToOneField(
        "people.Company", on_delete=models.PROTECT, primary_key=True
    )
    position = models.PositiveIntegerField(default=0)
    fingerprint = models.CharField(max_length=64, blank=True)

    def __str__(self):
        return f"{self.company}: {self.position}"
