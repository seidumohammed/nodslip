from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError

from .models import Department, Person
from .services import setting_up

TRIES = 10
MINUTES = 5


SLOW_DOWN = f"Too many wrong passwords. Try again in {MINUTES} minutes."


def tries_key(email):
    return f"sign-in:{email}"


def count_wrong(key):
    cache.add(key, 0, MINUTES * 60)
    cache.incr(key)


class SignInForm(AuthenticationForm):
    """Sign-in with a limit on wrong passwords for each account."""

    error_messages = AuthenticationForm.error_messages | {
        "invalid_login": "That email and password do not match.",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, label_suffix="", **kwargs)
        self.fields["username"].label = "Email"
        self.fields["username"].widget.input_type = "email"

    def clean_username(self):
        return self.cleaned_data["username"].strip().lower()

    def clean(self):
        key = tries_key(self.cleaned_data.get("username", ""))
        if cache.get(key, 0) >= TRIES:
            raise ValidationError(SLOW_DOWN)
        try:
            cleaned = super().clean()
        except ValidationError:
            count_wrong(key)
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


def who_can_hold_posts(viewer, *leave_out):
    """Administrators may choose themselves only while setting up."""
    if not setting_up(viewer.company_id):
        leave_out += (viewer,)
    return others(viewer, *leave_out)


class PlainForm(forms.Form):
    """Labels without a colon and short messages, as elsewhere."""

    use_required_attribute = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, label_suffix="", **kwargs)
        for field in self.fields.values():
            field.error_messages["required"] = "Fill this in."


def words(label, longest, complete, **more):
    """A short text. Browsers can fill in what they already know."""
    return forms.CharField(
        label=label,
        max_length=longest,
        widget=forms.TextInput(attrs={"autocomplete": complete}),
        **more,
    )


def new_password(label, **more):
    return forms.CharField(
        label=label,
        strip=False,
        max_length=128,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        **more,
    )


class PasswordForm(PlainForm):
    """A new password, typed twice."""

    password = new_password("Password", help_text="At least 10 characters.")
    again = new_password("Password again")

    def owner(self, typed):
        """Whose it is. It must not look like their name or email."""
        return Person(
            email=typed.get("email", ""), name=typed.get("person", "")
        )

    def clean(self):
        cleaned = super().clean()
        password = cleaned.get("password")
        if password:
            try:
                validate_password(password, self.owner(cleaned))
            except ValidationError as error:
                self.add_error("password", error)
        if password and "again" in cleaned and cleaned["again"] != password:
            self.add_error("again", "This is not the same password.")
        return cleaned


class CurrentPasswordForm(PlainForm):
    """Asks again, in case someone left their screen open.

    Wrong answers count together with those on the sign-in page.
    """

    current = forms.CharField(
        label="Your password now",
        strip=False,
        max_length=128,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )

    def __init__(self, person, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.person = person

    def clean_current(self):
        key = tries_key(self.person.email)
        if cache.get(key, 0) >= TRIES:
            raise ValidationError(SLOW_DOWN)
        if not self.person.check_password(self.cleaned_data["current"]):
            count_wrong(key)
            raise ValidationError("This is not your password.")
        cache.delete(key)
        return self.cleaned_data["current"]


class NewPasswordForm(PasswordForm):
    def __init__(self, person, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.person = person

    def owner(self, typed):
        return self.person


class ChangePasswordForm(CurrentPasswordForm, PasswordForm):
    field_order = ["current", "password", "again"]

    def __init__(self, person, *args, **kwargs):
        super().__init__(person, *args, **kwargs)
        self.fields["password"].label = "New password"
        self.fields["again"].label = "New password again"

    def owner(self, typed):
        return self.person


class CloseForm(CurrentPasswordForm):
    name = words("Type the company name", 120, "off")
    field_order = ["name", "current"]

    def clean_name(self):
        name = self.cleaned_data["name"]
        if name.casefold() != self.person.company.name.casefold():
            raise ValidationError("This is not the name of the company.")
        return name


class JoinForm(PasswordForm):
    def __init__(self, invitation, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.invitation = invitation

    def owner(self, typed):
        return Person(email=self.invitation.email, name=self.invitation.name)


class SignUpForm(PasswordForm):
    company = words("Company name", 120, "organization")
    department = words(
        "Your department",
        80,
        "off",
        help_text="You can add the others later.",
    )
    person = words("Your name", 120, "name")
    job_title = words("Your job title", 120, "organization-title")
    email = forms.EmailField(
        label="Email",
        widget=forms.EmailInput(attrs={"autocomplete": "username"}),
    )
    field_order = [
        "company",
        "department",
        "person",
        "job_title",
        "email",
        "password",
        "again",
    ]

    def clean_email(self):
        return self.cleaned_data["email"].lower()


class ForgotForm(PlainForm):
    email = forms.EmailField(
        max_length=254,
        widget=forms.EmailInput(attrs={"autocomplete": "username"}),
    )


class DepartmentForm(PlainForm):
    name = words("Name", 80, "off")


class DetailsForm(PlainForm):
    name = words("Name", 120, "off")
    job_title = words("Job title", 120, "off")
    department = forms.ModelChoiceField(
        None, label="Department", empty_label="Choose a department"
    )

    def __init__(self, viewer, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].queryset = Department.objects.filter(
            company_id=viewer.company_id
        ).order_by("name")


class InviteForm(DetailsForm):
    email = forms.EmailField(
        label="Email",
        help_text="They sign in with this.",
        widget=forms.EmailInput(attrs={"autocomplete": "off"}),
    )
    manager = PersonField(
        None,
        label="Manager",
        empty_label="Nobody yet",
        required=False,
        help_text="Agrees to what they ask for.",
    )
    field_order = ["name", "email", "job_title", "department", "manager"]

    def __init__(self, viewer, *args, **kwargs):
        super().__init__(viewer, *args, **kwargs)
        self.fields["manager"].queryset = who_can_hold_posts(viewer)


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
        self.fields["successor"].queryset = who_can_hold_posts(viewer, person)


class AppointForm(PlainForm):
    person = PersonField(None, label="Person", empty_label="Choose a person")

    def __init__(self, viewer, *args, holder=None, **kwargs):
        super().__init__(*args, initial={"person": holder}, **kwargs)
        self.fields["person"].queryset = who_can_hold_posts(viewer)
