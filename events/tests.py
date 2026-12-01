from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from admin.models import Notification
from events.models import EventRegistration, EventReminder, GameEvent, TournamentMatch


User = get_user_model()


class EventFlowTests(TestCase):
    def setUp(self):
        self.organizer = User.objects.create_user(username="organizer", password="strongpass123")
        self.player = User.objects.create_user(username="player", password="strongpass123")
        self.event = GameEvent.objects.create(
            title="Weekend Cup",
            slug="weekend-cup",
            description="A friendly tournament.",
            kind=GameEvent.Kind.TOURNAMENT,
            organizer=self.organizer,
            starts_at=timezone.now() + timedelta(days=7),
            capacity=1,
        )

    def test_discovery_and_event_detail_render(self):
        response = self.client.get(reverse("events:discover"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Weekend Cup")

        response = self.client.get(reverse("events:detail", args=[self.event.slug]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "A friendly tournament.")

    def test_live_events_remain_in_discovery_after_start(self):
        self.event.status = GameEvent.Status.LIVE
        self.event.starts_at = timezone.now() - timedelta(minutes=10)
        self.event.save(update_fields=("status", "starts_at"))

        response = self.client.get(reverse("events:discover"))

        self.assertContains(response, "Weekend Cup")

    def test_organizer_can_create_event(self):
        self.client.login(username="organizer", password="strongpass123")
        start = (timezone.now() + timedelta(days=10)).strftime("%Y-%m-%dT%H:%M")

        response = self.client.post(reverse("events:create"), {
            "title": "Community Night",
            "slug": "community-night",
            "description": "Play together.",
            "kind": GameEvent.Kind.COMMUNITY,
            "starts_at": start,
            "registration_open": "on",
        })

        self.assertEqual(response.status_code, 302)
        self.assertTrue(GameEvent.objects.filter(slug="community-night", organizer=self.organizer).exists())

    def test_registration_respects_capacity_and_can_be_cancelled(self):
        self.client.login(username="player", password="strongpass123")
        response = self.client.post(reverse("events:register", args=[self.event.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(EventRegistration.objects.filter(event=self.event, user=self.player).exists())

        other_player = User.objects.create_user(username="second", password="strongpass123")
        self.client.force_login(other_player)
        self.client.post(reverse("events:register", args=[self.event.pk]))
        self.assertEqual(EventRegistration.objects.filter(event=self.event).count(), 1)

        self.client.force_login(self.player)
        response = self.client.post(reverse("events:unregister", args=[self.event.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(EventRegistration.objects.filter(event=self.event, user=self.player).exists())

    def test_registration_requires_login(self):
        response = self.client.post(reverse("events:register", args=[self.event.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(EventRegistration.objects.filter(event=self.event).exists())

    def test_tournament_bracket_advances_winners_and_completes(self):
        self.event.capacity = None
        self.event.save(update_fields=("capacity",))
        third_player = User.objects.create_user(username="third", password="strongpass123")
        EventRegistration.objects.create(event=self.event, user=self.player)
        EventRegistration.objects.create(event=self.event, user=third_player)
        EventRegistration.objects.create(event=self.event, user=self.organizer)
        self.client.login(username="organizer", password="strongpass123")

        response = self.client.post(reverse("events:tournament_generate", args=[self.event.pk]))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.event.matches.count(), 3)
        self.assertFalse(GameEvent.objects.get(pk=self.event.pk).registration_open)
        detail_response = self.client.get(reverse("events:detail", args=[self.event.slug]))
        self.assertContains(detail_response, "Single-elimination bracket")
        self.assertContains(detail_response, "Tournament standings")
        bye_match = self.event.matches.get(round_number=1, match_number=1)
        self.assertEqual(bye_match.status, TournamentMatch.Status.BYE)
        final_match = self.event.matches.get(round_number=2, match_number=1)
        self.assertEqual(final_match.player_one_id, bye_match.winner_id)

        opening_match = self.event.matches.get(round_number=1, match_number=2)
        invalid_response = self.client.post(
            reverse("events:tournament_result", args=[self.event.pk, opening_match.pk]),
            {"winner_id": "not-a-player"},
        )
        self.assertEqual(invalid_response.status_code, 302)
        opening_match.refresh_from_db()
        self.assertEqual(opening_match.status, TournamentMatch.Status.PENDING)

        response = self.client.post(
            reverse("events:tournament_result", args=[self.event.pk, opening_match.pk]),
            {"winner_id": opening_match.player_one_id},
        )
        self.assertEqual(response.status_code, 302)
        final_match.refresh_from_db()
        self.assertEqual(final_match.player_two_id, opening_match.player_one_id)

        response = self.client.post(
            reverse("events:tournament_result", args=[self.event.pk, final_match.pk]),
            {"winner_id": final_match.player_one_id},
        )
        self.assertEqual(response.status_code, 302)
        final_match.refresh_from_db()
        self.assertEqual(final_match.status, TournamentMatch.Status.COMPLETED)
        completed_event = GameEvent.objects.get(pk=self.event.pk)
        self.assertEqual(completed_event.status, GameEvent.Status.COMPLETED)

    def test_reminder_command_is_idempotent_and_advances_event_lifecycle(self):
        upcoming = GameEvent.objects.create(
            title="Reminder event",
            slug="reminder-event",
            description="Upcoming event.",
            organizer=self.organizer,
            starts_at=timezone.now() + timedelta(hours=12),
        )
        EventRegistration.objects.create(event=upcoming, user=self.player)
        live = GameEvent.objects.create(
            title="Started event",
            slug="started-event",
            description="Event in progress.",
            organizer=self.organizer,
            starts_at=timezone.now() - timedelta(minutes=5),
            ends_at=timezone.now() + timedelta(hours=1),
        )
        EventRegistration.objects.create(event=live, user=self.player)

        call_command("send_event_reminders", verbosity=0)
        call_command("send_event_reminders", verbosity=0)

        self.assertEqual(
            EventReminder.objects.filter(
                registration__event=upcoming,
                kind=EventReminder.Kind.ONE_DAY,
            ).count(),
            1,
        )
        self.assertEqual(GameEvent.objects.get(pk=live.pk).status, GameEvent.Status.LIVE)
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.player, title__icontains="Reminder event",
            ).count(),
            1,
        )

    def test_non_organizer_cannot_generate_bracket(self):
        EventRegistration.objects.create(event=self.event, user=self.player)
        third_player = User.objects.create_user(username="third", password="strongpass123")
        EventRegistration.objects.create(event=self.event, user=third_player)
        self.client.login(username="player", password="strongpass123")

        response = self.client.post(reverse("events:tournament_generate", args=[self.event.pk]))

        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.event.matches.exists())

    def test_organizer_can_edit_upcoming_event(self):
        self.client.login(username="organizer", password="strongpass123")
        start = (timezone.now() + timedelta(days=8)).strftime("%Y-%m-%dT%H:%M")

        response = self.client.post(reverse("events:edit", args=[self.event.slug]), {
            "title": "Updated Weekend Cup",
            "slug": self.event.slug,
            "description": "Updated tournament details.",
            "kind": GameEvent.Kind.TOURNAMENT,
            "starts_at": start,
            "registration_open": "on",
        })

        self.assertEqual(response.status_code, 302)
        self.event.refresh_from_db()
        self.assertEqual(self.event.title, "Updated Weekend Cup")

    def test_non_organizer_cannot_edit_or_cancel_event(self):
        self.client.login(username="player", password="strongpass123")

        edit_response = self.client.get(reverse("events:edit", args=[self.event.slug]))
        cancel_response = self.client.post(reverse("events:cancel", args=[self.event.pk]))

        self.assertEqual(edit_response.status_code, 403)
        self.assertEqual(cancel_response.status_code, 403)
        self.assertEqual(GameEvent.objects.get(pk=self.event.pk).status, GameEvent.Status.UPCOMING)

    def test_cancelling_event_preserves_registrations_and_closes_signups(self):
        registration = EventRegistration.objects.create(event=self.event, user=self.player)
        self.client.login(username="organizer", password="strongpass123")

        response = self.client.post(reverse("events:cancel", args=[self.event.pk]))

        self.assertEqual(response.status_code, 302)
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, GameEvent.Status.CANCELLED)
        self.assertFalse(self.event.registration_open)
        self.assertTrue(EventRegistration.objects.filter(pk=registration.pk).exists())

    def test_organizer_can_schedule_pending_match(self):
        second_player = User.objects.create_user(username="second", password="strongpass123")
        EventRegistration.objects.create(event=self.event, user=self.player)
        EventRegistration.objects.create(event=self.event, user=second_player)
        self.client.login(username="organizer", password="strongpass123")
        self.client.post(reverse("events:tournament_generate", args=[self.event.pk]))
        match = self.event.matches.get(round_number=1, match_number=1)
        scheduled_at = (timezone.now() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")

        response = self.client.post(
            reverse("events:match_schedule", args=[self.event.pk, match.pk]),
            {"scheduled_at": scheduled_at},
        )

        self.assertEqual(response.status_code, 302)
        match.refresh_from_db()
        self.assertIsNotNone(match.scheduled_at)

    def test_only_organizer_can_schedule_match_and_past_time_is_rejected(self):
        second_player = User.objects.create_user(username="second", password="strongpass123")
        EventRegistration.objects.create(event=self.event, user=self.player)
        EventRegistration.objects.create(event=self.event, user=second_player)
        self.client.force_login(self.organizer)
        self.client.post(reverse("events:tournament_generate", args=[self.event.pk]))
        match = self.event.matches.get(round_number=1, match_number=1)
        url = reverse("events:match_schedule", args=[self.event.pk, match.pk])

        self.client.force_login(self.player)
        self.assertEqual(self.client.post(url, {"scheduled_at": "2026-10-24T12:00"}).status_code, 403)

        self.client.force_login(self.organizer)
        self.client.post(url, {"scheduled_at": "2020-01-01T12:00"})
        match.refresh_from_db()
        self.assertIsNone(match.scheduled_at)