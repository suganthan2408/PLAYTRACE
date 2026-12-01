from functools import partial

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction

from admin.models import Notification
from user.models import User


def notify_user(recipient, title, message, *, bug=None, release=None):
    notification = Notification.objects.create(
        recipient=recipient,
        title=title,
        message=message,
        bug=bug,
        release=release,
    )
    transaction.on_commit(partial(_send_notification, notification))
    return notification


def notify_admins(title, message, *, bug=None, release=None, exclude_user=None):
    admins = User.objects.filter(role=User.Role.ADMIN, is_active=True)
    if exclude_user is not None:
        admins = admins.exclude(pk=exclude_user.pk)
    notifications = []
    for admin in admins:
        notifications.append(notify_user(admin, title, message, bug=bug, release=release))
    return notifications


def notify_bug_comment(bug, actor):
    recipients = {
        user.pk: user
        for user in (bug.reporter, bug.developer)
        if user is not None and user.pk != actor.pk
    }
    admins = User.objects.filter(role=User.Role.ADMIN, is_active=True).exclude(pk=actor.pk)
    recipients.update((admin.pk, admin) for admin in admins)
    return [
        notify_user(
            recipient,
            f"New comment: {bug.title}",
            f"{actor.username} added a comment to {bug.reference}.",
            bug=bug,
        )
        for recipient in recipients.values()
    ]


def _send_notification(notification):
    channel_layer = get_channel_layer()
    if channel_layer is not None:
        async_to_sync(channel_layer.group_send)(
            f"user_{notification.recipient_id}",
            {
                "type": "notification.message",
                "title": notification.title,
                "message": notification.message,
                "notification_id": notification.pk,
            },
        )
