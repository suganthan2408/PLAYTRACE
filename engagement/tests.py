from datetime import date
from tempfile import TemporaryDirectory

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from admin.models import AuditLog, Build, Game, Notification
from admin.models import BugReport
from engagement.models import (
    Achievement,
    AIRequestLog,
    CompatibilityReport,
    GameIncident,
    PlaytestApplication,
    PlaytestCampaign,
    Quest,
    QuestProgress,
    RoadmapItem,
    RoadmapVote,
    UserAchievement,
    XPEvent,
)
from engagement.services import quest_period_start, record_activity, user_level, user_xp
from user.models import User


class EngagementWorkflowTests(TestCase):
    def setUp(self):
        self.media_dir = TemporaryDirectory()
        self.media_override = override_settings(MEDIA_ROOT=self.media_dir.name)
        self.media_override.enable()
        self.developer = User.objects.create_user(
            username="engagement_dev", password="test-pass-123", role=User.Role.DEVELOPER,
        )
        self.player = User.objects.create_user(
            username="engagement_player", password="test-pass-123",
        )
        self.second_player = User.objects.create_user(
            username="second_player", password="test-pass-123",
        )
        self.game = Game.objects.create(
            title="Engagement game",
            slug="engagement-game",
            description="Test title",
            created_by=self.developer,
            is_published=True,
        )

    def tearDown(self):
        self.media_override.disable()
        self.media_dir.cleanup()

    def test_idempotent_xp_completes_quests_and_achievements(self):
        quest = Quest.objects.create(
            name="Fix two verified bugs",
            description="Help ship verified fixes.",
            activity_type="bug_verified",
            target_count=2,
            reward_points=15,
        )
        achievement = Achievement.objects.create(
            name="First verified report",
            description="A report led to a verified fix.",
            activity_type="bug_verified",
            target_count=1,
            reward_points=25,
        )

        self.assertTrue(record_activity(self.player, "bug_verified", "bug:1:verified"))
        self.assertFalse(record_activity(self.player, "bug_verified", "bug:1:verified"))
        self.assertTrue(record_activity(self.player, "bug_verified", "bug:2:verified"))

        self.assertEqual(user_xp(self.player), 185)
        self.assertEqual(user_level(user_xp(self.player)), 2)
        self.assertEqual(XPEvent.objects.filter(user=self.player, activity_type="bug_verified").count(), 2)
        self.assertEqual(QuestProgress.objects.get(user=self.player, quest=quest).progress, 2)
        daily_quest = Quest.objects.get(name="Verify a bug fix today")
        self.assertEqual(
            QuestProgress.objects.get(user=self.player, quest=daily_quest).progress,
            1,
        )
        self.assertEqual(UserAchievement.objects.filter(user=self.player, achievement=achievement).count(), 1)

    def test_weekly_quest_period_starts_on_monday(self):
        quest = Quest.objects.create(
            name="Weekly activity",
            description="A weekly task.",
            activity_type="event_attended",
            cadence=Quest.Cadence.WEEKLY,
        )
        self.assertEqual(quest_period_start(quest, date(2026, 10, 25)), date(2026, 10, 19))

    def test_playtest_request_approval_and_build_download_are_authorized(self):
        build = Build.objects.create(
            game=self.game,
            submitter=self.developer,
            version="0.9.0",
            status=Build.Status.APPROVED,
            artifact=SimpleUploadedFile("playtest.zip", b"PK\x03\x04private-build"),
        )
        campaign = PlaytestCampaign.objects.create(
            game=self.game,
            build=build,
            created_by=self.developer,
            title="Closed alpha",
            description="Test the next release.",
            max_testers=1,
            status=PlaytestCampaign.Status.OPEN,
        )
        detail_url = reverse("engagement:playtest_detail", args=(campaign.pk,))
        apply_url = reverse("engagement:playtest_apply", args=(campaign.pk,))
        download_url = reverse("engagement:playtest_build_download", args=(campaign.pk,))

        self.client.login(username="engagement_player", password="test-pass-123")
        self.assertEqual(self.client.post(apply_url).status_code, 302)
        application = PlaytestApplication.objects.get(campaign=campaign, user=self.player)
        self.assertEqual(application.status, PlaytestApplication.Status.REQUESTED)
        self.assertEqual(self.client.get(download_url).status_code, 403)

        review_url = reverse(
            "engagement:playtest_review", args=(campaign.pk, application.pk),
        )
        self.client.login(username="engagement_dev", password="test-pass-123")
        self.assertEqual(self.client.post(review_url, {"decision": "APPROVED"}).status_code, 302)
        application.refresh_from_db()
        self.assertEqual(application.status, PlaytestApplication.Status.APPROVED)
        self.assertEqual(self.client.get(detail_url).status_code, 200)

        self.client.login(username="engagement_player", password="test-pass-123")
        response = self.client.get(download_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), b"PK\x03\x04private-build")

    def test_playtest_feedback_notifications_and_revocation_protect_build(self):
        build = Build.objects.create(
            game=self.game,
            submitter=self.developer,
            version="1.0.0",
            status=Build.Status.APPROVED,
            artifact=SimpleUploadedFile("playtest.zip", b"PK\x03\x04private-build"),
        )
        campaign = PlaytestCampaign.objects.create(
            game=self.game,
            build=build,
            created_by=self.developer,
            title="Feedback alpha",
            description="Try the new version.",
            status=PlaytestCampaign.Status.OPEN,
        )
        application = PlaytestApplication.objects.create(
            campaign=campaign, user=self.player,
        )
        review_url = reverse(
            "engagement:playtest_review", args=(campaign.pk, application.pk),
        )
        detail_url = reverse("engagement:playtest_detail", args=(campaign.pk,))
        download_url = reverse("engagement:playtest_build_download", args=(campaign.pk,))
        self.client.force_login(self.developer)

        approved = self.client.post(review_url, {
            "decision": PlaytestApplication.Status.APPROVED,
            "feedback": "Please focus on controller input.",
        })
        self.assertEqual(approved.status_code, 302)
        application.refresh_from_db()
        self.assertEqual(application.status, PlaytestApplication.Status.APPROVED)
        self.assertTrue(Notification.objects.filter(
            recipient=self.player,
            title__startswith="Playtest access approved:",
        ).exists())

        self.client.force_login(self.player)
        applicant_page = self.client.get(detail_url)
        self.assertContains(applicant_page, "Please focus on controller input.")
        self.assertEqual(self.client.get(download_url).status_code, 200)

        self.client.force_login(self.developer)
        revoked = self.client.post(review_url, {
            "decision": PlaytestApplication.Status.REVOKED,
            "feedback": "Access is withdrawn while the build is reviewed.",
        })
        self.assertEqual(revoked.status_code, 302)
        application.refresh_from_db()
        self.assertEqual(application.status, PlaytestApplication.Status.REVOKED)
        self.assertTrue(Notification.objects.filter(
            recipient=self.player,
            title__startswith="Playtest access revoked:",
        ).exists())
        self.assertTrue(AuditLog.objects.filter(
            actor=self.developer,
            action="playtest_application_review",
            target_id=str(application.pk),
        ).exists())

        self.client.force_login(self.player)
        revoked_page = self.client.get(detail_url)
        self.assertContains(revoked_page, "Access revoked")
        self.assertContains(
            revoked_page,
            "Access is withdrawn while the build is reviewed.",
        )
        self.assertEqual(self.client.get(download_url).status_code, 403)

    def test_roadmap_voting_is_unique_and_game_team_controls_status(self):
        item = RoadmapItem.objects.create(
            game=self.game,
            author=self.player,
            title="Add an accessibility mode",
            description="Add scalable text and color-safe indicators.",
        )
        vote_url = reverse("engagement:roadmap_vote", args=(item.pk,))
        self.client.login(username="engagement_player", password="test-pass-123")
        self.assertEqual(self.client.post(vote_url).status_code, 302)
        self.assertEqual(self.client.post(vote_url).status_code, 302)
        self.assertEqual(RoadmapVote.objects.filter(item=item, user=self.player).count(), 0)

        self.assertEqual(
            self.client.post(
                reverse("engagement:roadmap_update_status", args=(item.pk,)),
                {"status": RoadmapItem.Status.PLANNED},
            ).status_code,
            403,
        )
        self.client.login(username="engagement_dev", password="test-pass-123")
        self.assertEqual(
            self.client.post(
                reverse("engagement:roadmap_update_status", args=(item.pk,)),
                {"status": RoadmapItem.Status.PLANNED},
            ).status_code,
            302,
        )
        item.refresh_from_db()
        self.assertEqual(item.status, RoadmapItem.Status.PLANNED)

    def test_health_and_compatibility_reports_are_persisted_and_reporter_scoped(self):
        health_url = reverse("engagement:game_health", args=(self.game.slug,))
        self.client.login(username="engagement_player", password="test-pass-123")
        response = self.client.post(health_url, {
            "title": "Login outage",
            "details": "Players cannot authenticate.",
            "severity": GameIncident.Severity.MAJOR,
        })
        self.assertEqual(response.status_code, 302)
        incident = GameIncident.objects.get(game=self.game)
        self.assertEqual(incident.status, GameIncident.Status.INVESTIGATING)

        compatibility_url = reverse(
            "engagement:compatibility_submit", args=(self.game.slug,),
        )
        self.client.post(compatibility_url, {
            "platform": "Linux / Proton",
            "outcome": CompatibilityReport.Outcome.LIMITED,
            "accessibility_notes": "Subtitles need improved contrast.",
        })
        self.client.post(compatibility_url, {
            "platform": "Linux / Proton",
            "outcome": CompatibilityReport.Outcome.WORKS,
            "accessibility_notes": "Fixed in the latest build.",
        })
        self.assertEqual(
            CompatibilityReport.objects.filter(
                game=self.game, user=self.player, platform="Linux / Proton",
            ).count(),
            1,
        )

    def test_incident_creation_and_status_updates_notify_and_audit(self):
        create_url = reverse("engagement:game_health", args=(self.game.slug,))
        self.client.force_login(self.player)
        created = self.client.post(create_url, {
            "title": "Login service outage",
            "details": "Sign-in requests are failing.",
            "severity": GameIncident.Severity.MAJOR,
        })
        self.assertEqual(created.status_code, 302)
        incident = GameIncident.objects.get(game=self.game)
        self.assertTrue(Notification.objects.filter(
            recipient=self.developer,
            title__startswith="Incident reported:",
        ).exists())

        update_url = reverse("engagement:incident_update", args=(incident.pk,))
        self.client.force_login(self.developer)
        updated = self.client.post(update_url, {
            "status": GameIncident.Status.IDENTIFIED,
        })
        self.assertEqual(updated.status_code, 302)
        incident.refresh_from_db()
        self.assertEqual(incident.status, GameIncident.Status.IDENTIFIED)
        self.assertTrue(Notification.objects.filter(
            recipient=self.player,
            title__startswith="Incident update:",
        ).exists())
        self.assertTrue(AuditLog.objects.filter(
            actor=self.developer,
            action="incident_status",
            target_id=str(incident.pk),
        ).exists())


class AIAssistantTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="ai_player", password="test-pass-123")
        self.other_user = User.objects.create_user(username="other_player", password="test-pass-123")
        self.game = Game.objects.create(
            title="AI game",
            slug="ai-game",
            description="A public game.",
            is_published=True,
        )
        self.client.login(username="ai_player", password="test-pass-123")
        self.url = reverse("engagement:ai_assistant")

    @override_settings(
        PLAYTRACE_AI_API_URL="https://ai.example.test/v1/chat/completions",
        PLAYTRACE_AI_API_KEY="test-key",
        PLAYTRACE_AI_MODEL="test-model",
    )
    def test_assistant_calls_configured_provider_only_after_explicit_consent(self):
        from unittest.mock import patch

        with patch("engagement.views.complete_chat", return_value="Helpful answer") as provider:
            response = self.client.post(self.url, {
                "task": "assistant",
                "game_slug": self.game.slug,
                "prompt": "How do I report a crash?",
                "ai_consent": "yes",
            })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Helpful answer")
        provider.assert_called_once()
        self.assertEqual(AIRequestLog.objects.get().task, "assistant")

        response = self.client.post(self.url, {
            "task": "assistant",
            "game_slug": self.game.slug,
            "prompt": "A question without consent",
        })
        self.assertEqual(response.status_code, 400)

    def test_unconfigured_provider_is_reported_as_unavailable(self):
        response = self.client.post(self.url, {
            "task": "assistant",
            "game_slug": self.game.slug,
            "prompt": "Help me",
            "ai_consent": "yes",
        })
        self.assertEqual(response.status_code, 503)
        self.assertContains(response, "not configured", status_code=503)

    def test_bug_summary_cannot_be_requested_for_another_players_private_issue(self):
        bug = BugReport.objects.create(
            game=self.game,
            reporter=self.other_user,
            title="Private issue",
            description="Sensitive reproduction details.",
            reproduction_steps="Do not expose this.",
        )
        response = self.client.post(self.url, {
            "task": "summarize_bug",
            "bug_id": bug.pk,
            "ai_consent": "yes",
        })
        self.assertEqual(response.status_code, 403)

    @override_settings(
        PLAYTRACE_AI_API_URL="https://ai.example.test/v1/chat/completions",
        PLAYTRACE_AI_API_KEY="test-key",
        PLAYTRACE_AI_MODEL="test-model",
    )
    def test_ai_rate_limit_prevents_provider_call(self):
        from unittest.mock import patch

        AIRequestLog.objects.bulk_create([
            AIRequestLog(user=self.user, task="assistant") for _ in range(20)
        ])
        with patch("engagement.views.complete_chat") as provider:
            response = self.client.post(self.url, {
                "task": "assistant",
                "game_slug": self.game.slug,
                "prompt": "Too many requests",
                "ai_consent": "yes",
            })
        self.assertEqual(response.status_code, 429)
        provider.assert_not_called()
