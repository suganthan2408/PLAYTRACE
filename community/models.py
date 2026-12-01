from django.conf import settings
from django.db import models


# ─── Gaming Servers ───────────────────────────────────────────────────────────

class GamingServer(models.Model):
    class Category(models.TextChoices):
        GAMING = "GAMING", "Gaming"
        ESPORTS = "ESPORTS", "Esports"
        CREATIVE = "CREATIVE", "Creative"
        STREAMING = "STREAMING", "Streaming"
        COMMUNITY = "COMMUNITY", "Community"
        OTHER = "OTHER", "Other"

    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=120, unique=True)
    description = models.TextField(blank=True, max_length=1000)
    icon = models.ImageField(upload_to="server-icons/", blank=True)
    banner = models.ImageField(upload_to="server-banners/", blank=True)
    category = models.CharField(max_length=12, choices=Category.choices, default=Category.GAMING)
    is_public = models.BooleanField(default=True)
    invite_code = models.CharField(max_length=12, unique=True, blank=True)
    rules = models.TextField(blank=True, max_length=2000)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="owned_servers",
    )
    game = models.ForeignKey(
        "playtrace_admin.Game",
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="servers",
    )
    members = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        through="ServerMembership",
        related_name="gaming_servers",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name",)

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.invite_code:
            import secrets
            self.invite_code = secrets.token_urlsafe(8)[:8].upper()
        super().save(*args, **kwargs)

    @property
    def member_count(self):
        return self.memberships.filter(is_banned=False).count()


class ServerRole(models.Model):
    class DefaultRole(models.TextChoices):
        OWNER = "OWNER", "Owner"
        ADMIN = "ADMIN", "Admin"
        MODERATOR = "MODERATOR", "Moderator"
        MEMBER = "MEMBER", "Member"

    server = models.ForeignKey(GamingServer, on_delete=models.CASCADE, related_name="roles")
    name = models.CharField(max_length=40)
    color = models.CharField(max_length=7, default="#7192ff", help_text="Hex color code")
    is_default = models.BooleanField(default=False)
    can_manage_channels = models.BooleanField(default=False)
    can_manage_members = models.BooleanField(default=False)
    can_moderate = models.BooleanField(default=False)
    can_view_audit_log = models.BooleanField(default=False)
    can_send_messages = models.BooleanField(default=True)
    position = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-position",)
        unique_together = ("server", "name")

    def __str__(self):
        return f"{self.server.name} / {self.name}"


class ServerMembership(models.Model):
    server = models.ForeignKey(GamingServer, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="server_memberships",
    )
    role = models.ForeignKey(
        ServerRole, null=True, blank=True, on_delete=models.SET_NULL, related_name="members",
    )
    nickname = models.CharField(max_length=40, blank=True)
    is_banned = models.BooleanField(default=False)
    ban_reason = models.CharField(max_length=200, blank=True)
    timeout_until = models.DateTimeField(null=True, blank=True)
    timeout_reason = models.CharField(max_length=200, blank=True)
    joined_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("server", "user"),
                name="unique_server_member",
            )
        ]
        ordering = ("joined_at",)

    def __str__(self):
        return f"{self.user.username} in {self.server.name}"


# ─── Server Channels ─────────────────────────────────────────────────────────

class ServerChannel(models.Model):
    class Kind(models.TextChoices):
        TEXT = "TEXT", "Text"
        ANNOUNCEMENT = "ANNOUNCEMENT", "Announcement"
        FORUM = "FORUM", "Forum"
        VOICE = "VOICE", "Voice"

    server = models.ForeignKey(GamingServer, on_delete=models.CASCADE, related_name="channels")
    name = models.CharField(max_length=60)
    kind = models.CharField(max_length=14, choices=Kind.choices, default=Kind.TEXT)
    topic = models.CharField(max_length=200, blank=True)
    is_private = models.BooleanField(default=False)
    position = models.PositiveSmallIntegerField(default=0)
    slowmode_seconds = models.PositiveSmallIntegerField(default=0)
    is_nsfw = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("position", "name")
        unique_together = ("server", "name")

    def __str__(self):
        return f"#{self.name} ({self.server.name})"


