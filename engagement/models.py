from django.conf import settings
from django.db import models


class XPEvent(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="xp_events")
    activity_type = models.CharField(max_length=40)
    points = models.PositiveIntegerField()
    idempotency_key = models.CharField(max_length=160)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("user", "idempotency_key"), name="unique_user_xp_event_key",
            )
        ]


class Achievement(models.Model):
    name = models.CharField(max_length=80, unique=True)
    description = models.CharField(max_length=240)
    activity_type = models.CharField(max_length=40)
    target_count = models.PositiveIntegerField(default=1)
    reward_points = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("target_count", "name")


class UserAchievement(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="achievements",
    )
    achievement = models.ForeignKey(
        Achievement, on_delete=models.CASCADE, related_name="unlock_records",
    )
    unlocked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("user", "achievement"), name="unique_user_achievement",
            )
        ]
        ordering = ("-unlocked_at",)


class Quest(models.Model):
    class Cadence(models.TextChoices):
        DAILY = "DAILY", "Daily"
        WEEKLY = "WEEKLY", "Weekly"

    name = models.CharField(max_length=100, unique=True)
    description = models.CharField(max_length=240)
    activity_type = models.CharField(max_length=40)
    target_count = models.PositiveIntegerField(default=1)
    reward_points = models.PositiveIntegerField(default=0)
    cadence = models.CharField(max_length=8, choices=Cadence.choices, default=Cadence.DAILY)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("cadence", "name")


class QuestProgress(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="quest_progress",
    )
    quest = models.ForeignKey(Quest, on_delete=models.CASCADE, related_name="progress_records")
    period_start = models.DateField()
    progress = models.PositiveIntegerField(default=0)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("user", "quest", "period_start"), name="unique_user_quest_period",
            )
        ]
        ordering = ("quest__cadence", "quest__name")


class PlaytestCampaign(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        OPEN = "OPEN", "Open"
        CLOSED = "CLOSED", "Closed"

    game = models.ForeignKey(
        "playtrace_admin.Game", on_delete=models.CASCADE, related_name="playtest_campaigns",
    )
    build = models.ForeignKey(
        "playtrace_admin.Build", on_delete=models.PROTECT, related_name="playtest_campaigns",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="playtest_campaigns",
    )
    title = models.CharField(max_length=120)
    description = models.TextField(max_length=2000)
    max_testers = models.PositiveIntegerField(default=25)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.DRAFT)
    opens_at = models.DateTimeField(null=True, blank=True)
    closes_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.game.title}: {self.title}"


class PlaytestApplication(models.Model):
    class Status(models.TextChoices):
        REQUESTED = "REQUESTED", "Requested"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        REVOKED = "REVOKED", "Revoked"

    campaign = models.ForeignKey(
        PlaytestCampaign, on_delete=models.CASCADE, related_name="applications",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="playtest_applications",
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.REQUESTED)
    feedback = models.TextField(blank=True, max_length=2000)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="reviewed_playtest_applications",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("campaign", "user"), name="unique_playtest_application",
            )
        ]
        ordering = ("status", "created_at")


class RoadmapItem(models.Model):
    class Status(models.TextChoices):
        UNDER_CONSIDERATION = "UNDER_CONSIDERATION", "Under consideration"
        PLANNED = "PLANNED", "Planned"
        IN_PROGRESS = "IN_PROGRESS", "In progress"
        COMPLETED = "COMPLETED", "Completed"
        DECLINED = "DECLINED", "Declined"

    game = models.ForeignKey(
        "playtrace_admin.Game", on_delete=models.CASCADE, related_name="roadmap_items",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="roadmap_suggestions",
    )
    title = models.CharField(max_length=120)
    description = models.TextField(max_length=2000)
    status = models.CharField(
        max_length=24, choices=Status.choices, default=Status.UNDER_CONSIDERATION,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)


class RoadmapVote(models.Model):
    item = models.ForeignKey(RoadmapItem, on_delete=models.CASCADE, related_name="votes")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="roadmap_votes",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("item", "user"), name="unique_roadmap_vote"),
        ]


class GameIncident(models.Model):
    class Severity(models.TextChoices):
        MINOR = "MINOR", "Minor"
        MAJOR = "MAJOR", "Major"
        CRITICAL = "CRITICAL", "Critical"

    class Status(models.TextChoices):
        INVESTIGATING = "INVESTIGATING", "Investigating"
        IDENTIFIED = "IDENTIFIED", "Identified"
        MONITORING = "MONITORING", "Monitoring"
        RESOLVED = "RESOLVED", "Resolved"

    game = models.ForeignKey(
        "playtrace_admin.Game", on_delete=models.CASCADE, related_name="incidents",
    )
    reported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
        related_name="reported_game_incidents",
    )
    title = models.CharField(max_length=140)
    details = models.TextField(max_length=2000)
    severity = models.CharField(max_length=8, choices=Severity.choices, default=Severity.MINOR)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.INVESTIGATING)
    started_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-started_at",)


class CompatibilityReport(models.Model):
    class Outcome(models.TextChoices):
        WORKS = "WORKS", "Works"
        LIMITED = "LIMITED", "Limited"
        BROKEN = "BROKEN", "Broken"

    game = models.ForeignKey(
        "playtrace_admin.Game", on_delete=models.CASCADE, related_name="compatibility_reports",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="compatibility_reports",
    )
    platform = models.CharField(max_length=80)
    outcome = models.CharField(max_length=8, choices=Outcome.choices)
    accessibility_notes = models.TextField(blank=True, max_length=1000)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("game", "user", "platform"), name="unique_game_user_platform_report",
            )
        ]
        ordering = ("platform", "outcome")


class AIRequestLog(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="ai_requests",
    )
    task = models.CharField(max_length=32)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
