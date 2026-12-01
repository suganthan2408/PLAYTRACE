from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.db import models


def validate_short_thumbnail(file):
    if getattr(file, "_committed", False):
        return
    if file.size > 5 * 1024 * 1024:
        raise ValidationError("Short thumbnails must be 5 MB or smaller.")


def validate_short_video(file):
    if getattr(file, "_committed", False):
        return
    max_mb = 100
    if file.size > max_mb * 1024 * 1024:
        raise ValidationError(f"Short videos must be {max_mb} MB or smaller.")
    ext = file.name.rsplit(".", 1)[-1].lower() if "." in file.name else ""
    magic = file.read(12)
    file.seek(0)
    if ext == "mp4" and magic[4:8] != b"ftyp":
        raise ValidationError("The uploaded file is not a valid MP4 video.")
    if ext == "webm" and not magic.startswith(bytes.fromhex("1a45dfa3")):
        raise ValidationError("The uploaded file is not a valid WebM video.")


class Short(models.Model):
    class ModerationStatus(models.TextChoices):
        CLEAR = "CLEAR", "Clear"
        UNDER_REVIEW = "UNDER_REVIEW", "Under review"
        REMOVED = "REMOVED", "Removed"

    class ProcessingStatus(models.TextChoices):
        QUEUED = "QUEUED", "Queued"
        PROCESSING = "PROCESSING", "Processing"
        READY = "READY", "Ready"
        FAILED = "FAILED", "Failed"

    creator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="shorts",
    )
    title = models.CharField(max_length=120)
    description = models.TextField(blank=True, max_length=500)
    video = models.FileField(
        upload_to="shorts/",
        validators=[
            FileExtensionValidator(["mp4", "webm"]),
            validate_short_video,
        ],
    )
    thumbnail = models.ImageField(
        upload_to="shorts-thumbs/",
        blank=True,
        validators=[validate_short_thumbnail],
    )
    game = models.ForeignKey(
        "playtrace_admin.Game",
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="shorts",
    )
    hashtags = models.CharField(max_length=200, blank=True, help_text="Space-separated hashtags")
    view_count = models.PositiveIntegerField(default=0)
    is_published = models.BooleanField(default=True)
    processing_status = models.CharField(
        max_length=10,
        choices=ProcessingStatus.choices,
        default=ProcessingStatus.READY,
    )
    processing_error = models.CharField(max_length=500, blank=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    moderation_status = models.CharField(
        max_length=12,
        choices=ModerationStatus.choices,
        default=ModerationStatus.CLEAR,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return self.title


class ShortLike(models.Model):
    short = models.ForeignKey(Short, on_delete=models.CASCADE, related_name="likes")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="short_likes",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("short", "user"), name="unique_short_like"),
        ]


class ShortComment(models.Model):
    short = models.ForeignKey(Short, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="short_comments",
    )
    body = models.TextField(max_length=500)
    reply_to = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="replies",
    )
    is_deleted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)


class ShortReport(models.Model):
    class Reason(models.TextChoices):
        SPAM = "SPAM", "Spam"
        HARASSMENT = "HARASSMENT", "Harassment"
        MISLEADING = "MISLEADING", "Misleading"
        OTHER = "OTHER", "Other"

    short = models.ForeignKey(Short, on_delete=models.CASCADE, related_name="reports")
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="short_reports",
    )
    reason = models.CharField(max_length=12, choices=Reason.choices)
    details = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("short", "reporter"),
                name="unique_short_report",
            )
        ]

    def __str__(self):
        return f"{self.get_reason_display()} report for {self.short}"
