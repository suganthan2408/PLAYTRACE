from io import BytesIO
from tempfile import TemporaryDirectory

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from PIL import Image

from community.models import ChannelMessage, GamingServer, ModerationReport, ServerChannel
from admin.models import (
    AuditLog,
    BugActivity,
    BugComment,
    BugReport,
    Build,
    FixSubmission,
    Game,
    GameOwnership,
    GameScreenshot,
    Notification,
    PatchNote,
    QAReview,
    Release,
)
from engagement.models import XPEvent
from user.models import User


class AdminWorkflowTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="admin", password="Strong-pass-123", role=User.Role.ADMIN,
        )
        self.player = User.objects.create_user(
            username="player", password="Strong-pass-123", role=User.Role.USER,
        )
        self.developer = User.objects.create_user(
            username="developer", password="Strong-pass-123", role=User.Role.DEVELOPER,
        )
        self.game = Game.objects.create(
            title="Lifecycle Game", slug="lifecycle-game",
            description="Test game", is_published=True,
        )
        self.client.force_login(self.admin)

    def create_bug(self, **kwargs):
        values = {
            "game": self.game,
            "reporter": self.player,
            "developer": self.developer,
            "title": "Test issue",
            "description": "It fails.",
            "reproduction_steps": "Launch and retry.",
            "status": BugReport.Status.IN_PROGRESS,
        }
        values.update(kwargs)
        return BugReport.objects.create(**values)

    def test_dashboard_uses_database_totals(self):
        self.create_bug(severity=BugReport.Severity.CRITICAL)
        published_game_count = Game.objects.filter(is_published=True).count()
        response = self.client.get(reverse("playtrace_admin:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'aria-label="Control panel navigation"')
        self.assertContains(response, "ADMIN CONSOLE")
        for label in (
            "Dashboard",
            "Game Management",
            "User Management",
            "Developer Management",
            "Creator Channels",
            "Bug Triage",
            "Build Review",
            "Release Management",
            "Audit Logs",
        ):
            self.assertContains(response, f">{label}</a>")
        self.assertNotContains(response, "View public site")
        self.assertNotContains(response, 'aria-label="Main navigation"')
        self.assertNotContains(response, ">Discover</a>")
        self.assertNotContains(response, ">Communities</a>")
        self.assertEqual(
            response.content.count(
                f'href="{reverse("playtrace_admin:creator_channels")}"'.encode(),
            ),
            2,
        )
        self.assertEqual(response.context["user_count"], 3)
        self.assertEqual(response.context["published_game_count"], published_game_count)
        self.assertEqual(response.context["critical_bug_count"], 1)
        self.assertContains(response, "Control center")
        self.assertContains(response, "Quick access")
        self.assertContains(response, reverse("playtrace_admin:game_create"))

    def test_non_admin_cannot_access_admin_routes(self):
        admin_urls = (
            reverse("playtrace_admin:dashboard"),
            reverse("playtrace_admin:game_list"),
            reverse("playtrace_admin:game_create"),
            reverse("playtrace_admin:user_list"),
            reverse("playtrace_admin:developer_list"),
            reverse("playtrace_admin:creator_channels"),
            reverse("playtrace_admin:bug_list"),
            reverse("playtrace_admin:build_list"),
            reverse("playtrace_admin:release_list"),
            reverse("playtrace_admin:audit_log"),
            reverse("playtrace_admin:community_moderation"),
        )
        for account in (self.player, self.developer):
            self.client.force_login(account)
            for url in admin_urls:
                with self.subTest(role=account.role, url=url):
                    self.assertEqual(self.client.get(url).status_code, 403)

    def test_non_admin_cannot_review_platform_reports_or_modify_audit_records(self):
        server = GamingServer.objects.create(
            name="Security review community",
            slug="security-review-community",
            owner=self.player,
        )
        report = ModerationReport.objects.create(
            server=server,
            reporter=self.player,
            reason=ModerationReport.Reason.OTHER,
            details="Authorization regression.",
        )
        log_entry = AuditLog.objects.create(
            actor=self.admin,
            action="security_test",
            target_type="test",
            target_id="audit-entry",
            details="Must remain unchanged.",
        )
        audit_url = reverse("playtrace_admin:audit_log")
        review_url = reverse(
            "playtrace_admin:community_moderation_review",
            args=(report.pk,),
        )
        for account in (self.player, self.developer):
            with self.subTest(role=account.role):
                self.client.force_login(account)
                self.assertEqual(self.client.get(audit_url).status_code, 403)
                self.assertEqual(self.client.post(audit_url).status_code, 403)
                self.assertEqual(self.client.post(
                    review_url,
                    {"status": ModerationReport.Status.RESOLVED},
                ).status_code, 403)

        report.refresh_from_db()
        log_entry.refresh_from_db()
        self.assertEqual(report.status, ModerationReport.Status.OPEN)
        self.assertIsNone(report.reviewed_by)
        self.assertEqual(log_entry.action, "security_test")
        self.assertEqual(log_entry.details, "Must remain unchanged.")
        self.assertEqual(AuditLog.objects.count(), 1)

    def test_admin_is_redirected_from_public_pages_to_admin_dashboard(self):
        for url in (
            reverse("user:discover"),
            reverse("user:store"),
            reverse("user:profile"),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertRedirects(response, reverse("playtrace_admin:dashboard"))

    def test_admin_password_page_keeps_admin_navigation(self):
        response = self.client.get(reverse("user:password_change"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'aria-label="Control panel navigation"')
        self.assertNotContains(response, 'aria-label="Main navigation"')

    def test_game_list_and_detail_use_live_catalog_records(self):
        self.game.genre = Game.Genre.ACTION
        self.game.version = "1.0.0"
        self.game.save(update_fields=("genre", "version"))
        listing = self.client.get(reverse("playtrace_admin:game_list"))
        self.assertContains(listing, "Lifecycle Game")
        self.assertContains(listing, "Action")
        self.assertContains(listing, "1.0.0")
        detail = self.client.get(reverse("playtrace_admin:game_detail", args=(self.game.pk,)))
        self.assertContains(detail, "Lifecycle Game")
        self.assertContains(detail, "Recent reports")
        self.assertContains(detail, "Releases")

    def test_game_crud_and_post_only_delete(self):
        response = self.client.post(reverse("playtrace_admin:game_create"), {
            "title": "New game",
            "slug": "new-game",
            "description": "A description",
            "is_published": "on",
        })
        self.assertRedirects(response, reverse("playtrace_admin:game_list"))
        new_game = Game.objects.get(slug="new-game")
        self.assertTrue(new_game.is_published)
        edit_response = self.client.post(reverse("playtrace_admin:game_edit", args=(new_game.pk,)), {
            "title": "Renamed",
            "slug": "renamed",
            "description": "Updated",
        })
        self.assertRedirects(edit_response, reverse("playtrace_admin:game_list"))
        self.assertEqual(Game.objects.get(pk=new_game.pk).title, "Renamed")
        delete_url = reverse("playtrace_admin:game_delete", args=(new_game.pk,))
        self.assertEqual(self.client.get(delete_url).status_code, 405)
        self.client.post(delete_url)
        self.assertFalse(Game.objects.filter(pk=new_game.pk).exists())
        self.assertTrue(AuditLog.objects.filter(
            actor=self.admin,
            action="game_delete",
            target_type="game",
            target_id=str(new_game.pk),
        ).exists())

    def test_screenshot_upload_and_delete_are_audited(self):
        image_buffer = BytesIO()
        Image.new("RGB", (2, 2), color="blue").save(image_buffer, format="PNG")
        image_content = image_buffer.getvalue()
        with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            upload = self.client.post(
                reverse("playtrace_admin:screenshot_upload", args=(self.game.pk,)),
                {
                    "caption": "Gameplay",
                    "image": SimpleUploadedFile(
                        "gameplay.png", image_content, content_type="image/png",
                    ),
                },
            )
            self.assertRedirects(
                upload,
                reverse("playtrace_admin:game_detail", args=(self.game.pk,)),
            )
            screenshot = GameScreenshot.objects.get(game=self.game)
            self.assertTrue(AuditLog.objects.filter(
                actor=self.admin,
                action="screenshot_upload",
                target_type="game_screenshot",
                target_id=str(screenshot.pk),
            ).exists())

            deleted = self.client.post(
                reverse("playtrace_admin:screenshot_delete", args=(screenshot.pk,)),
            )
            self.assertRedirects(
                deleted,
                reverse("playtrace_admin:game_detail", args=(self.game.pk,)),
            )
            self.assertFalse(GameScreenshot.objects.filter(pk=screenshot.pk).exists())
            self.assertTrue(AuditLog.objects.filter(
                actor=self.admin,
                action="screenshot_delete",
                target_type="game_screenshot",
                target_id=str(screenshot.pk),
            ).exists())

    def test_game_delete_preserves_ownership_history(self):
        GameOwnership.objects.create(user=self.player, game=self.game)
        response = self.client.post(reverse("playtrace_admin:game_delete", args=(self.game.pk,)))
        self.assertRedirects(response, reverse("playtrace_admin:game_list"))
        self.assertTrue(Game.objects.filter(pk=self.game.pk).exists())
        self.assertTrue(GameOwnership.objects.filter(user=self.player, game=self.game).exists())

    def test_game_delete_requires_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        response = client.post(reverse("playtrace_admin:game_delete", args=(self.game.pk,)))
        self.assertEqual(response.status_code, 403)

    def test_invalid_assignee_is_rejected_and_valid_assignment_persists(self):
        bug = self.create_bug(developer=None)
        url = reverse("playtrace_admin:bug_detail", args=(bug.pk,))
        invalid = self.client.post(url, {
            "severity": BugReport.Severity.HIGH,
            "priority": BugReport.Priority.HIGH,
            "developer": self.player.pk,
            "status": BugReport.Status.TRIAGED,
        })
        self.assertEqual(invalid.status_code, 200)
        bug.refresh_from_db()
        self.assertIsNone(bug.developer)
        self.client.post(url, {
            "severity": BugReport.Severity.HIGH,
            "priority": BugReport.Priority.HIGH,
            "developer": self.developer.pk,
            "status": BugReport.Status.TRIAGED,
        })
        bug.refresh_from_db()
        self.assertEqual(bug.developer, self.developer)
        self.assertTrue(BugActivity.objects.filter(bug=bug, message__startswith="Assigned").exists())
        self.assertTrue(Notification.objects.filter(recipient=self.developer, bug=bug).exists())
        self.assertTrue(AuditLog.objects.filter(
            actor=self.admin, action="bug_triage", target_id=str(bug.pk),
        ).exists())
        triage_page = self.client.get(url)
        self.assertContains(triage_page, "Triage and assignment")
        self.assertContains(triage_page, self.developer.username)

    def test_admin_bug_comment_notifies_reporter_and_assigned_developer(self):
        bug = self.create_bug()
        self.client.post(
            reverse("playtrace_admin:bug_comment", args=(bug.pk,)),
            {"body": "x" * 2001},
        )
        self.assertFalse(BugComment.objects.filter(bug=bug).exists())
        response = self.client.post(
            reverse("playtrace_admin:bug_comment", args=(bug.pk,)),
            {"body": "Please verify the next build."},
        )
        self.assertRedirects(
            response,
            reverse("playtrace_admin:bug_detail", args=(bug.pk,)),
        )
        self.assertTrue(BugComment.objects.filter(
            bug=bug,
            author=self.admin,
            body="Please verify the next build.",
        ).exists())
        self.assertTrue(Notification.objects.filter(
            recipient=self.player,
            bug=bug,
            title__startswith="New comment:",
        ).exists())
        self.assertTrue(Notification.objects.filter(
            recipient=self.developer,
            bug=bug,
            title__startswith="New comment:",
        ).exists())
        self.assertFalse(Notification.objects.filter(
            recipient=self.admin, bug=bug, title__startswith="New comment:",
        ).exists())
        self.assertTrue(AuditLog.objects.filter(
            actor=self.admin, action="bug_comment", target_id=str(bug.pk),
        ).exists())

    def test_report_video_upload_is_private_and_available_to_assigned_roles(self):
        bug = self.create_bug()
        unauthorized_developer = User.objects.create_user(
            username="unassigned-developer", role=User.Role.DEVELOPER,
        )
        video_data = b"\x00\x00\x00\x18ftypisom"
        with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            bug.video.save(
                "report.mp4",
                SimpleUploadedFile("report.mp4", video_data, content_type="video/mp4"),
            )
            video_url = reverse(
                "playtrace_admin:protected_upload",
                kwargs={"kind": "video", "object_id": bug.pk},
            )
            self.client.force_login(self.player)
            player_response = self.client.get(video_url)
            self.assertEqual(player_response.status_code, 200)
            player_response.close()
            self.client.force_login(self.developer)
            response = self.client.get(video_url)
            try:
                self.assertEqual(response.status_code, 200)
                self.assertEqual(b"".join(response.streaming_content), video_data)
            finally:
                response.close()
            self.client.force_login(unauthorized_developer)
            self.assertEqual(self.client.get(video_url).status_code, 404)

    def test_platform_admin_can_review_cross_server_community_reports(self):
        server = GamingServer.objects.create(
            name="Reported community",
            slug="reported-community",
            owner=self.player,
        )
        channel = ServerChannel.objects.create(server=server, name="general")
        message = ChannelMessage.objects.create(
            channel=channel, author=self.developer, body="Reported content",
        )
        report = ModerationReport.objects.create(
            server=server,
            reporter=self.player,
            message=message,
            reason=ModerationReport.Reason.HARASSMENT,
            details="Please review this report.",
        )
        queue_url = reverse("playtrace_admin:community_moderation")
        response = self.client.get(queue_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Reported community")
        self.assertContains(response, "Please review this report.")

        review_url = reverse(
            "playtrace_admin:community_moderation_review",
            args=(report.pk,),
        )
        reviewed = self.client.post(review_url, {
            "status": ModerationReport.Status.RESOLVED,
            "reviewer_note": "Reviewed by platform staff.",
        })
        self.assertRedirects(reviewed, queue_url)
        report.refresh_from_db()
        self.assertEqual(report.status, ModerationReport.Status.RESOLVED)
        self.assertEqual(report.reviewed_by, self.admin)

        self.client.force_login(self.player)
        self.assertEqual(self.client.get(queue_url).status_code, 403)

    def test_admin_cannot_start_work_without_triaging_reported_bug(self):
        bug = self.create_bug(status=BugReport.Status.REPORTED)
        response = self.client.post(reverse("playtrace_admin:bug_detail", args=(bug.pk,)), {
            "severity": BugReport.Severity.HIGH,
            "priority": BugReport.Priority.HIGH,
            "developer": self.developer.pk,
            "status": BugReport.Status.IN_PROGRESS,
        })
        self.assertEqual(response.status_code, 200)
        bug.refresh_from_db()
        self.assertEqual(bug.status, BugReport.Status.REPORTED)

    def test_last_active_admin_cannot_be_deactivated(self):
        response = self.client.post(reverse("playtrace_admin:user_edit", args=(self.admin.pk,)), {
            "first_name": "",
            "last_name": "",
            "email": "",
            "role": User.Role.ADMIN,
            "is_active": "",
        })
        self.assertEqual(response.status_code, 200)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)

    def test_failed_qa_cannot_pass_release_gate(self):
        bug = self.create_bug()
        fix = FixSubmission.objects.create(
            bug=bug, developer=self.developer, fix_details="Attempted correction.",
        )
        build = Build.objects.create(
            game=self.game, bug=bug, fix_submission=fix,
            submitter=self.developer, version="0.2.0",
        )
        response = self.client.post(reverse("playtrace_admin:build_detail", args=(build.pk,)), {
            "decision": QAReview.Decision.FAIL,
            "feedback": "The crash still occurs.",
        })
        self.assertRedirects(response, reverse("playtrace_admin:build_detail", args=(build.pk,)))
        build.refresh_from_db()
        fix.refresh_from_db()
        bug.refresh_from_db()
        self.assertEqual(build.status, Build.Status.REJECTED)
        self.assertEqual(fix.status, FixSubmission.Status.FAILED)
        self.assertEqual(bug.status, BugReport.Status.IN_PROGRESS)
        self.assertEqual(QAReview.objects.filter(build=build).count(), 1)
        release = Release.objects.create(game=self.game, version="0.2.0", created_by=self.admin)
        PatchNote.objects.create(release=release, title="Draft", content="Release notes.")
        release.builds.add(build)
        with self.assertRaises(ValidationError):
            release.publish(self.admin)

    def test_developer_cannot_review_own_build_even_after_role_change(self):
        bug = self.create_bug()
        build = Build.objects.create(game=self.game, bug=bug, submitter=self.developer, version="0.3")
        self.developer.role = User.Role.ADMIN
        self.developer.save(update_fields=("role",))
        self.client.force_login(self.developer)
        response = self.client.post(reverse("playtrace_admin:build_detail", args=(build.pk,)), {
            "decision": QAReview.Decision.PASS,
            "feedback": "Passed",
        })
        self.assertEqual(response.status_code, 403)
        build.refresh_from_db()
        self.assertEqual(build.status, Build.Status.SUBMITTED)
        self.assertFalse(QAReview.objects.filter(build=build).exists())

    def test_passed_qa_publishes_notes_and_notifies_owners(self):
        GameOwnership.objects.create(user=self.player, game=self.game)
        bug = self.create_bug()
        fix = FixSubmission.objects.create(
            bug=bug, developer=self.developer, fix_details="Fixed the crash.",
        )
        build = Build.objects.create(
            game=self.game, bug=bug, fix_submission=fix,
            submitter=self.developer, version="1.0.1",
        )
        qa = self.client.post(reverse("playtrace_admin:build_detail", args=(build.pk,)), {
            "decision": QAReview.Decision.PASS,
            "feedback": "Verified on supported test configuration.",
        })
        self.assertRedirects(qa, reverse("playtrace_admin:build_detail", args=(build.pk,)))
        build.refresh_from_db()
        fix.refresh_from_db()
        bug.refresh_from_db()
        self.assertEqual(build.status, Build.Status.APPROVED)
        self.assertEqual(fix.status, FixSubmission.Status.PASSED)
        self.assertEqual(bug.status, BugReport.Status.VERIFIED)
        self.assertTrue(QAReview.objects.filter(build=build, decision=QAReview.Decision.PASS).exists())
        self.assertTrue(XPEvent.objects.filter(
            user=self.player, activity_type="bug_verified",
        ).exists())
        self.assertTrue(XPEvent.objects.filter(
            user=self.developer, activity_type="fix_approved",
        ).exists())

        release = Release.objects.create(game=self.game, version="1.0.1", created_by=self.admin)
        release.builds.add(build)
        PatchNote.objects.create(release=release, title="Stability fix", content="Fixed startup crash.")
        release.publish(self.admin)
        release.refresh_from_db()
        self.assertEqual(release.status, Release.Status.PUBLISHED)
        self.assertTrue(release.patch_notes.get().is_published)
        self.assertTrue(Notification.objects.filter(recipient=self.player, release=release).exists())
        self.client.force_login(self.player)
        public_notes = self.client.get(reverse("user:patch_notes"))
        self.assertContains(public_notes, "Fixed startup crash.")

    def test_release_rejects_empty_and_non_approved_build_sets(self):
        release = Release.objects.create(game=self.game, version="draft", created_by=self.admin)
        PatchNote.objects.create(release=release, title="Notes", content="Draft notes")
        with self.assertRaises(ValidationError):
            release.publish(self.admin)
        build = Build.objects.create(game=self.game, submitter=self.developer, version="draft")
        release.builds.add(build)
        with self.assertRaises(ValidationError):
            release.publish(self.admin)
