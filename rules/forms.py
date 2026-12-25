from django import forms

from people.forms import PlainForm
from spending.forms import AmountField

from .starting import LARGE, MIDDLE, SMALL, starting_rules


class StartForm(PlainForm):
    """Three limits and three choices. The rest is fixed for now."""

    small = AmountField(
        label="Small, in cedis (GH₵)",
        initial=SMALL,
        help_text="Up to this, only the manager is asked.",
    )
    middle = AmountField(
        label="Medium, in cedis (GH₵)",
        initial=MIDDLE,
        help_text="Up to this, the department head is asked too.",
    )
    large = AmountField(
        label="Large, in cedis (GH₵)",
        initial=LARGE,
        help_text="Up to this, the finance lead is asked too. Above it,"
        " the finance director and the chief executive are asked instead.",
    )
    software = forms.BooleanField(
        label="Ask the IT lead about all software", required=False
    )
    new_supplier = forms.BooleanField(
        label="Above the small limit, ask the finance lead about suppliers"
        " you have not used before",
        initial=True,
        required=False,
    )
    two_people = forms.BooleanField(
        label="Above the medium limit, always ask two different people",
        initial=True,
        required=False,
    )

    def clean(self):
        cleaned = super().clean()
        small, middle, large = map(cleaned.get, ("small", "middle", "large"))
        if small and middle and middle <= small:
            self.add_error("middle", "This must be more than the small limit.")
        if middle and large and large <= middle:
            self.add_error("large", "This must be more than the medium limit.")
        return cleaned

    def chosen(self):
        """The rules, and the limit above which two must agree."""
        values = dict(self.cleaned_data)
        two_people = values.pop("two_people")
        return starting_rules(**values), (
            values["middle"] if two_people else None
        )
