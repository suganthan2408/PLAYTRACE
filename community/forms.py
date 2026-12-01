from django import forms
from django.utils import timezone
from community.models import (
    ChannelMessage,
    GamingServer,
    ModerationReport,
    ServerChannel,
    ServerRole,
)
from user.forms import apply_bootstrap


class ServerCreateForm(forms.ModelForm):
    class Meta:
        model = GamingServer
        fields = ("name", "slug", "description", "icon", "banner", "category", "is_public", "rules")
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "rules": forms.Textarea(attrs={"rows": 4}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)
        self.fields["slug"].required = False
        self.fields["icon"].required = False
        self.fields["banner"].required = False
        self.fields["rules"].required = False
        self.fields["description"].required = False


class ServerEditForm(ServerCreateForm):
    pass


class ServerChannelForm(forms.ModelForm):
    class Meta:
        model = ServerChannel
        fields = ("name", "kind", "topic", "is_private", "slowmode_seconds")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)


class ServerRoleForm(forms.ModelForm):
    color = forms.RegexField(
        regex=r"^#[0-9A-Fa-f]{6}$",
        error_messages={"invalid": "Enter a six-digit hex color such as #7192ff."},
    )

    class Meta:
        model = ServerRole
        fields = (
            "name", "color", "can_manage_channels", "can_manage_members",
            "can_moderate", "can_view_audit_log", "can_send_messages", "position",
        )

    def __init__(self, *args, actor_rank, **kwargs):
        self.actor_rank = actor_rank
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)

    def clean_position(self):
        position = self.cleaned_data["position"]
        if position >= self.actor_rank:
            raise forms.ValidationError("A role must be below your own role.")
        return position


class MemberRoleForm(forms.Form):
    role = forms.ModelChoiceField(
        queryset=ServerRole.objects.none(),
        required=False,
        empty_label="Default access",
    )

    def __init__(self, *args, roles, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["role"].queryset = roles
        apply_bootstrap(self)


class ChannelMessageForm(forms.ModelForm):
    class Meta:
        model = ChannelMessage
        fields = ("body",)
        widgets = {"body": forms.Textarea(attrs={"rows": 2, "placeholder": "Message #channel"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)


class ServerInviteForm(forms.Form):
    max_uses = forms.IntegerField(
        min_value=0,
        initial=0,
        required=False,
        help_text="0 means unlimited",
    )
    expires_at = forms.DateTimeField(
        required=False,
        widget=forms.DateTimeInput(
            attrs={"type": "datetime-local"},
            format="%Y-%m-%dT%H:%M",
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)

    def clean_expires_at(self):
        expires_at = self.cleaned_data.get("expires_at")
        if expires_at and expires_at <= timezone.now():
            raise forms.ValidationError("Invite expiry must be in the future.")
        return expires_at


class ModerationReportForm(forms.ModelForm):
    class Meta:
        model = ModerationReport
        fields = ("reason", "details")
        widgets = {"details": forms.Textarea(attrs={"rows": 3, "maxlength": 500})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        apply_bootstrap(self)
