from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone


def validate_evidence(file):
    if file.size > 10 * 1024 * 1024:
        raise ValidationError("Evidence files must be 10 MB or smaller.")
    extension = file.name.rsplit(".", 1)[-1].lower() if "." in file.name else ""
    try:
        if extension in {"png", "jpg", "jpeg", "webp"}:
            from PIL import Image

            image = Image.open(file)
            image.verify()
        elif extension in {"mp4", "webm"}:
            header = file.read(12)
            if extension == "mp4" and header[4:8] != b"ftyp":
                raise ValidationError("The uploaded file is not a valid MP4 video.")
            if extension == "webm" and not header.startswith(bytes.fromhex("1a45dfa3")):
                raise ValidationError("The uploaded file is not a valid WebM video.")
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError("The evidence file is not a valid image or video.") from exc
    finally:
        file.seek(0)


def validate_build_file(file):
    if file.size > 100 * 1024 * 1024:
        raise ValidationError("Build artifacts must be 100 MB or smaller.")
    extension = file.name.rsplit(".", 1)[-1].lower() if "." in file.name else ""
    header = file.read(8)
    file.seek(0)
    if extension in {"zip", "apk"} and not header.startswith(b"PK"):
        raise ValidationError("The uploaded file is not a valid ZIP/APK archive.")
    if extension == "exe" and not header.startswith(b"MZ"):
        raise ValidationError("The uploaded file is not a valid Windows executable.")
    if extension == "7z" and not header.startswith(bytes.fromhex("377abcaf271c")):
        raise ValidationError("The uploaded file is not a valid 7Z archive.")


class GameQuerySet(models.QuerySet):
    def published(self):
        return self.filter(is_published=True, is_archived=False)


class Game(models.Model):
    class Genre(models.TextChoices):
        ACTION = "ACTION", "Action"
        ADVENTURE = "ADVENTURE", "Adventure"
        HORROR = "HORROR", "Horror"
        RACING = "RACING", "Racing"
        RPG = "RPG", "RPG"
        SURVIVAL = "SURVIVAL", "Survival"
        OTHER = "OTHER", "Other"

    class AccessType(models.TextChoices):
        DEMO = "DEMO", "Free demo access"
        URL = "URL", "Configured play URL"

    title = models.CharField(max_length=120, unique=True)
    slug = models.SlugField(max_length=140, unique=True)
    description = models.TextField()
    cover = models.ImageField(upload_to="game-covers/", blank=True)
    genre = models.CharField(max_length=12, choices=Genre.choices, blank=True)
    version = models.CharField(max_length=40, blank=True)
    system_requirements = models.TextField(blank=True)
    play_url = models.URLField(blank=True)
    access_type = models.CharField(
        max_length=8,
        choices=AccessType.choices,
        default=AccessType.DEMO,
    )
    is_published = models.BooleanField(default=False)
    is_archived = models.BooleanField(default=False)
    price = models.DecimalField(max_digits=10, decimal_places=2, default="0.00")
    sales_enabled = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_games",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    objects = GameQuerySet.as_manager()

    class Meta:
        ordering = ("title",)
        constraints = [
            models.CheckConstraint(condition=Q(price__gte=0), name="game_price_nonnegative"),
            models.CheckConstraint(
                condition=~Q(sales_enabled=True) | Q(price__gt=0),
                name="enabled_game_sale_has_price",
            ),
        ]

    def __str__(self):
        return self.title

    def clean(self):
        super().clean()
        if self.price < 0:
            raise ValidationError({"price": "Game price cannot be negative."})
        if self.sales_enabled and self.price <= 0:
            raise ValidationError({"price": "Set a price greater than zero to enable paid sales."})

    @property
    def is_store_visible(self):
        return self.is_published and not self.is_archived


class GameScreenshot(models.Model):
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="screenshots")
    image = models.ImageField(upload_to="game-screenshots/")
    caption = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)


class WishlistItem(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="wishlist_items",
    )
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="wishlisted_by")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("user", "game"), name="unique_user_game_wishlist"),
        ]
        ordering = ("-created_at",)


class GameOwnership(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="game_ownerships")
    game = models.ForeignKey(Game, on_delete=models.PROTECT, related_name="owners")
    acquired_at = models.DateTimeField(auto_now_add=True)
    is_demo = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("user", "game"), name="unique_user_game_ownership"),
        ]

    @property
    def access_label(self):
        return "Demo access" if self.is_demo else "Full access"


