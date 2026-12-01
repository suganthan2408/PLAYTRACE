from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.core.exceptions import ValidationError

from admin.models import BugReport, Game
from user.models import User


def apply_bootstrap(form):
    for field in form.fields.values():
        widget = field.widget
        if getattr(widget, "input_type", None) == "hidden":
            continue
        extra = "form-check-input" if isinstance(widget, forms.CheckboxInput) else (
            "form-select" if isinstance(widget, (forms.Select, forms.SelectMultiple)) else "form-control"
        )
        current = widget.attrs.get("class", "")
        if extra not in current.split():
            widget.attrs["class"] = f"{current} {extra}".strip()


class RegisterForm(UserCreationForm):
    email = forms.EmailField()

    class Meta:
        model = User
        fields = ("username", "email", "first_name", "last_name")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)
        autocomplete = {
            "username": "username",
            "email": "email",
            "first_name": "given-name",
            "last_name": "family-name",
            "password1": "new-password",
            "password2": "new-password",
        }
        for field_name, value in autocomplete.items():
            self.fields[field_name].widget.attrs["autocomplete"] = value

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        user.role = User.Role.USER
        if commit:
            user.save()
        return user


class EmailVerificationAuthenticationForm(AuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if user.role == User.Role.USER and user.email_verified_at is None:
            raise ValidationError(
                "Verify your email address before signing in. You can resend the "
                "verification email below.",
                code="email_unverified",
            )


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ("first_name", "last_name", "email", "bio")
        widgets = {
            "bio": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)


class BugReportForm(forms.ModelForm):
    game = forms.ModelChoiceField(queryset=Game.objects.none(), label="Game")

    class Meta:
        model = BugReport
        fields = (
            "game",
            "title",
            "description",
            "bug_type",
            "severity",
            "affected_version",
            "expected_behavior",
            "actual_behavior",
            "reproduction_steps",
            "device",
            "operating_system",
            "environment_info",
            "evidence",
            "video",
        )
        widgets = {
            "expected_behavior": forms.Textarea(attrs={"rows": 3}),
            "actual_behavior": forms.Textarea(attrs={"rows": 3}),
            "description": forms.Textarea(attrs={"rows": 4}),
            "reproduction_steps": forms.Textarea(attrs={"rows": 4}),
            "environment_info": forms.TextInput(
                attrs={"placeholder": "Additional environment details"},
            ),
            "device": forms.TextInput(attrs={"placeholder": "PC, console, or device model"}),
            "operating_system": forms.TextInput(attrs={"placeholder": "Windows 11, Android 14, ..."}),
            "affected_version": forms.TextInput(attrs={"placeholder": "Game version where the issue occurred"}),
        }

    def __init__(self, *args, user, selected_game=None, **kwargs):
        super().__init__(*args, **kwargs)
        games = Game.objects.published().filter(owners__user=user).distinct()
        if selected_game is not None:
            games = games.filter(pk=selected_game.pk)
            self.fields["game"].widget = forms.HiddenInput()
            self.initial["game"] = selected_game
        self.fields["game"].queryset = games.order_by("title")
        self.fields["bug_type"].required = False
        self.fields["affected_version"].required = False
        self.fields["device"].required = False
        self.fields["operating_system"].required = False
        self.fields["expected_behavior"].required = False
        self.fields["actual_behavior"].required = False
        apply_bootstrap(self)
