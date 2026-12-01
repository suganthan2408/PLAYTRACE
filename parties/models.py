from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class PartyRoom(models.Model):
    class Visibility(models.TextChoices):
        PUBLIC = "PUBLIC", "Public"
        PRIVATE = "PRIVATE", "Private"

    name = models.CharField(max_length=80)
    description = models.CharField(max_length=400, blank=True)
    host = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="hosted_parties",
    )
    conversation = models.OneToOneField(
        "social.Conversation",
        on_delete=models.CASCADE,
        related_name="party_room",
    )
    visibility = models.CharField(max_length=8, choices=Visibility.choices, default=Visibility.PRIVATE)
    max_members = models.PositiveSmallIntegerField(
        default=6,
        validators=(MinValueValidator(2), MaxValueValidator(20)),
    )
    is_open = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return self.name

    @property
    def member_count(self):
        return self.conversation.memberships.count()

    @property
    def is_full(self):
        return self.member_count >= self.max_members


class PartyInvitation(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        ACCEPTED = "ACCEPTED", "Accepted"
        DECLINED = "DECLINED", "Declined"
        REVOKED = "REVOKED", "Revoked"

    room = models.ForeignKey(PartyRoom, on_delete=models.CASCADE, related_name="invitations")
    inviter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="sent_party_invitations",
    )
    invitee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="received_party_invitations",
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("room", "invitee"),
                name="unique_party_invitation",
            )
        ]

    def __str__(self):
        return f"{self.inviter} invited {self.invitee} to {self.room}"


class WatchTogetherSession(models.Model):
    room = models.OneToOneField(PartyRoom, on_delete=models.CASCADE, related_name="watch_session")
    short = models.ForeignKey(
        "shorts.Short",
        on_delete=models.PROTECT,
        related_name="watch_sessions",
    )
    position_seconds = models.FloatField(default=0)
    is_playing = models.BooleanField(default=False)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="watch_session_updates",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-updated_at",)

    def __str__(self):
        return f"Watch {self.short.title} in {self.room.name}"