class BugReport(models.Model):
    class Severity(models.TextChoices):
        LOW = "LOW", "Low"
        MEDIUM = "MEDIUM", "Medium"
        HIGH = "HIGH", "High"
        CRITICAL = "CRITICAL", "Critical"

    class Priority(models.TextChoices):
        LOW = "LOW", "Low"
        NORMAL = "NORMAL", "Normal"
        HIGH = "HIGH", "High"
        URGENT = "URGENT", "Urgent"

    class BugType(models.TextChoices):
        CRASH = "CRASH", "Crash"
        GAMEPLAY = "GAMEPLAY", "Gameplay"
        GRAPHICS = "GRAPHICS", "Graphics"
        AUDIO = "AUDIO", "Audio"
        UI = "UI", "User interface"
        PERFORMANCE = "PERFORMANCE", "Performance"
        OTHER = "OTHER", "Other"

    class Status(models.TextChoices):
        REPORTED = "REPORTED", "Reported"
        TRIAGED = "TRIAGED", "Triaged"
        IN_PROGRESS = "IN_PROGRESS", "In progress"
        FIX_SUBMITTED = "FIX_SUBMITTED", "Fix submitted"
        VERIFIED = "VERIFIED", "Verified"
        CLOSED = "CLOSED", "Closed"

    game = models.ForeignKey(Game, on_delete=models.PROTECT, related_name="bugs")
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="bug_reports",
    )
    reference = models.CharField(max_length=20, unique=True, blank=True)
    title = models.CharField(max_length=160)
    description = models.TextField()
    expected_behavior = models.TextField(blank=True)
    actual_behavior = models.TextField(blank=True)
    reproduction_steps = models.TextField()
    bug_type = models.CharField(max_length=16, choices=BugType.choices, default=BugType.OTHER)
    affected_version = models.CharField(max_length=40, blank=True)
    device = models.CharField(max_length=80, blank=True)
    operating_system = models.CharField(max_length=80, blank=True)
    environment_info = models.CharField(max_length=240, blank=True)
    video = models.FileField(
        upload_to="bug-video/",
        blank=True,
        validators=[
            FileExtensionValidator(["mp4", "webm"]),
            validate_evidence,
        ],
    )
    rejection_reason = models.TextField(blank=True)
    evidence = models.FileField(
        upload_to="bug-evidence/",
        blank=True,
        validators=[
            FileExtensionValidator(["png", "jpg", "jpeg", "webp", "mp4", "webm"]),
            validate_evidence,
        ],
    )
    severity = models.CharField(max_length=10, choices=Severity.choices, default=Severity.MEDIUM)
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.NORMAL)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.REPORTED)
    developer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="assigned_bugs",
    )
    investigation_notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return self.reference or self.title

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.reference:
            self.reference = f"PT-{self.pk:06d}"
            super().save(update_fields=("reference",))


class BugComment(models.Model):
    bug = models.ForeignKey(BugReport, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
    )
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)


class BugActivity(models.Model):
    bug = models.ForeignKey(BugReport, on_delete=models.CASCADE, related_name="activities")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
    )
    message = models.CharField(max_length=240)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)


class FixSubmission(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Awaiting QA"
        PASSED = "PASSED", "Passed QA"
        FAILED = "FAILED", "Failed QA"

    bug = models.ForeignKey(BugReport, on_delete=models.PROTECT, related_name="fix_submissions")
    developer = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="fix_submissions",
    )
    fix_details = models.TextField()
    commit_reference = models.URLField(max_length=500, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-submitted_at",)


class Build(models.Model):
    class Status(models.TextChoices):
        SUBMITTED = "SUBMITTED", "Awaiting QA"
        APPROVED = "APPROVED", "QA passed"
        REJECTED = "REJECTED", "QA failed"

    game = models.ForeignKey(Game, on_delete=models.PROTECT, related_name="builds")
    bug = models.ForeignKey(
        BugReport, null=True, blank=True, on_delete=models.PROTECT, related_name="builds",
    )
    fix_submission = models.ForeignKey(
        FixSubmission, null=True, blank=True, on_delete=models.PROTECT, related_name="builds",
    )
    submitter = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="submitted_builds",
    )
    version = models.CharField(max_length=40)
    artifact = models.FileField(
        upload_to="builds/",
        blank=True,
        validators=[
            FileExtensionValidator(["zip", "7z", "apk", "exe"]),
            validate_build_file,
        ],
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SUBMITTED)
    reviewer_feedback = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reviewed_builds",
    )
    submitted_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-submitted_at",)

    def clean(self):
        if self.fix_submission_id and self.game_id and self.fix_submission.bug.game_id != self.game_id:
            raise ValidationError("The build game must match the fix submission's game.")
        if self.bug_id and self.game_id and self.bug.game_id != self.game_id:
            raise ValidationError("The build game must match the bug's game.")


