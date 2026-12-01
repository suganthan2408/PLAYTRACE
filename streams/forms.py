from django import forms
from django.utils.text import slugify
from streams.models import CreatorChannel, LiveSession
from user.forms import apply_bootstrap
from user.models import User


class CreatorChannelForm(forms.ModelForm):
    class Meta:
        model = CreatorChannel
        fields = ("name", "slug", "bio", "avatar", "banner", "tags")
        widgets = {"bio": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)
        self.fields["slug"].required = False
        self.fields["bio"].required = False
        self.fields["avatar"].required = False
        self.fields["banner"].required = False
        self.fields["tags"].required = False

    def clean(self):
        cleaned_data = super().clean()
        if not cleaned_data.get("slug"):
            base_slug = slugify(cleaned_data.get("name", ""))[:110]
            if not base_slug:
                self.add_error("name", "Enter a channel name that can be used in a URL.")
                return cleaned_data
            candidate = base_slug
            suffix = 2
            while CreatorChannel.objects.filter(slug=candidate).exists():
                candidate = f"{base_slug[:108]}-{suffix}"
                suffix += 1
            cleaned_data["slug"] = candidate
        return cleaned_data


class CreatorCollaboratorForm(forms.Form):
    collaborator = forms.ModelChoiceField(
        queryset=User.objects.none(),
        label="Player account",
    )

    def __init__(self, *args, channel=None, **kwargs):
        super().__init__(*args, **kwargs)
        if channel is not None:
            self.fields["collaborator"].queryset = User.objects.filter(
                role=User.Role.USER,
                is_active=True,
                is_superuser=False,
            ).exclude(
                pk=channel.user_id,
            ).exclude(
                managed_creator_channels=channel,
            ).order_by("username")
        apply_bootstrap(self)


class LiveSessionForm(forms.ModelForm):
    channel = forms.ModelChoiceField(
        queryset=CreatorChannel.objects.none(),
        required=False,
        label="Creator channel",
    )

    class Meta:
        model = LiveSession
        fields = (
            "title", "description", "thumbnail",
            "provider", "stream_url",
            "scheduled_at", "category", "tags", "is_mature",
        )
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "scheduled_at": forms.DateTimeInput(
                attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"
            ),
        }

    def __init__(self, *args, channels=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["channel"].queryset = channels or CreatorChannel.objects.none()
        if self.instance.pk and self.instance.channel_id:
            self.fields["channel"].initial = self.instance.channel_id
        if channels is not None and channels.count() == 1:
            self.fields["channel"].initial = self.fields["channel"].initial or channels.first()
        apply_bootstrap(self)
        # Add game field lazily so admin.Game is already loaded
        from django.apps import apps
        Game = apps.get_model("playtrace_admin", "Game")
        self.fields["game"] = forms.ModelChoiceField(
            queryset=Game.objects.filter(is_published=True).order_by("title"),
            required=False,
            label="Associated game",
        )
        apply_bootstrap(self)
        self.fields["description"].required = False
        self.fields["thumbnail"].required = False
        self.fields["stream_url"].required = False
        self.fields["scheduled_at"].required = False
        self.fields["category"].required = False
        self.fields["tags"].required = False
