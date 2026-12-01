from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class GameEvent(models.Model):
    class Kind(models.TextChoices):
        COMMUNITY = "COMMUNITY", "Community event"
        TOURNAMENT = "TOURNAMENT", "Tournament"
        WATCH_PARTY = "WATCH_PARTY", "Watch party"

    class Status(models.TextChoices):
        UPCOMING = "UPCOMING", "Upcoming"
        LIVE = "LIVE", "Live"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    title = models.CharField(max_length=140)
    slug = models.SlugField(max_length=160, unique=True)
    description = models.TextField(max_length=3000)
    kind = models.CharField(max_length=12, choices=Kind.choices, default=Kind.COMMUNITY)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.UPCOMING)
    organizer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="organized_events",
    )
    game = models.ForeignKey(
        "playtrace_admin.Game",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="events",
    )
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField(null=True, blank=True)
    capacity = models.PositiveIntegerField(null=True, blank=True)
    registration_open = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("starts_at", "title")

    def __str__(self):
        return self.title

    def clean(self):
        if self.ends_at and self.starts_at and self.ends_at <= self.starts_at:
            raise ValidationError({"ends_at": "The event end must be after its start."})

    @property
    def registration_count(self):
        return self.registrations.count()

    @property
    def is_full(self):
        return self.capacity is not None and self.registration_count >= self.capacity


class EventRegistration(models.Model):
    event = models.ForeignKey(GameEvent, on_delete=models.CASCADE, related_name="registrations")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="event_registrations",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("event", "user"),
                name="unique_event_registration",
            )
        ]

    def __str__(self):
        return f"{self.user} registered for {self.event}"


class EventReminder(models.Model):
    class Kind(models.TextChoices):
        ONE_DAY = "ONE_DAY", "One day"
        ONE_HOUR = "ONE_HOUR", "One hour"

    registration = models.ForeignKey(
        EventRegistration, on_delete=models.CASCADE, related_name="reminders",
    )
    kind = models.CharField(max_length=8, choices=Kind.choices)
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("registration", "kind"), name="unique_event_registration_reminder",
            )
        ]
        ordering = ("-sent_at",)


class TournamentMatch(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        COMPLETED = "COMPLETED", "Completed"
        BYE = "BYE", "Bye"

    event = models.ForeignKey(GameEvent, on_delete=models.CASCADE, related_name="matches")
    round_number = models.PositiveSmallIntegerField()
    match_number = models.PositiveSmallIntegerField()
    player_one = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="tournament_matches_as_player_one",
    )
    player_two = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="tournament_matches_as_player_two",
    )
    winner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="tournament_match_wins",
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    scheduled_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("round_number", "match_number")
        constraints = [
            models.UniqueConstraint(
                fields=("event", "round_number", "match_number"),
                name="unique_event_tournament_match",
            )
        ]

    def __str__(self):
        return f"{self.event.title} - Round {self.round_number}, Match {self.match_number}"