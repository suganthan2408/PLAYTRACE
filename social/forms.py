from django import forms
from social.models import UserProfile
from user.forms import apply_bootstrap


class ProfileEditForm(forms.ModelForm):
    class Meta:
        model = UserProfile
        fields = (
            "avatar",
            "banner",
            "bio",
            "location",
            "website",
            "gaming_tags",
            "presence",
            "profile_visibility",
            "activity_visibility",
        )
        widgets = {
            "bio": forms.Textarea(attrs={"rows": 3}),
            "gaming_tags": forms.TextInput(
                attrs={"placeholder": "FPS, RPG, Speedrun, ..."}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)
        self.fields["avatar"].required = False
        self.fields["banner"].required = False
        self.fields["website"].required = False
        self.fields["location"].required = False
        self.fields["gaming_tags"].required = False
        self.fields["bio"].required = False
