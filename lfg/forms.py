from django import forms
from django.apps import apps
from django.utils import timezone

from lfg.models import LFGListing, LFGReport
from user.forms import apply_bootstrap


class LFGListingForm(forms.ModelForm):
    class Meta:
        model = LFGListing
        fields = (
            "game", "title", "description", "region", "language",
            "skill_level", "preferred_role", "max_players", "expires_at",
        )
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "expires_at": forms.DateTimeInput(
                attrs={"type": "datetime-local"},
                format="%Y-%m-%dT%H:%M",
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        Game = apps.get_model("playtrace_admin", "Game")
        self.fields["game"].queryset = Game.objects.published().order_by("title")
        self.fields["description"].required = False
        self.fields["region"].required = False
        self.fields["language"].required = False
        self.fields["preferred_role"].required = False
        apply_bootstrap(self)

    def clean_expires_at(self):
        expires_at = self.cleaned_data["expires_at"]
        if expires_at <= timezone.now():
            raise forms.ValidationError("Listing expiry must be in the future.")
        return expires_at


class LFGRequestForm(forms.Form):
    message = forms.CharField(
        max_length=300,
        required=False,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "Add a short message"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)


class LFGReportForm(forms.ModelForm):
    class Meta:
        model = LFGReport
        fields = ("reason", "details")
        widgets = {"details": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["details"].required = False
        apply_bootstrap(self)