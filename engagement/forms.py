from django import forms
from django.utils import timezone

from admin.models import Build, Game
from engagement.models import CompatibilityReport, GameIncident, PlaytestCampaign, RoadmapItem
from engagement.permissions import managed_games
from user.forms import apply_bootstrap


class PlaytestCampaignForm(forms.ModelForm):
    game = forms.ModelChoiceField(queryset=Game.objects.none())
    build = forms.ModelChoiceField(queryset=Build.objects.none())

    class Meta:
        model = PlaytestCampaign
        fields = (
            "game", "build", "title", "description", "max_testers",
            "status", "opens_at", "closes_at",
        )
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
            "opens_at": forms.DateTimeInput(attrs={"type": "datetime-local"}),
            "closes_at": forms.DateTimeInput(attrs={"type": "datetime-local"}),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        games = managed_games(user)
        self.fields["game"].queryset = games
        self.fields["build"].queryset = Build.objects.filter(
            game__in=games,
            status=Build.Status.APPROVED,
        ).exclude(artifact="")
        apply_bootstrap(self)

    def clean(self):
        cleaned = super().clean()
        game = cleaned.get("game")
        build = cleaned.get("build")
        if game and build and build.game_id != game.pk:
            self.add_error("build", "Choose an approved build belonging to this game.")
        if cleaned.get("status") == PlaytestCampaign.Status.OPEN and build and (
            build.status != Build.Status.APPROVED or not build.artifact
        ):
            self.add_error("build", "Only approved builds with an uploaded artifact can be tested.")
        opens_at = cleaned.get("opens_at")
        closes_at = cleaned.get("closes_at")
        if opens_at and closes_at and closes_at <= opens_at:
            self.add_error("closes_at", "The campaign must close after it opens.")
        if cleaned.get("status") == PlaytestCampaign.Status.OPEN and closes_at and closes_at <= timezone.now():
            self.add_error("closes_at", "An open campaign must close in the future.")
        return cleaned


class RoadmapItemForm(forms.ModelForm):
    class Meta:
        model = RoadmapItem
        fields = ("title", "description")
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)


class GameIncidentForm(forms.ModelForm):
    class Meta:
        model = GameIncident
        fields = ("title", "details", "severity")
        widgets = {"details": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)


class CompatibilityReportForm(forms.ModelForm):
    class Meta:
        model = CompatibilityReport
        fields = ("platform", "outcome", "accessibility_notes")
        widgets = {"accessibility_notes": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)
