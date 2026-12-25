import uuid
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone

from people.models import Role

from .categories import Category


class Supplier(models.Model):
    company = models.ForeignKey("people.Company", on_delete=models.PROTECT)
    name = models.CharField(max_length=120)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                "company", Lower("name"), name="supplier_name_once"
            )
        ]

    def __str__(self):
        return self.name


class Budget(models.Model):
    """What one department may spend in one quarter."""

    company = models.ForeignKey("people.Company", on_delete=models.PROTECT)
    department = models.ForeignKey(
        "people.Department", on_delete=models.PROTECT
    )
    starts_on = models.DateField()
    amount_pesewas = models.BigIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["department", "starts_on"], name="one_budget_a_quarter"
            ),
            models.CheckConstraint(
                condition=models.Q(
                    starts_on__day=1, starts_on__month__in=[1, 4, 7, 10]
                ),
                name="budget_starts_with_a_quarter",
            ),
            models.CheckConstraint(
                condition=models.Q(amount_pesewas__gt=0),
                name="budget_above_zero",
            ),
        ]

    def __str__(self):
        return f"{self.department}, {self.starts_on}"


class SpendRequest(models.Model):
    # After this an approval holds no money. Nothing has to run for
    # that to happen: the date is compared each time.
    APPROVAL_LASTS = timedelta(days=60)

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        WAITING = "waiting", "Waiting"
        APPROVED = "approved", "Approved"
        REFUSED = "refused", "Refused"
        WITHDRAWN = "withdrawn", "Withdrawn"
        BOUGHT = "bought", "Bought"

    class Review(models.TextChoices):
        """What finance thinks of the purchase and its receipts."""

        TO_CHECK = "to_check", "To check"
        SENT_BACK = "sent_back", "Sent back"
        CHECKED = "checked", "Checked"

    # Made when the empty form is shown, so pressing "Save" twice finds
    # the first draft instead of making a second.
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    company = models.ForeignKey("people.Company", on_delete=models.PROTECT)
    # Given when the request is sent, so numbers have no gaps.
    number = models.PositiveIntegerField(null=True, blank=True)
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT
    )
    department = models.ForeignKey(
        "people.Department", on_delete=models.PROTECT
    )
    title = models.CharField(max_length=120)
    reason = models.TextField(max_length=2000, blank=True)
    supplier = models.ForeignKey(
        Supplier, null=True, blank=True, on_delete=models.PROTECT
    )
    category = models.CharField(
        max_length=20, choices=Category.choices, blank=True
    )
    amount_pesewas = models.BigIntegerField(null=True, blank=True)
    needed_on = models.DateField(null=True, blank=True)
    # The rules in force when it was sent, and the amount they were
    # compared with. Later versions do not change a waiting request.
    rule_set = models.ForeignKey(
        "rules.RuleSet", null=True, blank=True, on_delete=models.PROTECT
    )
    counted_pesewas = models.BigIntegerField(null=True, blank=True)
    # Whether nothing from the supplier had been approved before. Kept,
    # so that other rules can be tried on the same facts later.
    new_supplier = models.BooleanField(null=True, blank=True)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.DRAFT
    )
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField()
    sent_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    # The purchase. Corrections replace these, and the history keeps
    # what they were.
    spent_pesewas = models.BigIntegerField(null=True, blank=True)
    bought_on = models.DateField(null=True, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    review = models.CharField(
        max_length=20, choices=Review.choices, blank=True
    )
    checked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["requester", "-created_at"], name="request_by_person"
            ),
            models.Index(
                fields=["company", "status"], name="request_by_status"
            ),
            models.Index(
                fields=["department", "needed_on"], name="request_by_quarter"
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "number"], name="request_number_once"
            ),
            models.CheckConstraint(
                condition=models.Q(amount_pesewas__gt=0),
                name="amount_above_zero",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    status__in=["approved", "bought"],
                    approved_at__isnull=False,
                )
                | (
                    ~models.Q(status__in=["approved", "bought"])
                    & models.Q(approved_at=None)
                ),
                name="approved_has_a_time",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        status="bought",
                        spent_pesewas__isnull=False,
                        spent_pesewas__gt=0,
                        spent_pesewas__lte=models.F("amount_pesewas"),
                        bought_on__isnull=False,
                        recorded_by__isnull=False,
                    )
                    & ~models.Q(review="")
                )
                | (
                    ~models.Q(status="bought")
                    & models.Q(
                        spent_pesewas=None,
                        bought_on=None,
                        recorded_by=None,
                        review="",
                    )
                ),
                name="bought_within_the_approval",
            ),
            # The spelled-out "not null" matters: a comparison with
            # nothing is neither true nor false, and would pass.
            models.CheckConstraint(
                condition=models.Q(checked_by=None)
                & ~models.Q(review="checked")
                | models.Q(checked_by__isnull=False, review="checked")
                & ~models.Q(checked_by=models.F("requester"))
                & ~models.Q(checked_by=models.F("recorded_by")),
                name="nobody_checks_their_own",
            ),
            models.CheckConstraint(
                condition=models.Q(status="draft", number=None, sent_at=None)
                | (
                    ~models.Q(status="draft")
                    & ~models.Q(reason="")
                    & ~models.Q(category="")
                    & models.Q(
                        number__isnull=False,
                        sent_at__isnull=False,
                        supplier__isnull=False,
                        amount_pesewas__isnull=False,
                        needed_on__isnull=False,
                        rule_set__isnull=False,
                        counted_pesewas__gte=models.F("amount_pesewas"),
                    )
                ),
                name="sent_request_is_complete",
            ),
        ]

    def __str__(self):
        return self.reference

    @property
    def reference(self):
        return f"NS-{self.number:04}" if self.number else "Draft"

    @property
    def runs_out_at(self):
        return self.approved_at and self.approved_at + self.APPROVAL_LASTS

    @property
    def expired(self):
        return (
            self.status == self.Status.APPROVED
            and self.runs_out_at <= timezone.now()
        )

    @property
    def shown_status(self):
        return "expired" if self.expired else self.status

    @property
    def shown_label(self):
        return "Expired" if self.expired else self.get_status_display()


