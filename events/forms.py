from django import forms
from django.apps import apps
from django.utils import timezone

from events.models import GameEvent
from user.forms import apply_bootstrap


class GameEventForm(forms.ModelForm):
    class Meta:
        model = GameEvent
        fields = (
            "title", "slug", "description", "kind", "game",
            "starts_at", "ends_at", "capacity", "registration_open",
        )
        widgets = {
            "description": forms.Textarea(attrs={"rows": 5}),
            "starts_at": forms.DateTimeInput(
                attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M",
            ),
            "ends_at": forms.DateTimeInput(
                attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M",
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        Game = apps.get_model("playtrace_admin", "Game")
        self.fields["game"].queryset = Game.objects.filter(is_published=True).order_by("title")
        self.fields["game"].required = False
        self.fields["slug"].required = False
        self.fields["ends_at"].required = False
        self.fields["capacity"].required = False
        apply_bootstrap(self)

    def clean(self):
        cleaned_data = super().clean()
        starts_at = cleaned_data.get("starts_at")
        ends_at = cleaned_data.get("ends_at")
        if starts_at and ends_at and ends_at <= starts_at:
            self.add_error("ends_at", "The event end must be after its start.")
        return cleaned_data


class TournamentMatchScheduleForm(forms.Form):
    scheduled_at = forms.DateTimeField(
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)

    def clean_scheduled_at(self):
        scheduled_at = self.cleaned_data["scheduled_at"]
        if scheduled_at <= timezone.now():
            raise forms.ValidationError("Match time must be in the future.")
        return scheduled_at