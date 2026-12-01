from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


class LFGListing(models.Model):
    class SkillLevel(models.TextChoices):
        ANY = "ANY", "Any skill level"
        BEGINNER = "BEGINNER", "Beginner"
        INTERMEDIATE = "INTERMEDIATE", "Intermediate"
        ADVANCED = "ADVANCED", "Advanced"
        COMPETITIVE = "COMPETITIVE", "Competitive"

    creator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="lfg_listings",
    )
    game = models.ForeignKey(
        "playtrace_admin.Game",
        on_delete=models.PROTECT,
        related_name="lfg_listings",
    )
    title = models.CharField(max_length=120)
    description = models.TextField(max_length=1000, blank=True)
    region = models.CharField(max_length=60, blank=True)
    language = models.CharField(max_length=60, blank=True)
    skill_level = models.CharField(
        max_length=14,
        choices=SkillLevel.choices,
        default=SkillLevel.ANY,
    )
    preferred_role = models.CharField(max_length=60, blank=True)
    max_players = models.PositiveSmallIntegerField(
        default=4,
        validators=(MinValueValidator(2), MaxValueValidator(20)),
    )
    expires_at = models.DateTimeField()
    is_open = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return self.title

    @property
    def accepted_count(self):
        return self.requests.filter(status=LFGRequest.Status.ACCEPTED).count()

    @property
    def is_full(self):
        return self.accepted_count + 1 >= self.max_players

    @property
    def is_active(self):
        return self.is_open and self.expires_at > timezone.now() and not self.is_full


class LFGRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        ACCEPTED = "ACCEPTED", "Accepted"
        DECLINED = "DECLINED", "Declined"
        CANCELLED = "CANCELLED", "Cancelled"

    listing = models.ForeignKey(LFGListing, on_delete=models.CASCADE, related_name="requests")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="lfg_requests",
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    message = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("listing", "user"),
                name="unique_lfg_listing_request",
            )
        ]

    def __str__(self):
        return f"{self.user} · {self.listing.title} · {self.status}"


class LFGReport(models.Model):
    class Reason(models.TextChoices):
        SPAM = "SPAM", "Spam"
        HARASSMENT = "HARASSMENT", "Harassment"
        MISLEADING = "MISLEADING", "Misleading listing"
        OTHER = "OTHER", "Other"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        ACTION_TAKEN = "ACTION_TAKEN", "Action taken"
        DISMISSED = "DISMISSED", "Dismissed"

    listing = models.ForeignKey(LFGListing, on_delete=models.CASCADE, related_name="reports")
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="lfg_reports",
    )
    reason = models.CharField(max_length=12, choices=Reason.choices)
    details = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reviewed_lfg_reports",
    )
    review_note = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("status", "-created_at")
        constraints = [
            models.UniqueConstraint(
                fields=("listing", "reporter"),
                name="unique_lfg_listing_reporter",
            )
        ]

    def __str__(self):
        return f"{self.get_reason_display()} report for {self.listing}"