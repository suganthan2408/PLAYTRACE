from django.core.exceptions import PermissionDenied
from django.db.models import Q

from streams.models import CreatorChannel
from user.models import User


def managed_creator_channels(user):
    if not user.is_authenticated or not user.is_active or user.role != User.Role.USER:
        return CreatorChannel.objects.none()
    return CreatorChannel.objects.filter(
        is_active=True,
        user__is_active=True,
    ).filter(
        Q(user=user) | Q(collaborators=user),
    ).distinct()


def can_manage_creator_channel(user, channel):
    return bool(
        user.is_authenticated
        and user.is_active
        and user.role == User.Role.USER
        and channel.is_active
        and channel.user.is_active
        and (
            channel.user_id == user.pk
            or channel.collaborators.filter(pk=user.pk).exists()
        )
    )


def require_channel_management(user, channel):
    if not can_manage_creator_channel(user, channel):
        raise PermissionDenied
    return channel
