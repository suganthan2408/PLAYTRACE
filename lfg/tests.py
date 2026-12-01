from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from admin.models import Game, Notification
from lfg.models import LFGListing, LFGReport, LFGRequest


User = get_user_model()


class LFGFlowTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="host", password="strongpass123")
        self.player = User.objects.create_user(username="player", password="strongpass123")
        self.other_player = User.objects.create_user(username="other", password="strongpass123")
        self.game = Game.objects.create(
            title="Arena Game",
            slug="arena-game",
            description="Competitive game",
            is_published=True,
        )
        self.listing = LFGListing.objects.create(
            creator=self.owner,
            game=self.game,
            title="Need one support player",
            description="Casual games, voice chat preferred.",
            region="EU West",
            language="English",
            skill_level=LFGListing.SkillLevel.INTERMEDIATE,
            preferred_role="Support",
            max_players=2,
            expires_at=timezone.now() + timedelta(days=1),
        )

    def test_listing_discovery_and_detail_render(self):
        response = self.client.get(reverse("lfg:discover"), {"game": self.game.pk})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.listing.title)
        response = self.client.get(reverse("lfg:detail", args=[self.listing.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "EU West")

    def test_discovery_filters_language_role_and_skill_level(self):
        response = self.client.get(reverse("lfg:discover"), {
            "language": "english",
            "role": "support",
            "skill_level": LFGListing.SkillLevel.INTERMEDIATE,
        })
        self.assertContains(response, self.listing.title)

        response = self.client.get(reverse("lfg:discover"), {
            "language": "French",
            "role": "support",
            "skill_level": LFGListing.SkillLevel.INTERMEDIATE,
        })
        self.assertNotContains(response, self.listing.title)

    def test_listing_reports_are_moderated_and_duplicate_submissions_are_blocked(self):
        self.client.force_login(self.player)
        response = self.client.post(
            reverse("lfg:report", args=[self.listing.pk]),
            {"reason": LFGReport.Reason.MISLEADING, "details": "The session details are false."},
        )
        self.assertEqual(response.status_code, 302)
        report = LFGReport.objects.get(listing=self.listing, reporter=self.player)
        self.client.post(
            reverse("lfg:report", args=[self.listing.pk]),
            {"reason": LFGReport.Reason.SPAM},
        )
        self.assertEqual(LFGReport.objects.filter(listing=self.listing).count(), 1)

        self.client.force_login(self.other_player)
        self.assertEqual(self.client.get(reverse("lfg:reports")).status_code, 403)
        moderator = User.objects.create_user(
            username="moderator",
            password="strong-password-123",
            role=User.Role.ADMIN,
        )
        self.client.force_login(moderator)
        self.assertContains(self.client.get(reverse("lfg:reports")), self.listing.title)
        response = self.client.post(
            reverse("lfg:review_report", args=[report.pk]),
            {"status": LFGReport.Status.ACTION_TAKEN, "review_note": "Listing reviewed."},
        )
        self.assertEqual(response.status_code, 302)
        report.refresh_from_db()
        self.assertEqual(report.status, LFGReport.Status.ACTION_TAKEN)
        self.assertEqual(report.reviewer, moderator)
        self.listing.refresh_from_db()
        self.assertFalse(self.listing.is_open)

    def test_listing_owners_cannot_report_their_own_listing(self):
        self.client.force_login(self.owner)
        response = self.client.post(
            reverse("lfg:report", args=[self.listing.pk]),
            {"reason": LFGReport.Reason.SPAM},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(LFGReport.objects.exists())

    def test_player_can_request_and_owner_can_accept_until_capacity(self):
        self.client.force_login(self.player)
        response = self.client.post(
            reverse("lfg:request", args=[self.listing.pk]),
            {"message": "I can fill support."},
        )
        self.assertEqual(response.status_code, 302)
        join_request = LFGRequest.objects.get(listing=self.listing, user=self.player)
        self.assertEqual(join_request.status, LFGRequest.Status.PENDING)

        self.client.force_login(self.owner)
        response = self.client.post(
            reverse("lfg:decide", args=[self.listing.pk, join_request.pk]),
            {"action": "accept"},
        )
        self.assertEqual(response.status_code, 302)
        join_request.refresh_from_db()
        self.assertEqual(join_request.status, LFGRequest.Status.ACCEPTED)
        self.assertTrue(self.listing.is_full)

        self.client.force_login(self.other_player)
        self.client.post(reverse("lfg:request", args=[self.listing.pk]))
        self.assertFalse(LFGRequest.objects.filter(listing=self.listing, user=self.other_player).exists())

    def test_only_listing_owner_can_decide_requests(self):
        join_request = LFGRequest.objects.create(listing=self.listing, user=self.player)
        self.client.force_login(self.other_player)

        response = self.client.post(
            reverse("lfg:decide", args=[self.listing.pk, join_request.pk]),
            {"action": "accept"},
        )

        self.assertEqual(response.status_code, 403)
        join_request.refresh_from_db()
        self.assertEqual(join_request.status, LFGRequest.Status.PENDING)

    def test_join_request_and_decision_notify_both_players(self):
        self.client.force_login(self.player)
        self.client.post(
            reverse("lfg:request", args=[self.listing.pk]),
            {"message": "Ready to play"},
        )
        join_request = LFGRequest.objects.get(listing=self.listing, user=self.player)
        self.assertTrue(Notification.objects.filter(
            recipient=self.owner, title__icontains="Join request",
        ).exists())

        self.client.force_login(self.owner)
        self.client.post(
            reverse("lfg:decide", args=[self.listing.pk, join_request.pk]),
            {"action": "accept"},
        )
        self.assertTrue(Notification.objects.filter(
            recipient=self.player, title__icontains="Request accepted",
        ).exists())

    def test_expired_listings_are_not_discoverable_or_joinable(self):
        self.listing.expires_at = timezone.now() - timedelta(minutes=1)
        self.listing.save(update_fields=("expires_at",))
        self.client.force_login(self.player)

        response = self.client.get(reverse("lfg:discover"))
        self.assertNotContains(response, self.listing.title)
        response = self.client.post(reverse("lfg:request", args=[self.listing.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(LFGRequest.objects.filter(listing=self.listing, user=self.player).exists())

    def test_listing_creation_requires_login_and_published_game(self):
        self.assertEqual(self.client.get(reverse("lfg:create")).status_code, 302)
        self.client.force_login(self.owner)
        response = self.client.post(reverse("lfg:create"), {
            "game": self.game.pk,
            "title": "Looking for two players",
            "description": "Join the session",
            "region": "NA",
            "language": "English",
            "skill_level": LFGListing.SkillLevel.ANY,
            "preferred_role": "Flex",
            "max_players": 4,
            "expires_at": (timezone.now() + timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M"),
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(LFGListing.objects.filter(title="Looking for two players", creator=self.owner).exists())

    def test_only_owner_can_edit_active_listing(self):
        start = (timezone.now() + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M")
        url = reverse("lfg:edit", args=[self.listing.pk])
        self.client.force_login(self.other_player)
        self.assertEqual(self.client.get(url).status_code, 404)

        self.client.force_login(self.owner)
        response = self.client.post(url, {
            "game": self.game.pk,
            "title": "Updated teammate request",
            "description": "Need a support player for ranked.",
            "region": "EU Central",
            "language": "English",
            "skill_level": LFGListing.SkillLevel.ADVANCED,
            "preferred_role": "Support",
            "max_players": 3,
            "expires_at": start,
        })
        self.assertEqual(response.status_code, 302)
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.title, "Updated teammate request")