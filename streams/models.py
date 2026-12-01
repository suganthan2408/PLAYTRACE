from django.conf import settings
from django.db import models
import uuid


class CreatorChannel(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="creator_channel",
    )
    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=120, unique=True)
    bio = models.TextField(blank=True, max_length=1000)
    avatar = models.ImageField(upload_to="creator-avatars/", blank=True)
    banner = models.ImageField(upload_to="creator-banners/", blank=True)
    tags = models.CharField(max_length=200, blank=True, help_text="Comma-separated tags")
    collaborators = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        blank=True,
        related_name="managed_creator_channels",
    )
    is_verified = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    is_live = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name",)

    def __str__(self):
        return self.name

    @property
    def follower_count(self):
        return self.user.followers.count()


class LiveSession(models.Model):
    class Provider(models.TextChoices):
        YOUTUBE = "YOUTUBE", "YouTube Live"
        TWITCH = "TWITCH", "Twitch"
        EXTERNAL = "EXTERNAL", "External URL"
        NATIVE = "NATIVE", "PlayTrace Native"

    class Status(models.TextChoices):
        SCHEDULED = "SCHEDULED", "Scheduled"
        STARTING = "STARTING", "Starting"
        LIVE = "LIVE", "Live"
        FAILED = "FAILED", "Failed to start"
        ENDED = "ENDED", "Ended"
        CANCELLED = "CANCELLED", "Cancelled"

    creator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="live_sessions",
    )
    channel = models.ForeignKey(
        CreatorChannel,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="sessions",
    )
    title = models.CharField(max_length=160)
    description = models.TextField(blank=True)
    thumbnail = models.ImageField(upload_to="stream-thumbnails/", blank=True)
    game = models.ForeignKey(
        "playtrace_admin.Game",
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="streams",
    )
    provider = models.CharField(
        max_length=10, choices=Provider.choices, default=Provider.EXTERNAL,
    )
    stream_url = models.URLField(
        blank=True,
        help_text="YouTube, Twitch or other external stream URL",
    )
    native_path = models.CharField(max_length=120, null=True, blank=True, unique=True)
    native_publish_token = models.CharField(max_length=64, blank=True)
    native_playback_url = models.URLField(blank=True)
    native_hls_url = models.URLField(blank=True)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.SCHEDULED,
    )
    scheduled_at = models.DateTimeField(null=True, blank=True)
    start_requested_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    viewer_count = models.PositiveIntegerField(default=0)
    peak_viewers = models.PositiveIntegerField(default=0)
    category = models.CharField(max_length=60, blank=True)
    tags = models.CharField(max_length=200, blank=True)
    is_mature = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.title} ({self.status})"

    @property
    def embed_html(self):
        """Return a safe embed snippet for supported providers."""
        if not self.stream_url:
            return ""
        if self.provider == self.Provider.YOUTUBE:
            # Extract video/live ID
            import re
            m = re.search(r"(?:v=|youtu\.be/|/live/)([A-Za-z0-9_-]{11})", self.stream_url)
            if m:
                vid = m.group(1)
                return (
                    f'<iframe width="100%" height="100%" '
                    f'src="https://www.youtube.com/embed/{vid}?autoplay=0" '
                    f'frameborder="0" allowfullscreen></iframe>'
                )
        if self.provider == self.Provider.TWITCH:
            import re
            m = re.search(r"twitch\.tv/([A-Za-z0-9_]+)", self.stream_url)
            if m:
                channel = m.group(1)
                return (
                    f'<iframe src="https://player.twitch.tv/?channel={channel}&parent=localhost" '
                    f'frameborder="0" allowfullscreen width="100%" height="100%"></iframe>'
                )
        return f'<a href="{self.stream_url}" target="_blank" rel="noopener">Watch stream ↗</a>'


class StreamChatMessage(models.Model):
    session = models.ForeignKey(
        LiveSession, on_delete=models.CASCADE, related_name="chat_messages",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="stream_chat_messages",
    )
    body = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)


class StreamReaction(models.Model):
    session = models.ForeignKey(
        LiveSession, on_delete=models.CASCADE, related_name="reactions",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="stream_reactions",
    )
    emoji = models.CharField(max_length=12)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("session", "user", "emoji"),
                name="unique_stream_user_reaction",
            )
        ]


class CoStreamInvitation(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        ACCEPTED = "ACCEPTED", "Accepted"
        DECLINED = "DECLINED", "Declined"
        REVOKED = "REVOKED", "Revoked"

    session = models.ForeignKey(
        LiveSession, on_delete=models.CASCADE, related_name="co_stream_invitations",
    )
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="co_stream_invites_sent",
    )
    invited_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="co_stream_invites_received",
    )
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("session", "invited_user"), name="unique_costream_session_invitee",
            )
        ]
        ordering = ("-created_at",)


class CoStreamSource(models.Model):
    class Status(models.TextChoices):
        PROVISIONED = "PROVISIONED", "Ready for publisher"
        FAILED = "FAILED", "Provisioning failed"
        REVOKED = "REVOKED", "Revoked"

    invitation = models.OneToOneField(
        CoStreamInvitation,
        on_delete=models.CASCADE,
        related_name="source",
    )
    path = models.CharField(max_length=120, unique=True, null=True, blank=True)
    publish_token = models.CharField(max_length=64, blank=True)
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.PROVISIONED,
    )
    error_message = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("created_at",)


class StreamViewer(models.Model):
    connection_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    session = models.ForeignKey(
        LiveSession, on_delete=models.CASCADE, related_name="viewer_connections",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="stream_viewer_connections",
    )
    connected_at = models.DateTimeField(auto_now_add=True)
    disconnected_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-connected_at",)
