from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone


# ─── User Profile ────────────────────────────────────────────────────────────

class UserProfile(models.Model):
    """Extended public profile for every user."""

    class Visibility(models.TextChoices):
        PUBLIC = "PUBLIC", "Public"
        FRIENDS = "FRIENDS", "Friends only"
        PRIVATE = "PRIVATE", "Private"

    class Presence(models.TextChoices):
        ONLINE = "ONLINE", "Online"
        AWAY = "AWAY", "Away"
        DND = "DND", "Do not disturb"
        OFFLINE = "OFFLINE", "Offline"
        INVISIBLE = "INVISIBLE", "Invisible"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    avatar = models.ImageField(upload_to="avatars/", blank=True)
    banner = models.ImageField(upload_to="banners/", blank=True)
    bio = models.TextField(blank=True, max_length=500)
    location = models.CharField(max_length=80, blank=True)
    website = models.URLField(blank=True)
    gaming_tags = models.CharField(
        max_length=200, blank=True,
        help_text="Comma-separated gaming interests, e.g. FPS, RPG, Speedrun",
    )
    presence = models.CharField(
        max_length=10, choices=Presence.choices, default=Presence.OFFLINE,
    )
    last_seen = models.DateTimeField(null=True, blank=True)
    profile_visibility = models.CharField(
        max_length=10, choices=Visibility.choices, default=Visibility.PUBLIC,
    )
    activity_visibility = models.CharField(
        max_length=10, choices=Visibility.choices, default=Visibility.PUBLIC,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Profile({self.user.username})"

    @property
    def display_presence(self):
        """Return OFFLINE for invisible users when queried by non-friends."""
        if self.presence == self.Presence.INVISIBLE:
            return self.Presence.OFFLINE
        if self.presence == self.Presence.ONLINE and (
            self.last_seen is None
            or timezone.now() - self.last_seen > timedelta(minutes=5)
        ):
            return self.Presence.AWAY
        return self.presence

    def mark_online(self):
        if self.presence == self.Presence.OFFLINE or self.presence == self.Presence.INVISIBLE:
            return
        now = timezone.now()
        if self.last_seen and now - self.last_seen < timedelta(minutes=5):
            return
        self.last_seen = now
        self.save(update_fields=("last_seen",))


# ─── Friends ─────────────────────────────────────────────────────────────────

class FriendRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        ACCEPTED = "ACCEPTED", "Accepted"
        DECLINED = "DECLINED", "Declined"
        CANCELLED = "CANCELLED", "Cancelled"

    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="sent_friend_requests",
    )
    receiver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="received_friend_requests",
    )
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("sender", "receiver"),
                name="unique_friend_request",
            )
        ]
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.sender} → {self.receiver} ({self.status})"


class Friendship(models.Model):
    """Mutual friendship record created when a request is accepted."""
    user_a = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="friendships_as_a",
    )
    user_b = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="friendships_as_b",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("user_a", "user_b"),
                name="unique_friendship",
            )
        ]
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.user_a} ↔ {self.user_b}"


class Block(models.Model):
    blocker = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="blocks_given",
    )
    blocked = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="blocks_received",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("blocker", "blocked"), name="unique_block"),
        ]


# ─── Following ───────────────────────────────────────────────────────────────

class Follow(models.Model):
    """User A follows User B (creator/player)."""
    follower = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="following",
    )
    followee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="followers",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("follower", "followee"),
                name="unique_follow",
            )
        ]
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.follower} follows {self.followee}"


# ─── Direct Messages ─────────────────────────────────────────────────────────

class Conversation(models.Model):
    """Container for a 1:1 or group conversation."""
    class Kind(models.TextChoices):
        DIRECT = "DIRECT", "Direct message"
        GROUP = "GROUP", "Group chat"

    kind = models.CharField(max_length=8, choices=Kind.choices, default=Kind.DIRECT)
    name = models.CharField(max_length=80, blank=True, help_text="Group chat name")
    members = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        through="ConversationMember",
        related_name="conversations",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="created_conversations",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-updated_at",)

    def __str__(self):
        return self.name or f"Conversation #{self.pk}"


class ConversationMember(models.Model):
    conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name="memberships",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="conversation_memberships",
    )
    joined_at = models.DateTimeField(auto_now_add=True)
    last_read_at = models.DateTimeField(null=True, blank=True)
    is_admin = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("conversation", "user"),
                name="unique_conversation_member",
            )
        ]

    @property
    def unread_count(self):
        qs = self.conversation.messages.filter(created_at__gt=self.last_read_at) \
            if self.last_read_at else self.conversation.messages.all()
        return qs.exclude(sender=self.user).count()


class DirectMessage(models.Model):
    conversation = models.ForeignKey(
        Conversation, on_delete=models.CASCADE, related_name="messages",
    )
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="sent_messages",
    )
    body = models.TextField(blank=True)
    attachment = models.FileField(upload_to="dm-attachments/", blank=True)
    reply_to = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="replies",
    )
    is_edited = models.BooleanField(default=False)
    is_deleted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("created_at",)

    def __str__(self):
        return f"Msg #{self.pk} in conv #{self.conversation_id}"


# ─── Activity Feed ────────────────────────────────────────────────────────────

class ActivityFeedItem(models.Model):
    class Kind(models.TextChoices):
        ACQUIRED_GAME = "ACQUIRED_GAME", "Acquired a game"
        SUBMITTED_BUG = "SUBMITTED_BUG", "Submitted a bug report"
        BUG_VERIFIED = "BUG_VERIFIED", "Bug verified"
        FOLLOWED_USER = "FOLLOWED_USER", "Followed a user"
        JOINED_SERVER = "JOINED_SERVER", "Joined a server"
        POSTED_SHORT = "POSTED_SHORT", "Posted a Short"
        WENT_LIVE = "WENT_LIVE", "Went live"

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="activity_feed",
    )
    kind = models.CharField(max_length=20, choices=Kind.choices)
    target_type = models.CharField(max_length=40, blank=True)
    target_id = models.CharField(max_length=40, blank=True)
    detail = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
