from django import forms
from shorts.models import Short, ShortComment
from streams.models import CreatorChannel
from user.forms import apply_bootstrap


class ShortUploadForm(forms.ModelForm):
    creator_channel = forms.ModelChoiceField(
        queryset=CreatorChannel.objects.none(),
        label="Creator channel",
    )

    class Meta:
        model = Short
        fields = (
            "creator_channel", "title", "description", "video", "thumbnail", "hashtags",
        )
        widgets = {
            "description": forms.Textarea(attrs={"rows": 2}),
            "hashtags": forms.TextInput(attrs={"placeholder": "#gaming #fps #highlight"}),
        }

    def __init__(self, *args, channels=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["creator_channel"].queryset = channels or CreatorChannel.objects.none()
        if channels is not None and channels.count() == 1:
            self.fields["creator_channel"].initial = channels.first()
        # Add game field lazily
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
        self.fields["hashtags"].required = False


class ShortEditForm(forms.ModelForm):
    class Meta:
        model = Short
        fields = ("title", "description", "video", "thumbnail", "hashtags", "game")
        widgets = {
            "description": forms.Textarea(attrs={"rows": 2}),
            "hashtags": forms.TextInput(attrs={"placeholder": "#gaming #fps #highlight"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from django.apps import apps
        Game = apps.get_model("playtrace_admin", "Game")
        self.fields["game"].queryset = Game.objects.filter(
            is_published=True,
        ).order_by("title")
        self.fields["game"].required = False
        self.fields["video"].required = False
        self.fields["video"].help_text = "Optional replacement video; MP4 or WebM, up to 100 MB."
        self.fields["thumbnail"].required = False
        apply_bootstrap(self)


class ShortCommentForm(forms.ModelForm):
    class Meta:
        model = ShortComment
        fields = ("body",)
        widgets = {"body": forms.Textarea(attrs={"rows": 2, "placeholder": "Add a comment..."})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)