class QAReview(models.Model):
    class Decision(models.TextChoices):
        PASS = "PASS", "Pass"
        FAIL = "FAIL", "Fail"

    build = models.ForeignKey(Build, on_delete=models.PROTECT, related_name="reviews")
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    decision = models.CharField(max_length=4, choices=Decision.choices)
    feedback = models.TextField(blank=True)
    reviewed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-reviewed_at",)

    def clean(self):
        if self.reviewer_id and self.build.submitter_id == self.reviewer_id:
            raise ValidationError("A developer cannot review their own build.")


class Release(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        PUBLISHED = "PUBLISHED", "Published"

    game = models.ForeignKey(Game, on_delete=models.PROTECT, related_name="releases")
    version = models.CharField(max_length=40)
    builds = models.ManyToManyField(Build, related_name="releases")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="created_releases",
    )
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="published_releases",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("game", "version"), name="unique_game_release_version"),
        ]
        ordering = ("-created_at",)

    def publish(self, actor):
        with transaction.atomic():
            release = Release.objects.select_for_update().get(pk=self.pk)
            if release.status == Release.Status.PUBLISHED:
                raise ValidationError("This release has already been published.")
            builds = list(release.builds.select_related("fix_submission").all())
            if not builds:
                raise ValidationError("A release must include at least one QA-approved build.")
            if not release.patch_notes.exists():
                raise ValidationError("Add patch notes before publishing a release.")
            for build in builds:
                if build.game_id != release.game_id:
                    raise ValidationError("Every release build must belong to the release game.")
                if build.status != Build.Status.APPROVED:
                    raise ValidationError("Every release build must pass QA before publication.")
                if build.fix_submission_id and build.fix_submission.status != FixSubmission.Status.PASSED:
                    raise ValidationError("Every included fix must pass QA before publication.")
            release.status = Release.Status.PUBLISHED
            release.published_by = actor
            release.published_at = timezone.now()
            release.save(update_fields=("status", "published_by", "published_at"))
            for note in release.patch_notes.all():
                note.is_published = True
                note.published_at = release.published_at
                note.save(update_fields=("is_published", "published_at"))
            owner_ids = GameOwnership.objects.filter(game=release.game).values_list("user_id", flat=True)
            Notification.objects.bulk_create([
                Notification(
                    recipient_id=user_id,
                    title=f"{release.game.title} {release.version} released",
                    message=f"New patch notes are available for {release.game.title}.",
                    release=release,
                )
                for user_id in owner_ids
            ])
            notification_data = list(
                Notification.objects.filter(release=release).values("recipient_id", "title", "message", "id")
            )
            transaction.on_commit(lambda: send_release_events(notification_data))
            return release

    def __str__(self):
        return f"{self.game.title} {self.version}"


class PatchNote(models.Model):
    release = models.ForeignKey(Release, on_delete=models.PROTECT, related_name="patch_notes")
    title = models.CharField(max_length=160)
    content = models.TextField()
    is_published = models.BooleanField(default=False)
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-published_at", "-created_at")


class Notification(models.Model):
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    title = models.CharField(max_length=160)
    message = models.TextField()
    bug = models.ForeignKey(BugReport, null=True, blank=True, on_delete=models.CASCADE)
    release = models.ForeignKey(Release, null=True, blank=True, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)

    @property
    def is_read(self):
        return self.read_at is not None


class AuditLog(models.Model):
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
    )
    action = models.CharField(max_length=80)
    target_type = models.CharField(max_length=40)
    target_id = models.CharField(max_length=40)
    details = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)


def send_release_events(notifications):
    from asgiref.sync import async_to_sync
    from channels.layers import get_channel_layer

    channel_layer = get_channel_layer()
    if channel_layer is None:
        return
    for notification in notifications:
        async_to_sync(channel_layer.group_send)(
            f"user_{notification['recipient_id']}",
            {
                "type": "notification.message",
                "title": notification["title"],
                "message": notification["message"],
                "notification_id": notification["id"],
            },
        )
