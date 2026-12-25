from django.conf import settings
from django.db import models

from .matching import Rule


class RuleSet(models.Model):
    """One published version of a company's rules. Never changed.

    The rules are kept together in one row. A version is always read
    and written whole, and one row cannot be half changed.
    """

    company = models.ForeignKey("people.Company", on_delete=models.PROTECT)
    version = models.PositiveIntegerField()
    rules = models.JSONField()
    # Above this, one person's yes is not enough.
    two_people_above = models.BigIntegerField(null=True, blank=True)
    note = models.CharField(max_length=300)
    # Empty for version 1 of a company that existed before rules did.
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    published_at = models.DateTimeField()

    class Meta:
        ordering = ["-version"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "version"], name="rule_version_once"
            )
        ]

    def __str__(self):
        return f"Version {self.version}"

    def parsed(self):
        return [Rule(**saved) for saved in self.rules]
