from django.test import TestCase
from django.urls import reverse

from admin.models import (
    AuditLog,
    BugActivity,
    BugComment,
    BugReport,
    Build,
    FixSubmission,
    Game,
    GameOwnership,
    Notification,
    PatchNote,
    Release,
)
from user.models import User


class DeveloperWorkflowTests(TestCase):
    def setUp(self):
        self.developer = User.objects.create_user(
            username="dev", password="Strong-pass-123", role=User.Role.DEVELOPER,
        )
        self.other_developer = User.objects.create_user(
            username="otherdev", password="Strong-pass-123", role=User.Role.DEVELOPER,
        )
        self.player = User.objects.create_user(username="player", password="Strong-pass-123")
        self.game = Game.objects.create(title="Game", slug="game", description="Game")
        self.bug = BugReport.objects.create(
            game=self.game, reporter=self.player, developer=self.developer,
            title="Assigned issue", description="Crash", reproduction_steps="Start game",
            status=BugReport.Status.IN_PROGRESS,
        )
        self.client.force_login(self.developer)

    def test_developer_only_sees_assigned_bugs(self):
        BugReport.objects.create(
            game=self.game, reporter=self.player, developer=self.other_developer,
            title="Other issue", description="Hidden", reproduction_steps="",
        )
        response = self.client.get(reverse("developer:dashboard"))
        self.assertContains(response, "Assigned issue")
        self.assertContains(response, 'aria-label="Developer workspace navigation"')
        self.assertContains(response, "DEVELOPER WORKSPACE")
        self.assertContains(
            response,
            f'aria-label="Open bug {self.bug.reference}: Assigned issue"',
        )
        self.assertNotContains(response, 'aria-label="Main navigation"')
        self.assertNotContains(response, "Other issue")
        self.assertEqual(self.client.get(
            reverse("developer:bug_detail", args=(self.bug.pk + 1,)),
        ).status_code, 404)

    def test_assigned_developer_can_see_structured_report_details(self):
        self.bug.expected_behavior = "The player returns to the main menu."
        self.bug.actual_behavior = "The application freezes."
        self.bug.environment_info = "Windows 11, version 0.4.0"
        self.bug.save(update_fields=("expected_behavior", "actual_behavior", "environment_info"))
        response = self.client.get(reverse("developer:bug_detail", args=(self.bug.pk,)))
        self.assertContains(response, 'aria-label="Developer workspace navigation"')
        self.assertNotContains(response, 'aria-label="Main navigation"')
        self.assertContains(response, "Expected behavior")
        self.assertContains(response, "The player returns to the main menu.")
        self.assertContains(response, "The application freezes.")
        self.assertContains(response, "Windows 11, version 0.4.0")

    def test_developer_can_save_investigation_without_privileged_status_change(self):
        response = self.client.post(reverse("developer:bug_detail", args=(self.bug.pk,)), {
            "action": "save_notes",
            "investigation_notes": "Reproduced on a clean profile.",
            "status": BugReport.Status.VERIFIED,
            "developer": self.other_developer.pk,
        })
        self.assertRedirects(response, reverse("developer:bug_detail", args=(self.bug.pk,)))
        self.bug.refresh_from_db()
        self.assertEqual(self.bug.investigation_notes, "Reproduced on a clean profile.")
        self.assertEqual(self.bug.status, BugReport.Status.IN_PROGRESS)
        self.assertEqual(self.bug.developer, self.developer)

    def test_fix_and_build_submission_persists_and_moves_bug_to_qa(self):
        response = self.client.post(
            reverse("developer:bug_detail", args=(self.bug.pk,)),
            {
                "action": "submit_fix",
                "fix-fix_details": "Fixed null check in startup flow.",
                "fix-commit_reference": "https://github.com/example/game/commit/abc123",
                "fix-version": "0.4.0",
            },
        )
        self.assertRedirects(response, reverse("developer:bug_detail", args=(self.bug.pk,)))
        self.bug.refresh_from_db()
        fix = FixSubmission.objects.get(bug=self.bug)
        build = Build.objects.get(fix_submission=fix)
        self.assertEqual(build.version, "0.4.0")
        self.assertEqual(build.status, Build.Status.SUBMITTED)
        self.assertEqual(fix.developer, self.developer)
        self.assertEqual(self.bug.status, BugReport.Status.FIX_SUBMITTED)
        self.assertTrue(BugActivity.objects.filter(bug=self.bug, message__contains="submitted for QA").exists())
        admin = User.objects.create_user(
            username="qa-admin", password="Strong-pass-123", role=User.Role.ADMIN,
        )
        self.bug.status = BugReport.Status.IN_PROGRESS
        self.bug.save(update_fields=("status",))
        self.client.post(
            reverse("developer:bug_detail", args=(self.bug.pk,)),
            {
                "action": "submit_fix",
                "fix-fix_details": "Second attempt.",
                "fix-version": "0.4.1",
            },
        )
        self.assertTrue(Notification.objects.filter(
            recipient=admin, title="Fix submitted: Assigned issue",
        ).exists())

    def test_assigned_developer_can_start_work_from_triaged(self):
        self.bug.status = BugReport.Status.TRIAGED
        self.bug.save(update_fields=("status",))
        response = self.client.post(reverse("developer:bug_detail", args=(self.bug.pk,)), {
            "action": "start_work",
        })
        self.assertRedirects(response, reverse("developer:bug_detail", args=(self.bug.pk,)))
        self.bug.refresh_from_db()
        self.assertEqual(self.bug.status, BugReport.Status.IN_PROGRESS)
        self.assertTrue(BugActivity.objects.filter(bug=self.bug, message="Developer started investigation.").exists())

    def test_developer_comment_notifies_reporter_and_is_audited(self):
        admin = User.objects.create_user(
            username="comment-admin", role=User.Role.ADMIN,
        )
        response = self.client.post(
            reverse("developer:bug_detail", args=(self.bug.pk,)),
            {
                "action": "add_comment",
                "body": "I have reproduced the reported issue.",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(BugComment.objects.filter(
            bug=self.bug,
            author=self.developer,
            body="I have reproduced the reported issue.",
        ).exists())
        self.assertTrue(Notification.objects.filter(
            recipient=self.player,
            bug=self.bug,
            title__startswith="New comment:",
        ).exists())
        self.assertTrue(Notification.objects.filter(
            recipient=admin,
            bug=self.bug,
            title__startswith="New comment:",
        ).exists())
        self.assertFalse(Notification.objects.filter(
            recipient=self.developer, bug=self.bug, title__startswith="New comment:",
        ).exists())
        self.assertTrue(AuditLog.objects.filter(
            actor=self.developer, action="bug_comment", target_id=str(self.bug.pk),
        ).exists())

    def test_developer_comment_rejects_oversized_body(self):
        response = self.client.post(
            reverse("developer:bug_detail", args=(self.bug.pk,)),
            {"action": "add_comment", "body": "x" * 2001},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(BugComment.objects.filter(bug=self.bug).exists())
        self.assertFalse(Notification.objects.filter(
            bug=self.bug, title__startswith="New comment:",
        ).exists())

    def test_assigned_developer_cannot_start_work_from_reported(self):
        self.bug.status = BugReport.Status.REPORTED
        self.bug.save(update_fields=("status",))
        page = self.client.get(reverse("developer:bug_detail", args=(self.bug.pk,)))
        self.assertNotContains(page, "Start investigation")
        response = self.client.post(reverse("developer:bug_detail", args=(self.bug.pk,)), {
            "action": "start_work",
        })
        self.assertRedirects(response, reverse("developer:bug_detail", args=(self.bug.pk,)))
        self.bug.refresh_from_db()
        self.assertEqual(self.bug.status, BugReport.Status.REPORTED)
        self.assertFalse(BugActivity.objects.filter(
            bug=self.bug, message="Developer started investigation.",
        ).exists())

    def test_developer_cannot_start_unassigned_or_other_developers_bug(self):
        for assignee in (None, self.other_developer):
            with self.subTest(assignee=assignee):
                bug = BugReport.objects.create(
                    game=self.game,
                    reporter=self.player,
                    developer=assignee,
                    title="Unavailable issue",
                    description="Not assigned to this developer.",
                    reproduction_steps="",
                    status=BugReport.Status.TRIAGED,
                )
                response = self.client.post(
                    reverse("developer:bug_detail", args=(bug.pk,)),
                    {"action": "start_work"},
                )
                self.assertEqual(response.status_code, 404)
                bug.refresh_from_db()
                self.assertEqual(bug.status, BugReport.Status.TRIAGED)

    def test_developer_cannot_submit_fix_for_other_assignees_or_out_of_workflow(self):
        self.bug.status = BugReport.Status.REPORTED
        self.bug.save(update_fields=("status",))
        response = self.client.post(reverse("developer:bug_detail", args=(self.bug.pk,)), {
            "action": "submit_fix",
            "fix-fix_details": "Attempt",
            "fix-version": "0.1",
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(FixSubmission.objects.exists())
        self.assertEqual(
            self.client.get(reverse("playtrace_admin:dashboard")).status_code,
            403,
        )

    def test_complete_report_assignment_qa_resubmission_and_release_workflow(self):
        admin = User.objects.create_user(
            username="workflow-admin",
            password="workflow-admin-password",
            role=User.Role.ADMIN,
        )
        self.game.is_published = True
        self.game.save(update_fields=("is_published",))
        GameOwnership.objects.create(user=self.player, game=self.game)

        self.client.force_login(self.player)
        report_response = self.client.post(reverse("user:report_bug_any"), {
            "game": self.game.pk,
            "title": "Crash on launch",
            "description": "The game crashes when the main menu opens.",
            "bug_type": BugReport.BugType.CRASH,
            "severity": BugReport.Severity.HIGH,
            "affected_version": "0.4.0",
            "expected_behavior": "The main menu opens.",
            "actual_behavior": "The game crashes.",
            "reproduction_steps": "Launch the game and wait for the main menu.",
        })
        self.assertRedirects(report_response, reverse("user:my_bugs"))
        bug = BugReport.objects.get(title="Crash on launch")
        self.assertEqual(bug.reporter, self.player)
        self.assertEqual(bug.status, BugReport.Status.REPORTED)

        self.client.force_login(admin)
        triage_response = self.client.post(
            reverse("playtrace_admin:bug_detail", args=(bug.pk,)),
            {
                "severity": BugReport.Severity.HIGH,
                "priority": BugReport.Priority.HIGH,
                "developer": self.developer.pk,
                "status": BugReport.Status.TRIAGED,
            },
        )
        self.assertRedirects(
            triage_response,
            reverse("playtrace_admin:bug_detail", args=(bug.pk,)),
        )
        bug.refresh_from_db()
        self.assertEqual(bug.developer, self.developer)

        self.client.force_login(self.developer)
        dashboard = self.client.get(reverse("developer:dashboard"))
        self.assertContains(dashboard, "Crash on launch")
        self.assertContains(dashboard, reverse("developer:bug_detail", args=(bug.pk,)))
        detail_url = reverse("developer:bug_detail", args=(bug.pk,))
        self.assertContains(self.client.get(detail_url), "Start investigation")
        self.client.post(detail_url, {"action": "start_work"})
        self.client.post(detail_url, {
            "action": "save_notes",
            "investigation_notes": "Reproduced and isolated the startup exception.",
        })
        self.client.post(detail_url, {
            "action": "add_comment",
            "body": "The exception occurs during menu initialization.",
        })
        self.assertTrue(BugComment.objects.filter(
            bug=bug, author=self.developer,
            body="The exception occurs during menu initialization.",
        ).exists())

        def submit_fix(version, details):
            response = self.client.post(detail_url, {
                "action": "submit_fix",
                "fix-fix_details": details,
                "fix-commit_reference": "",
                "fix-version": version,
            })
            self.assertRedirects(response, detail_url)
            return Build.objects.get(version=version, bug=bug)

        first_build = submit_fix("0.4.1", "Guard the menu initialization path.")
        self.assertEqual(first_build.status, Build.Status.SUBMITTED)
        self.assertEqual(BugReport.objects.get(pk=bug.pk).status, BugReport.Status.FIX_SUBMITTED)

        self.client.force_login(admin)
        qa_url = reverse("playtrace_admin:build_detail", args=(first_build.pk,))
        rejected = self.client.post(qa_url, {
            "decision": "FAIL",
            "feedback": "The game still crashes when a saved profile is loaded.",
        })
        self.assertRedirects(rejected, qa_url)
        first_build.refresh_from_db()
        bug.refresh_from_db()
        self.assertEqual(first_build.status, Build.Status.REJECTED)
        self.assertEqual(bug.status, BugReport.Status.IN_PROGRESS)
        feedback_notice = Notification.objects.get(
            recipient=self.developer,
            title="QA feedback: Crash on launch",
            bug=bug,
        )
        self.assertIn("saved profile", feedback_notice.message)

        self.client.force_login(self.developer)
        inbox = self.client.get(reverse("user:notifications"))
        self.assertContains(inbox, "The game still crashes when a saved profile is loaded.")
        detail = self.client.get(detail_url)
        self.assertContains(detail, "The game still crashes when a saved profile is loaded.")
        self.assertContains(detail, "Submit fix and build")
        second_build = submit_fix("0.4.2", "Also handle the saved-profile initialization path.")
        self.assertEqual(second_build.status, Build.Status.SUBMITTED)

        self.client.force_login(admin)
        second_qa_url = reverse("playtrace_admin:build_detail", args=(second_build.pk,))
        passed = self.client.post(second_qa_url, {
            "decision": "PASS",
            "feedback": "Verified with a clean install and saved profile.",
        })
        self.assertRedirects(passed, second_qa_url)
        second_build.refresh_from_db()
        bug.refresh_from_db()
        self.assertEqual(second_build.status, Build.Status.APPROVED)
        self.assertEqual(bug.status, BugReport.Status.VERIFIED)
        self.assertTrue(Notification.objects.filter(
            recipient=self.developer,
            title="QA feedback: Crash on launch",
            message__contains="approved",
        ).exists())

        create_release = self.client.post(reverse("playtrace_admin:release_create"), {
            "game": self.game.pk,
            "version": "0.4.2",
        })
        release = Release.objects.get(game=self.game, version="0.4.2")
        release_url = reverse("playtrace_admin:release_edit", args=(release.pk,))
        self.assertRedirects(create_release, release_url)
        self.client.post(release_url, {
            "action": "add_build",
            "build_id": second_build.pk,
        })
        self.client.post(release_url, {
            "action": "add_note",
            "title": "Startup stability",
            "content": "Resolved the launch crash.",
        })

        self.client.force_login(self.developer)
        draft_detail = self.client.get(detail_url)
        self.assertContains(draft_detail, "Release v0.4.2:")
        self.assertContains(draft_detail, "Draft")

        self.client.force_login(admin)
        published = self.client.post(release_url, {"action": "publish"})
        self.assertRedirects(published, reverse("playtrace_admin:release_list"))
        self.client.force_login(self.developer)
        published_detail = self.client.get(detail_url)
        self.assertContains(published_detail, "Release v0.4.2:")
        self.assertContains(published_detail, "Published")
