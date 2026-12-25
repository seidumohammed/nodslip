from django import forms

from people.forms import PlainForm
from people.models import ADDED_ROLES, Department, Role
from spending.categories import Category
from spending.forms import AmountField
from spending.money import readable

from .matching import Rule
from .starting import LARGE, MIDDLE, SMALL, starting_rules


class StartForm(PlainForm):
    """Three limits and three choices. The editor can do the rest."""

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


MOST_RULES = 30


class RuleForm(PlainForm):
    """One rule. Everything that is left open matches anything."""

    role = forms.ChoiceField(
        label="Ask",
        choices=[
            ("", "Choose who"),
            *[(r.value, r.label) for r in Role if r not in ADDED_ROLES],
        ],
        required=False,
    )
    above = AmountField(label="Above (GH₵)", required=False)
    up_to = AmountField(label="Up to (GH₵)", required=False)
    category = forms.ChoiceField(
        label="Type",
        choices=[("", "Any type"), *Category.choices],
        required=False,
    )
    department = forms.ModelChoiceField(
        Department.objects.none(),
        label="Department",
        empty_label="Any department",
        required=False,
    )
    new_supplier = forms.BooleanField(
        label="Only for suppliers you have not used before", required=False
    )

    def __init__(self, *args, departments, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].queryset = departments

    def clean(self):
        cleaned = super().clean()
        role, above, up_to = map(cleaned.get, ("role", "above", "up_to"))
        if not role and any(cleaned.values()):
            self.add_error("role", "Choose who to ask.")
        if above and up_to and up_to <= above:
            self.add_error("up_to", "This must be more than “above”.")
        return cleaned

    def rule(self):
        """The rule, or nothing if the row was left empty."""
        typed = dict(self.cleaned_data)
        if not typed["role"]:
            return None
        department = typed.pop("department")
        return Rule(**typed, department=department and department.pk)


class RulesForm(PlainForm):
    """All the rules of a new version, and the version it began from.

    The rows are plain fields such as "2-above". Adding or removing one
    is a button that sends the whole form, so it works without
    JavaScript, and nothing is saved before the rules are published.
    """

    based_on = forms.IntegerField(widget=forms.HiddenInput)
    rows = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    two_people_above = AmountField(
        label="Always ask two different people above (GH₵)",
        help_text="Leave this empty if one person may be enough.",
        required=False,
    )

    def __init__(self, typed, company_id):
        super().__init__(typed)
        departments = Department.objects.filter(
            company_id=company_id
        ).order_by("name")
        self.rules = [
            RuleForm(typed, prefix=str(row), departments=departments)
            for row in range(count_rows(typed))
        ]

    def is_valid(self):
        # First the whole, because it may add errors to the rows.
        whole = super().is_valid()
        return all([whole, *[form.is_valid() for form in self.rules]])

    def clean(self):
        cleaned = super().clean()
        if all(form.is_valid() for form in self.rules):
            chosen = [form.rule() for form in self.rules]
            seen = set()
            for form, rule in zip(self.rules, chosen, strict=True):
                if rule in seen:
                    form.add_error("role", "This rule is here twice.")
                elif rule:
                    seen.add(rule)
        return cleaned

    def chosen(self):
        rules = [form.rule() for form in self.rules]
        return (
            [rule for rule in rules if rule],
            self.cleaned_data["two_people_above"],
        )


def count_rows(typed):
    try:
        return min(max(int(typed.get("rows", 0)), 0), MOST_RULES)
    except ValueError:
        return 0


def as_typed(rule_set):
    """A published version, as if someone had typed it in the form."""
    limit = rule_set.two_people_above
    typed = {
        "based_on": rule_set.version,
        "two_people_above": readable(limit) if limit else "",
    }
    rows = []
    for rule in rule_set.parsed():
        row = rule.as_dict()
        for name in ("above", "up_to"):
            if name in row:
                row[name] = readable(row[name])
        rows.append(row)
    return typed | from_rows(rows)


def to_rows(typed):
    """The rows of a sent form, as separate dictionaries."""
    return [
        {
            name: typed.get(f"{row}-{name}", "")
            for name in RuleForm.base_fields
            if f"{row}-{name}" in typed
        }
        for row in range(count_rows(typed))
    ]


def from_rows(rows):
    return {"rows": len(rows)} | {
        f"{number}-{name}": value
        for number, row in enumerate(rows)
        for name, value in row.items()
    }


def with_rows(typed, rows):
    """The same form with other rows. Used to add and remove one."""
    kept = {
        name: typed.get(name, "") for name in ("based_on", "two_people_above")
    }
    return kept | from_rows(rows)


class NoteForm(PlainForm):
    note = forms.CharField(
        label="What changes, and why?",
        max_length=300,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Everyone in the company can read this.",
    )


class MoveForm(PlainForm):
    version = forms.IntegerField(widget=forms.HiddenInput)
    why = forms.CharField(
        label="Why do these move?",
        max_length=300,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="The person asking and everyone who can open the request"
        " will see this.",
    )
