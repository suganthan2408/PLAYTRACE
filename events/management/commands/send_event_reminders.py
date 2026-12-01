from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from admin.notifications import notify_user
from events.models import EventReminder, EventRegistration, GameEvent


class Command(BaseCommand):
    help = "Send due in-app event reminders and transition scheduled events."

    def handle(self, *args, **options):
        now = timezone.now()
        transitions = 0
        for event_id in GameEvent.objects.filter(
            status=GameEvent.Status.UPCOMING,
            starts_at__lte=now,
        ).exclude(kind=GameEvent.Kind.TOURNAMENT).values_list("pk", flat=True):
            with transaction.atomic():
                event = GameEvent.objects.select_for_update().get(pk=event_id)
                if event.status != GameEvent.Status.UPCOMING:
                    continue
                event.status = GameEvent.Status.LIVE
                event.registration_open = False
                event.save(update_fields=("status", "registration_open", "updated_at"))
                for registration in event.registrations.select_related("user"):
                    notify_user(
                        registration.user,
                        f"{event.title} is live",
                        f"The event you registered for has started.",
                    )
                transitions += 1

        for event_id in GameEvent.objects.filter(
            status=GameEvent.Status.LIVE,
            ends_at__lte=now,
        ).exclude(kind=GameEvent.Kind.TOURNAMENT).values_list("pk", flat=True):
            with transaction.atomic():
                event = GameEvent.objects.select_for_update().get(pk=event_id)
                if event.status != GameEvent.Status.LIVE:
                    continue
                event.status = GameEvent.Status.COMPLETED
                event.registration_open = False
                event.save(update_fields=("status", "registration_open", "updated_at"))
                for registration in event.registrations.select_related("user"):
                    notify_user(
                        registration.user,
                        f"{event.title} has ended",
                        "The event has been marked complete.",
                    )
                transitions += 1

        reminders_sent = 0
        upcoming = GameEvent.objects.filter(
            status=GameEvent.Status.UPCOMING,
            starts_at__gt=now,
            starts_at__lte=now + timedelta(hours=24),
        ).prefetch_related("registrations__user")
        for event in upcoming:
            remaining = event.starts_at - now
            kind = (
                EventReminder.Kind.ONE_HOUR
                if remaining <= timedelta(hours=1)
                else EventReminder.Kind.ONE_DAY
            )
            for registration in event.registrations.all():
                with transaction.atomic():
                    locked_registration = EventRegistration.objects.select_for_update().get(
                        pk=registration.pk,
                    )
                    _, created = EventReminder.objects.get_or_create(
                        registration=locked_registration,
                        kind=kind,
                    )
                    if created:
                        notify_user(
                            registration.user,
                            f"Reminder: {event.title}",
                            f"This event starts at {event.starts_at:%Y-%m-%d %H:%M %Z}.",
                        )
                        reminders_sent += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Sent {reminders_sent} reminders; transitioned {transitions} events."
            )
        )