class Step(models.Model):
    """Someone who must agree. Saved when the request is sent.

    Holds a role and not a name, so a waiting request follows the role
    when someone leaves. Added once and never changed.
    """

    request = models.ForeignKey(
        SpendRequest, on_delete=models.PROTECT, related_name="steps"
    )
    revision = models.PositiveIntegerField()
    position = models.PositiveIntegerField()
    role = models.CharField(max_length=30, choices=Role.choices)
    reasons = models.JSONField()
    created_at = models.DateTimeField()

    class Meta:
        ordering = ["revision", "position"]
        constraints = [
            models.UniqueConstraint(
                fields=["request", "revision", "position"],
                name="one_step_per_position",
            )
        ]

    def __str__(self):
        return f"{self.request}: {self.position}, {self.role}"


class Receipt(models.Model):
    """What a file was. Added once and never changed.

    The file itself is in ReceiptFile. A wrong one can be taken away
    there, while this row still shows that it existed.
    """

    class Kind(models.TextChoices):
        PDF = "application/pdf", "PDF"
        JPEG = "image/jpeg", "Photo"
        PNG = "image/png", "Picture"

    request = models.ForeignKey(
        SpendRequest, on_delete=models.PROTECT, related_name="receipts"
    )
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=30, choices=Kind.choices)
    size = models.PositiveIntegerField()
    # Shows whether the file is still the one that was added.
    sha256 = models.CharField(max_length=64)
    created_at = models.DateTimeField()

    class Meta:
        ordering = ["created_at", "pk"]

    def __str__(self):
        return self.name


class ReceiptFile(models.Model):
    """Kept apart, so lists never read the files themselves."""

    receipt = models.OneToOneField(
        Receipt,
        on_delete=models.PROTECT,
        primary_key=True,
        related_name="file",
    )
    contents = models.BinaryField()

    def __str__(self):
        return f"File of {self.receipt_id}"


class Capacity(models.TextChoices):
    """Why someone may answer a step."""

    HOLDER = "holder", "Holds the role"
    DEPUTY = "deputy", "Deputy"
    # The next manager up, when the holder is late or has no deputy
    # who can act.
    BACKUP = "backup", "Their manager"


class Decision(models.Model):
    """A yes or no to one step. Added once and never changed.

    `requester` repeats the request's own requester. A database key
    keeps the two the same, which lets the database compare the
    requester with the person deciding.
    """

    class Outcome(models.TextChoices):
        APPROVED = "approved", "Approved"
        REFUSED = "refused", "Refused"

    request = models.ForeignKey(
        SpendRequest, on_delete=models.PROTECT, related_name="decisions"
    )
    step = models.OneToOneField(Step, on_delete=models.PROTECT)
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    # Set when a deputy or a manager answered for someone else.
    on_behalf_of = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    capacity = models.CharField(
        max_length=20, choices=Capacity.choices, default=Capacity.HOLDER
    )
    revision = models.PositiveIntegerField()
    outcome = models.CharField(max_length=20, choices=Outcome.choices)
    reason = models.TextField(max_length=1000, blank=True)
    created_at = models.DateTimeField()

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(decided_by=models.F("requester")),
                name="nobody_decides_their_own",
            ),
            models.CheckConstraint(
                condition=models.Q(outcome="approved") | ~models.Q(reason=""),
                name="refusal_has_a_reason",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    capacity="holder", on_behalf_of__isnull=True
                )
                | (
                    ~models.Q(capacity="holder")
                    & models.Q(on_behalf_of__isnull=False)
                    & ~models.Q(on_behalf_of=models.F("decided_by"))
                ),
                name="says_who_they_answered_for",
            ),
        ]

    def __str__(self):
        return f"{self.request}: {self.outcome}"


class Question(models.Model):
    """Asked by someone who has to decide. Never changed afterwards."""

    request = models.ForeignKey(
        SpendRequest, on_delete=models.PROTECT, related_name="questions"
    )
    revision = models.PositiveIntegerField()
    asked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    text = models.TextField(max_length=1000)
    created_at = models.DateTimeField()

    class Meta:
        ordering = ["created_at", "pk"]

    def __str__(self):
        return f"{self.request}: question"


class Answer(models.Model):
    """The requester's reply to one question."""

    question = models.OneToOneField(Question, on_delete=models.PROTECT)
    text = models.TextField(max_length=1000)
    created_at = models.DateTimeField()

    def __str__(self):
        return f"{self.question}: answered"
