from django import forms
from django.utils import timezone

from .categories import Category
from .money import plain, to_pesewas

DATE = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


class AmountField(forms.CharField):
    """Typed in cedis, stored in whole pesewas."""

    def __init__(self, **kwargs):
        super().__init__(max_length=30, **kwargs)
        self.widget.attrs |= {"inputmode": "decimal", "autocomplete": "off"}

    def prepare_value(self, value):
        return plain(value) if isinstance(value, int) else value

    def clean(self, value):
        text = super().clean(value)
        if not text:
            return None
        try:
            return to_pesewas(text)
        except ValueError as error:
            raise forms.ValidationError(str(error)) from None


class RequestForm(forms.Form):
    """A draft needs only a title. Sending needs every field."""

    title = forms.CharField(label="What is it for?", max_length=120)
    supplier = forms.CharField(
        max_length=120,
        widget=forms.TextInput(
            attrs={"list": "suppliers", "autocomplete": "off"}
        ),
        help_text="Choose one from the list, or type a new name.",
    )
    category = forms.ChoiceField(
        label="Type",
        choices=[("", "Choose a type"), *Category.choices],
    )
    amount_pesewas = AmountField(label="Amount in cedis (GH₵)")
    needed_on = forms.DateField(label="Needed by", widget=DATE)
    reason = forms.CharField(
        label="Why is it needed?",
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text="Write it for someone who has not heard about it.",
    )

    use_required_attribute = False  # "Save draft" must work half empty.

    def __init__(self, *args, sending=False, **kwargs):
        super().__init__(*args, label_suffix="", **kwargs)
        self.sending = sending
        for name, field in self.fields.items():
            field.required = name == "title" or sending
            field.error_messages["required"] = "Fill this in."

    def clean_needed_on(self):
        day = self.cleaned_data["needed_on"]
        if self.sending and day and day < timezone.localdate():
            raise forms.ValidationError("Choose today or a later date.")
        return day


class BudgetForm(forms.Form):
    amount_pesewas = AmountField(label="Budget in cedis (GH₵)")
    reason = forms.CharField(
        label="Why is it changing?",
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, changing, **kwargs):
        super().__init__(*args, label_suffix="", **kwargs)
        if not changing:
            del self.fields["reason"]


class BudgetsForm(forms.Form):
    """One amount for each department that has no budget yet."""

    use_required_attribute = False

    def __init__(self, rooms, before, *args, **kwargs):
        super().__init__(*args, label_suffix="", **kwargs)
        self.departments = {
            f"department-{room.department.pk}": room.department
            for room in rooms
        }
        for name, department in self.departments.items():
            self.fields[name] = AmountField(
                label=department.name,
                required=False,
                initial=before.get(department.pk),
            )

    def clean(self):
        if not self.errors and not self.amounts():
            raise forms.ValidationError("Fill in at least one amount.")

    def amounts(self):
        return {
            department: self.cleaned_data[name]
            for name, department in self.departments.items()
            if self.cleaned_data.get(name)
        }


class PurchaseForm(forms.Form):
    """What was bought. The receipt can follow later."""

    spent_pesewas = AmountField(
        label="What it cost, in cedis (GH₵)",
        help_text="The whole amount you paid.",
    )
    bought_on = forms.DateField(label="Bought on", widget=DATE)
    receipt = forms.FileField(
        label="Receipt",
        required=False,
        help_text="A photo or a PDF, up to 2 MB. You can add more later.",
        widget=forms.FileInput(
            attrs={"accept": ".pdf,.jpg,.jpeg,.png", "data-shrink": ""}
        ),
    )
    note = forms.CharField(
        label="Note for finance",
        max_length=500,
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Leave this empty, or say why there is no receipt.",
    )

    use_required_attribute = False

    def __init__(self, *args, correcting=False, **kwargs):
        super().__init__(*args, label_suffix="", **kwargs)
        for field in self.fields.values():
            field.error_messages["required"] = "Fill this in."
        if correcting:  # Files have a form of their own by then.
            del self.fields["receipt"]


class ReceiptForm(forms.Form):
    receipt = forms.FileField(
        label="Add a receipt",
        help_text="A photo or a PDF, up to 2 MB.",
        error_messages={"required": "Choose a file first."},
        widget=forms.FileInput(
            attrs={"accept": ".pdf,.jpg,.jpeg,.png", "data-shrink": ""}
        ),
    )

    use_required_attribute = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, label_suffix="", **kwargs)


class CheckForm(forms.Form):
    version = forms.CharField(max_length=16)
    why = forms.CharField(max_length=500, required=False)


class DecisionForm(forms.Form):
    outcome = forms.ChoiceField(
        choices=[("approved", "Approve"), ("refused", "Refuse")]
    )
    revision = forms.IntegerField(min_value=1)
    step = forms.IntegerField(min_value=1)
    reason = forms.CharField(max_length=1000, required=False)


class QuestionForm(forms.Form):
    """Uses the same box as a reason, so the page needs only one."""

    revision = forms.IntegerField(min_value=1)
    reason = forms.CharField(
        max_length=1000,
        error_messages={"required": "Write your question first."},
    )


class ReplyForm(forms.Form):
    question = forms.IntegerField(min_value=1)
    text = forms.CharField(
        max_length=1000, error_messages={"required": "Write your reply first."}
    )
