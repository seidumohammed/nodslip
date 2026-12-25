from django.db import models


class Demo(models.Model):
    """Marks a company as a visitor's copy, with a time to close.

    The website can add these but never change them, except by asking
    the database for a copy that is waiting. The database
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
    # Made in advance, and not given to a visitor yet. The database sets
    # the default too, so the version of the site that is still running
    # during an update can go on adding rows.
    waiting = models.BooleanField(default=False, db_default=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(ends_at__gt=models.F("started_at")),
                name="demo_ends_after_it_starts",
            )
        ]

    def __str__(self):
        return f"{self.company}, until {self.ends_at:%H:%M}"