class ChannelRolePermission(models.Model):
    channel = models.ForeignKey(
        ServerChannel, on_delete=models.CASCADE, related_name="role_permissions",
    )
    role = models.ForeignKey(
        ServerRole, on_delete=models.CASCADE, related_name="channel_permissions",
    )
    can_view = models.BooleanField(default=True)
    can_send_messages = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("channel", "role"),
                name="unique_channel_role_permission",
            )
        ]
        ordering = ("role__position", "role__name")

    def clean(self):
        from django.core.exceptions import ValidationError
        if self.channel_id and self.role_id and self.channel.server_id != self.role.server_id:
            raise ValidationError("The channel and role must belong to the same server.")


class ChannelMessage(models.Model):
    channel = models.ForeignKey(
        ServerChannel, on_delete=models.CASCADE, related_name="messages",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="channel_messages",
    )
    body = models.TextField(blank=True)
    attachment = models.FileField(upload_to="channel-attachments/", blank=True)
    reply_to = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="replies",
    )
    is_pinned = models.BooleanField(default=False)
    is_edited = models.BooleanField(default=False)
    is_deleted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("created_at",)

    def __str__(self):
        return f"Msg #{self.pk} in {self.channel}"


class MessageReaction(models.Model):
    message = models.ForeignKey(
        ChannelMessage, on_delete=models.CASCADE, related_name="reactions",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="message_reactions",
    )
    emoji = models.CharField(max_length=12)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("message", "user", "emoji"),
                name="unique_message_reaction",
            )
        ]


# ─── Server Discovery / Invites ───────────────────────────────────────────────

class ServerInvite(models.Model):
    server = models.ForeignKey(GamingServer, on_delete=models.CASCADE, related_name="invites")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
    )
    code = models.CharField(max_length=12, unique=True)
    max_uses = models.PositiveSmallIntegerField(default=0, help_text="0 = unlimited")
    uses = models.PositiveIntegerField(default=0)
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Invite {self.code} → {self.server.name}"

    @property
    def is_valid(self):
        from django.utils import timezone
        if self.max_uses and self.uses >= self.max_uses:
            return False
        if self.expires_at and timezone.now() > self.expires_at:
            return False
        return True


class ModerationReport(models.Model):
    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        REVIEWING = "REVIEWING", "Under review"
        RESOLVED = "RESOLVED", "Resolved"
        DISMISSED = "DISMISSED", "Dismissed"

    class Reason(models.TextChoices):
        SPAM = "SPAM", "Spam"
        HARASSMENT = "HARASSMENT", "Harassment"
        INAPPROPRIATE = "INAPPROPRIATE", "Inappropriate content"
        OTHER = "OTHER", "Other"

    server = models.ForeignKey(GamingServer, on_delete=models.CASCADE, related_name="reports")
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="server_reports",
    )
    message = models.ForeignKey(
        ChannelMessage, null=True, blank=True, on_delete=models.SET_NULL, related_name="reports",
    )
    reason = models.CharField(max_length=16, choices=Reason.choices)
    details = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="reviewed_server_reports",
    )
    reviewer_note = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("status", "-created_at")


class ModerationAction(models.Model):
    class Kind(models.TextChoices):
        BAN = "BAN", "Ban"
        UNBAN = "UNBAN", "Unban"
        TIMEOUT = "TIMEOUT", "Timeout"
        DELETE_MESSAGE = "DELETE_MESSAGE", "Delete message"

    server = models.ForeignKey(
        GamingServer, on_delete=models.CASCADE, related_name="moderation_actions",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
        related_name="moderation_actions_taken",
    )
    target = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
        related_name="moderation_actions_received",
    )
    message = models.ForeignKey(
        ChannelMessage, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="moderation_actions",
    )
    kind = models.CharField(max_length=16, choices=Kind.choices)
    reason = models.CharField(max_length=200, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)


class ServerAuditLog(models.Model):
    server = models.ForeignKey(GamingServer, on_delete=models.CASCADE, related_name="audit_logs")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
        related_name="server_audit_events",
    )
    action = models.CharField(max_length=40)
    target_type = models.CharField(max_length=40, blank=True)
    target_id = models.PositiveBigIntegerField(null=True, blank=True)
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
