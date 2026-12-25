from uuid import uuid4

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateRangeField, RangeOperators
from django.db import models
from django.db.models.functions import Lower


class Company(models.Model):
    """Everything belongs to one, and nobody sees another's."""

    name = models.CharField(max_length=120)
    last_request_number = models.PositiveIntegerField(default=0)
    # When everything the company has will be deleted.
    closes_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.name


class Role(models.TextChoices):
    """Who can be asked to agree, in the order they are asked."""

    MANAGER = "manager", "Manager"
    DEPARTMENT_HEAD = "department_head", "Department head"
    IT_LEAD = "it_lead", "IT lead"
    FINANCE_LEAD = "finance_lead", "Finance lead"
    FINANCE_DIRECTOR = "finance_director", "Finance director"
    CHIEF_EXECUTIVE = "chief_executive", "Chief executive"
    # Added when a large request would otherwise have one approver.
    SECOND_PERSON = "second_person", "Second person"
    # Added when the budget has too little left. The finance director
    # answers, always last, so it is about the money left at the end.
    OVER_BUDGET = "over_budget", "Over budget"

    @property
    def in_words(self):
        """For the middle of a sentence: "finance lead", "IT lead"."""
        if self == Role.OVER_BUDGET:
            return Role.FINANCE_DIRECTOR.in_words
        return self.label if self == Role.IT_LEAD else self.label.lower()


# Added by the app. Rules cannot ask for these.
ADDED_ROLES = [Role.SECOND_PERSON, Role.OVER_BUDGET]

# One person holds each of these for the whole company. A manager
# belongs to a person, and a head to a department.
COMPANY_ROLES = [
    Role.IT_LEAD,
    Role.FINANCE_LEAD,
    Role.FINANCE_DIRECTOR,
    Role.CHIEF_EXECUTIVE,
]


class Department(models.Model):
    company = models.ForeignKey(Company, on_delete=models.PROTECT)
    name = models.CharField(max_length=80)
    head = models.ForeignKey(
        "people.Person",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                "company", Lower("name"), name="department_name_once"
            )
        ]

    def __str__(self):
        return self.name


class PersonManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, email, password=None, **extra):
        person = self.model(email=email.strip().lower(), **extra)
        person.set_password(password)
        person.save(using=self._db)
        return person


class Person(AbstractBaseUser):
    """Someone who works at the company and signs in by email.

    People who leave are switched off, never deleted, because the
    history still points to them.
    """

    company = models.ForeignKey(Company, on_delete=models.PROTECT)
    department = models.ForeignKey(Department, on_delete=models.PROTECT)
    manager = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reports",
    )
    email = models.EmailField(unique=True)
    name = models.CharField(max_length=120)
    job_title = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)
    # Looks after people and roles. Gives no power to approve.
    is_admin = models.BooleanField(default=False)
    # Set when they open a link that was sent to the address.
    email_confirmed_at = models.DateTimeField(null=True, blank=True)
    wants_email = models.BooleanField(default=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["name"]
    objects = PersonManager()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(manager=models.F("id")),
                name="nobody_manages_themselves",
            )
        ]

    def __str__(self):
        return self.name


class RoleHolder(models.Model):
    company = models.ForeignKey(Company, on_delete=models.PROTECT)
    role = models.CharField(
        max_length=30,
        choices=[(role.value, role.label) for role in COMPANY_ROLES],
    )
    person = models.ForeignKey(
        Person, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["company", "role"], name="one_person_per_role"
            )
        ]

    def __str__(self):
        return f"{self.get_role_display()}: {self.person}"


class Deputy(models.Model):
    """Someone who may answer for another person between two dates.

    The person who is away can still answer too. The last day counts.
    """

    company = models.ForeignKey(Company, on_delete=models.PROTECT)
    person = models.ForeignKey(
        Person, on_delete=models.PROTECT, related_name="deputies"
    )
    deputy = models.ForeignKey(
        Person, on_delete=models.PROTECT, related_name="+"
    )
    starts_on = models.DateField()
    ends_on = models.DateField()
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["starts_on"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(deputy=models.F("person")),
                name="nobody_is_their_own_deputy",
            ),
            models.CheckConstraint(
                condition=models.Q(ends_on__gte=models.F("starts_on")),
                name="deputy_ends_after_it_starts",
            ),
            ExclusionConstraint(
                name="one_deputy_at_a_time",
                expressions=[
                    ("person", RangeOperators.EQUAL),
                    (
                        models.Func(
                            "starts_on",
                            "ends_on",
                            models.Value("[]"),
                            function="daterange",
                            output_field=DateRangeField(),
                        ),
                        RangeOperators.OVERLAPS,
                    ),
                ],
                condition=models.Q(cancelled_at__isnull=True),
            ),
        ]

    def __str__(self):
        return f"{self.deputy} for {self.person}"


class InvitationQuerySet(models.QuerySet):
    def open(self):
        """Not used and not cancelled. The time may have run out."""
        return self.filter(person=None, cancelled_at=None)


class Invitation(models.Model):
    """A colleague who may join by opening a link."""

    company = models.ForeignKey(Company, on_delete=models.PROTECT)
    code = models.UUIDField(unique=True, default=uuid4)
    email = models.EmailField()
    name = models.CharField(max_length=120)
    job_title = models.CharField(max_length=120)
    department = models.ForeignKey(
        Department, on_delete=models.PROTECT, related_name="+"
    )
    manager = models.ForeignKey(
        Person,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    invited_by = models.ForeignKey(
        Person, on_delete=models.PROTECT, related_name="+"
    )
    ends_at = models.DateTimeField()
    cancelled_at = models.DateTimeField(null=True, blank=True)
    # Whoever joined with it.
    person = models.OneToOneField(
        Person,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )

    objects = InvitationQuerySet.as_manager()

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "email"],
                condition=models.Q(person=None, cancelled_at=None),
                name="one_open_invitation_per_email",
            )
        ]

    def __str__(self):
        return f"{self.name}, {self.company}"
