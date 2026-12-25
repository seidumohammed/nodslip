from django.db import models


class Demo(models.Model):
    """Marks a company as a visitor's copy, with a time to close.

    The website can add these but never change them. The database
    accepts one only for a company that is still empty, so a real
    company can never be marked and then cleaned away.
    """

    company = models.OneToOneField(
        "people.Company", on_delete=models.PROTECT, primary_key=True
    )
    started_at = models.DateTimeField()
    ends_at = models.DateTimeField(db_index=True)
    # Shared by everyone who comes when all private copies are in use.
    view_only = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(ends_at__gt=models.F("started_at")),
                name="demo_ends_after_it_starts",
            )
        ]

    def __str__(self):
        return f"{self.company}, until {self.ends_at:%H:%M}"
