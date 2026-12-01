from django import forms
from django.db.models import Q

from social.models import Friendship
from shorts.models import Short
from user.forms import apply_bootstrap
from user.models import User


def _friend_ids(user):
    return Friendship.objects.filter(Q(user_a=user) | Q(user_b=user)).values_list(
        "user_a_id", "user_b_id",
    )


class PartyRoomForm(forms.Form):
    name = forms.CharField(max_length=80)
    description = forms.CharField(max_length=400, required=False, widget=forms.Textarea(attrs={"rows": 3}))
    visibility = forms.ChoiceField(choices=(
        ("PRIVATE", "Private, invite only"),
        ("PUBLIC", "Public, anyone can join"),
    ))
    max_members = forms.IntegerField(min_value=2, max_value=20, initial=6)
    invitees = forms.ModelMultipleChoiceField(
        queryset=User.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs={"size": 6}),
    )

    def __init__(self, *args, host, **kwargs):
        super().__init__(*args, **kwargs)
        friend_pairs = _friend_ids(host)
        friend_user_ids = set()
        for user_a_id, user_b_id in friend_pairs:
            friend_user_ids.add(user_b_id if user_a_id == host.pk else user_a_id)
        self.fields["invitees"].queryset = User.objects.filter(
            pk__in=friend_user_ids,
            is_active=True,
        ).order_by("username")
        apply_bootstrap(self)


class PartyInviteForm(forms.Form):
    invitee = forms.ModelChoiceField(queryset=User.objects.none())

    def __init__(self, *args, host, **kwargs):
        super().__init__(*args, **kwargs)
        friend_user_ids = set()
        for user_a_id, user_b_id in _friend_ids(host):
            friend_user_ids.add(user_b_id if user_a_id == host.pk else user_a_id)
        self.fields["invitee"].queryset = User.objects.filter(
            pk__in=friend_user_ids,
            is_active=True,
        ).order_by("username")
        apply_bootstrap(self)


class WatchTogetherForm(forms.Form):
    short = forms.ModelChoiceField(queryset=Short.objects.none(), label="Published Short")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["short"].queryset = Short.objects.filter(
            is_published=True,
            moderation_status=Short.ModerationStatus.CLEAR,
            creator__is_active=True,
        ).filter(
            Q(creator__creator_channel__isnull=True)
            | Q(
                creator__creator_channel__is_active=True,
                creator__creator_channel__user__is_active=True,
            ),
        ).select_related(
            "creator", "game",
        ).order_by("-created_at")
        apply_bootstrap(self)