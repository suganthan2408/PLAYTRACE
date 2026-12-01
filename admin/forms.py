from decimal import Decimal

from django import forms

from admin.models import (
    BugComment,
    BugReport,
    Build,
    Game,
    PatchNote,
    Release,
)
from admin.workflow import ADMIN_STATUS_CHOICES, ALLOWED_STATUS_TRANSITIONS
from user.forms import apply_bootstrap
from user.models import User


class GameForm(forms.ModelForm):
    class Meta:
        model = Game
        fields = (
            "title",
            "slug",
            "description",
            "genre",
            "version",
            "system_requirements",
            "play_url",
            "access_type",
            "price",
            "sales_enabled",
            "cover",
            "is_published",
            "is_archived",
        )
        widgets = {
            "description": forms.Textarea(attrs={"rows": 5}),
            "system_requirements": forms.Textarea(attrs={"rows": 4}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)
        self.fields["is_published"].help_text = "Published games appear in the public store."
        self.fields["is_archived"].help_text = "Archived games are hidden from the storefront."
        self.fields["play_url"].help_text = (
            "Optional external play or download URL. PlayTrace does not host game files."
        )
        self.fields["price"].help_text = "Price in INR. Use 0.00 for free demo access."
        self.fields["price"].required = False
        self.fields["sales_enabled"].help_text = (
            "Enable Buy Now for this game. A price greater than zero is required."
        )
        self.fields["system_requirements"].required = False
        self.fields["play_url"].required = False
        self.fields["is_archived"].required = False
        self.fields["genre"].required = False
        self.fields["version"].required = False
        self.fields["access_type"].required = False
        self.fields["access_type"].initial = Game.AccessType.DEMO

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("price") is None:
            cleaned["price"] = self.instance.price or Decimal("0.00")
        if cleaned.get("is_archived"):
            cleaned["is_published"] = False
        if not cleaned.get("access_type"):
            cleaned["access_type"] = Game.AccessType.DEMO
        if cleaned.get("access_type") == Game.AccessType.URL and not cleaned.get("play_url"):
            self.add_error("play_url", "Provide a play URL when access type is a configured URL.")
        return cleaned


class AccountForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ("first_name", "last_name", "email", "role", "is_active")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)


class BugTriageForm(forms.ModelForm):
    class Meta:
        model = BugReport
        fields = ("severity", "priority", "developer", "status", "rejection_reason")
        widgets = {"rejection_reason": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["developer"].queryset = User.objects.filter(
            role=User.Role.DEVELOPER, is_active=True,
        ).order_by("username")
        self.fields["developer"].required = False
        apply_bootstrap(self)
        allowed = set(ADMIN_STATUS_CHOICES)
        if self.instance.pk:
            allowed.add(self.instance.status)
        self.fields["status"].choices = tuple(
            choice for choice in BugReport.Status.choices if choice[0] in allowed
        )
        self.fields["rejection_reason"].required = False
        self.fields["rejection_reason"].help_text = (
            "Required when rejecting a report as invalid or duplicate."
        )

    def clean_developer(self):
        developer = self.cleaned_data["developer"]
        if developer and developer.role != User.Role.DEVELOPER:
            raise forms.ValidationError("Choose an active developer account.")
        if developer and not developer.is_active:
            raise forms.ValidationError("Inactive accounts cannot be assigned bugs.")
        return developer

    def clean(self):
        cleaned = super().clean()
        status = cleaned.get("status")
        current = self.instance.status
        if status and status not in ALLOWED_STATUS_TRANSITIONS.get(current, set()):
            self.add_error(
                "status",
                f"Status cannot change from {self.instance.get_status_display()} to that value.",
            )
        if status == BugReport.Status.CLOSED and current != BugReport.Status.VERIFIED:
            if not (cleaned.get("rejection_reason") or "").strip():
                self.add_error(
                    "rejection_reason",
                    "Provide a reason when rejecting or closing a report that has not passed QA.",
                )
        return cleaned


class CommentForm(forms.ModelForm):
    body = forms.CharField(
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Add a comment"}),
    )

    class Meta:
        model = BugComment
        fields = ("body",)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)


class QAReviewForm(forms.Form):
    decision = forms.ChoiceField(choices=(("PASS", "Pass"), ("FAIL", "Fail")))
    feedback = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 4}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)


class BuildForm(forms.ModelForm):
    class Meta:
        model = Build
        fields = ("game", "bug", "version", "artifact")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["bug"].required = False


class ReleaseForm(forms.ModelForm):
    class Meta:
        model = Release
        fields = ("game", "version")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)


class PatchNoteForm(forms.ModelForm):
    class Meta:
        model = PatchNote
        fields = ("title", "content")
        widgets = {"content": forms.Textarea(attrs={"rows": 5})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)


class ScreenshotForm(forms.Form):
    image = forms.ImageField()
    caption = forms.CharField(max_length=120, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)
