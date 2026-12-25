from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.core.cache import cache
from django.core.exceptions import ValidationError

from .models import Person

TRIES = 10
MINUTES = 5


class SignInForm(AuthenticationForm):
    """Sign-in with a limit on wrong passwords for each account."""

    error_messages = AuthenticationForm.error_messages | {
        "invalid_login": "That email and password do not match.",
        "slow_down": (
            f"Too many wrong passwords. Try again in {MINUTES} minutes."
        ),
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, label_suffix="", **kwargs)
        self.fields["username"].label = "Email"
        self.fields["username"].widget.input_type = "email"

    def clean_username(self):
        return self.cleaned_data["username"].strip().lower()

    def clean(self):
        key = f"sign-in:{self.cleaned_data.get('username', '')}"
        if cache.get(key, 0) >= TRIES:
            raise ValidationError(self.error_messages["slow_down"])
        try:
            cleaned = super().clean()
        except ValidationError:
            cache.add(key, 0, MINUTES * 60)
            cache.incr(key)
            raise
        cache.delete(key)
        return cleaned


class PersonField(forms.ModelChoiceField):
    def label_from_instance(self, person):
        return f"{person.name}, {person.job_title}"


def others(viewer, *leave_out):
    """Colleagues to choose from. The server checks the choice too."""
    return (
        Person.objects.filter(company_id=viewer.company_id, is_active=True)
        .exclude(pk__in=[person.pk for person in leave_out])
        .order_by("name")
    )


class PlainForm(forms.Form):
    """Labels without a colon and short messages, as elsewhere."""

    use_required_attribute = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, label_suffix="", **kwargs)
        for field in self.fields.values():
            field.error_messages["required"] = "Fill this in."


def day(label):
    return forms.DateField(
        label=label,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )


class DeputyForm(PlainForm):
    deputy = PersonField(
        None, label="Who can answer?", empty_label="Choose a person"
    )
    starts_on = day("First day")
    ends_on = day("Last day")

    def __init__(self, person, viewer, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["deputy"].queryset = others(viewer, person, viewer)


class LeaveForm(PlainForm):
    successor = PersonField(
        None,
        label="Who takes over?",
        empty_label="Nobody yet",
        required=False,
        help_text="They get the team and every role this person holds.",
    )

    def __init__(self, person, viewer, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["successor"].queryset = others(viewer, person, viewer)


class AppointForm(PlainForm):
    person = PersonField(None, label="Person", empty_label="Choose a person")

    def __init__(self, viewer, *args, holder=None, **kwargs):
        super().__init__(*args, initial={"person": holder}, **kwargs)
        self.fields["person"].queryset = others(viewer, viewer)
