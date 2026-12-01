import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from unittest.mock import patch

from shorts.models import Short, ShortComment, ShortLike, ShortReport
from streams.models import CreatorChannel


User = get_user_model()


class ShortsFlowTests(TestCase):
    def setUp(self):
        self.media_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.media_dir.cleanup)
        media_settings = override_settings(MEDIA_ROOT=self.media_dir.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)
        self.creator = User.objects.create_user(username="creator", password="pass12345")
        self.viewer = User.objects.create_user(username="viewer", password="pass12345")
        self.channel = CreatorChannel.objects.create(
            user=self.creator,
            name="Creator channel",
            slug="creator-channel",
        )
        self.short = Short.objects.create(
            creator=self.creator,
            title="Clean clutch",
            description="A quick match highlight.",
            video="shorts/clean-clutch.mp4",
            hashtags="#fps #highlight",
        )

    def test_feed_and_detail_pages_render(self):
        response = self.client.get(reverse("shorts:feed"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Clean clutch")

        response = self.client.get(reverse("shorts:detail", args=[self.short.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "A quick match highlight.")
        self.assertContains(response, "Share")
        self.assertEqual(response.context["short"].view_count, 1)

    def test_authenticated_viewer_can_like_and_comment(self):
        self.client.login(username="viewer", password="pass12345")

        response = self.client.post(reverse("shorts:like", args=[self.short.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(ShortLike.objects.filter(short=self.short, user=self.viewer).exists())

        response = self.client.post(
            reverse("shorts:comment", args=[self.short.pk]),
            {"body": "Great play!"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            ShortComment.objects.filter(
                short=self.short,
                author=self.viewer,
                body="Great play!",
            ).exists()
        )

    def test_upload_page_requires_login_and_renders(self):
        response = self.client.get(reverse("shorts:upload"))
        self.assertEqual(response.status_code, 302)

        self.client.login(username="creator", password="pass12345")
        response = self.client.get(reverse("shorts:upload"))
        self.assertEqual(response.status_code, 200)

    def test_upload_saves_a_private_draft_until_creator_publishes_it(self):
        self.client.force_login(self.creator)
        video = SimpleUploadedFile(
            "draft.mp4",
            b"\x00\x00\x00\x18ftypisom0000",
            content_type="video/mp4",
        )
        with patch("shorts.tasks.enqueue_short_processing", return_value="") as enqueue:
            response = self.client.post(reverse("shorts:upload"), {
                "creator_channel": self.channel.pk,
                "title": "Private draft",
                "description": "Review before sharing",
                "video": video,
                "hashtags": "#fps",
            })
        self.assertRedirects(response, reverse("shorts:manage"))
        short = Short.objects.get(title="Private draft")
        self.assertFalse(short.is_published)
        self.assertEqual(short.processing_status, Short.ProcessingStatus.QUEUED)
        self.assertEqual(short.creator, self.creator)
        enqueue.assert_called_once_with(short)
        self.assertNotContains(self.client.get(reverse("shorts:feed")), "Private draft")
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse("shorts:detail", args=[short.pk])).status_code, 404)
        self.assertEqual(self.client.get(f"/media/{short.video.name}").status_code, 404)

        self.client.force_login(self.creator)
        self.assertEqual(self.client.get(reverse("shorts:detail", args=[short.pk])).status_code, 200)
        media_response = self.client.get(
            reverse("shorts:media", args=[short.pk, "video"]),
        )
        self.assertEqual(media_response.status_code, 200)
        media_response.close()
        short.processing_status = Short.ProcessingStatus.READY
        short.save(update_fields=("processing_status",))
        self.assertEqual(self.client.post(reverse("shorts:publish", args=[short.pk])).status_code, 302)
        short.refresh_from_db()
        self.assertTrue(short.is_published)
        self.assertContains(self.client.get(reverse("shorts:feed")), "Private draft")
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse("shorts:detail", args=[short.pk])).status_code, 200)

    def test_processing_without_broker_marks_valid_upload_ready_in_demo_mode(self):
        self.client.force_login(self.creator)
        video = SimpleUploadedFile(
            "queue-failure.mp4",
            b"\x00\x00\x00\x18ftypisom0000",
            content_type="video/mp4",
        )
        response = self.client.post(reverse("shorts:upload"), {
            "creator_channel": self.channel.pk,
            "title": "Queue failure draft",
            "description": "Must remain private",
            "video": video,
        }, follow=True)
        short = Short.objects.get(title="Queue failure draft")
        self.assertEqual(short.processing_status, Short.ProcessingStatus.READY)
        self.assertEqual(short.processing_error, "")
        self.assertFalse(short.is_published)
        self.assertContains(response, "Media processing")
        self.assertEqual(self.client.post(reverse("shorts:publish", args=[short.pk])).status_code, 302)
        short.refresh_from_db()
        self.assertTrue(short.is_published)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse("shorts:detail", args=[short.pk])).status_code, 200)

    def test_replacing_a_published_video_unpublishes_and_queues_new_media(self):
        self.client.force_login(self.creator)
        replacement = SimpleUploadedFile(
            "replacement.mp4",
            b"\x00\x00\x00\x18ftypisom0000",
            content_type="video/mp4",
        )
        with patch("shorts.tasks.enqueue_short_processing", return_value="") as enqueue:
            response = self.client.post(
                reverse("shorts:edit", args=[self.short.pk]),
                {
                    "title": self.short.title,
                    "description": self.short.description,
                    "hashtags": self.short.hashtags,
                    "game": "",
                    "video": replacement,
                },
            )
        self.assertRedirects(response, reverse("shorts:manage"))
        self.short.refresh_from_db()
        self.assertFalse(self.short.is_published)
        self.assertEqual(self.short.processing_status, Short.ProcessingStatus.QUEUED)
        enqueue.assert_called_once_with(self.short)

    def test_processing_worker_persists_private_mp4_and_poster_from_mocked_media_tools(self):
        from pathlib import Path

        from shorts.services import process_short_media

        source = SimpleUploadedFile(
            "source.mp4",
            b"\x00\x00\x00\x18ftypisom0000",
            content_type="video/mp4",
        )
        short = Short(
            creator=self.creator,
            title="Transcode draft",
            is_published=False,
            processing_status=Short.ProcessingStatus.PROCESSING,
        )
        short.video.save(source.name, source, save=False)
        short.save()

        def fake_media_command(command):
            output_path = Path(command[-1])
            output_path.write_bytes(b"synthetic-transcoded-output")

        with (
            patch(
                "shorts.services._probe_media",
                side_effect=[
                    [{"codec_type": "video", "codec_name": "vp9"}],
                    [{"codec_type": "video", "codec_name": "h264"}],
                ],
            ),
            patch("shorts.services._run_media_command", side_effect=fake_media_command) as run_media,
        ):
            result = process_short_media(short)

        short.refresh_from_db()
        self.assertEqual(result.pk, short.pk)
        self.assertEqual(short.processing_status, Short.ProcessingStatus.READY)
        self.assertTrue(short.video.name.endswith(".mp4"))
        self.assertIn("processed", short.video.name)
        self.assertTrue(short.thumbnail.name.endswith(".jpg"))
        self.assertEqual(run_media.call_count, 2)
        self.assertFalse(short.is_published)
        self.assertTrue(short.video.storage.exists(short.video.name))
        self.assertTrue(short.thumbnail.storage.exists(short.thumbnail.name))

    def test_worker_failure_is_recorded_and_clip_stays_private(self):
        from shorts.tasks import process_short_video

        source = SimpleUploadedFile(
            "worker-failure.mp4",
            b"\x00\x00\x00\x18ftypisom0000",
            content_type="video/mp4",
        )
        short = Short(
            creator=self.creator,
            title="Worker failure draft",
            is_published=False,
            processing_status=Short.ProcessingStatus.QUEUED,
        )
        short.video.save(source.name, source, save=False)
        short.save()

        with override_settings(PLAYTRACE_FFPROBE_BINARY="missing-ffprobe-playtrace"):
            result = process_short_video.run(short.pk)

        short.refresh_from_db()
        self.assertEqual(result["status"], Short.ProcessingStatus.FAILED)
        self.assertEqual(short.processing_status, Short.ProcessingStatus.FAILED)
        self.assertIn("FFmpeg and ffprobe", short.processing_error)
        self.assertFalse(short.is_published)
        self.assertEqual(self.client.get(reverse("shorts:detail", args=[short.pk])).status_code, 404)

        self.client.force_login(self.creator)
        self.assertEqual(self.client.post(reverse("shorts:unpublish", args=[short.pk])).status_code, 302)
        short.refresh_from_db()
        self.assertFalse(short.is_published)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse("shorts:detail", args=[short.pk])).status_code, 404)

    def test_channel_collaborator_can_manage_but_another_creator_cannot(self):
        collaborator = User.objects.create_user(username="clip_collaborator")
        outsider = User.objects.create_user(username="clip_outsider")
        self.channel.collaborators.add(collaborator)
        draft = Short.objects.create(
            creator=self.creator,
            title="Collaborator draft",
            video="shorts/collaborator-draft.mp4",
            is_published=False,
        )

        self.client.force_login(collaborator)
        self.assertEqual(self.client.get(reverse("shorts:manage")).status_code, 200)
        self.assertContains(self.client.get(reverse("shorts:edit", args=[draft.pk])), "Collaborator draft")
        response = self.client.post(reverse("shorts:edit", args=[draft.pk]), {
            "title": "Updated collaborator draft",
            "description": "Updated details",
            "hashtags": "#coop",
            "game": "",
        })
        self.assertEqual(response.status_code, 302)
        draft.refresh_from_db()
        self.assertEqual(draft.title, "Updated collaborator draft")
        self.assertEqual(self.client.post(reverse("shorts:publish", args=[draft.pk])).status_code, 302)
        draft.refresh_from_db()
        self.assertTrue(draft.is_published)

        self.client.force_login(outsider)
        self.assertEqual(self.client.get(reverse("shorts:detail", args=[draft.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("shorts:edit", args=[draft.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("shorts:publish", args=[draft.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("shorts:delete", args=[draft.pk])).status_code, 403)

    def test_report_moves_a_published_short_into_moderation_and_hides_it(self):
        self.client.force_login(self.viewer)
        response = self.client.post(
            reverse("shorts:report", args=[self.short.pk]),
            {"reason": "SPAM", "details": "Needs review"},
        )
        self.assertEqual(response.status_code, 302)
        self.short.refresh_from_db()
        self.assertEqual(self.short.moderation_status, Short.ModerationStatus.UNDER_REVIEW)
        self.assertNotContains(self.client.get(reverse("shorts:feed")), self.short.title)
        self.assertEqual(self.client.get(reverse("shorts:detail", args=[self.short.pk])).status_code, 404)
        self.assertTrue(ShortReport.objects.filter(short=self.short, reporter=self.viewer).exists())

    def test_replies_can_only_target_comments_from_the_same_short(self):
        parent = ShortComment.objects.create(
            short=self.short,
            author=self.viewer,
            body="A parent comment",
        )
        another_short = Short.objects.create(
            creator=self.creator,
            title="Another clip",
            video="shorts/another-clip.mp4",
        )
        unrelated_comment = ShortComment.objects.create(
            short=another_short,
            author=self.viewer,
            body="Unrelated comment",
        )
        self.client.force_login(self.viewer)
        response = self.client.post(
            reverse("shorts:comment", args=[self.short.pk]),
            {"body": "Invalid cross-clip reply", "reply_to": unrelated_comment.pk},
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(ShortComment.objects.filter(body="Invalid cross-clip reply").exists())

        response = self.client.post(
            reverse("shorts:comment", args=[self.short.pk]),
            {"body": "Valid reply", "reply_to": parent.pk},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            ShortComment.objects.filter(
                short=self.short,
                reply_to=parent,
                body="Valid reply",
            ).exists()
        )

    def test_creator_can_delete_their_own_short_and_viewers_can_report_it(self):
        report_short = Short.objects.create(
            creator=self.creator,
            title="Report me",
            description="Needs review.",
            video="shorts/report-me.mp4",
        )

        self.client.login(username="creator", password="pass12345")
        response = self.client.post(reverse("shorts:delete", args=[report_short.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Short.objects.filter(pk=report_short.pk).exists())

        self.client.logout()
        self.client.login(username="viewer", password="pass12345")
        report_target = Short.objects.create(
            creator=self.creator,
            title="Review later",
            description="Another highlight.",
            video="shorts/review-later.mp4",
        )
        response = self.client.post(
            reverse("shorts:report", args=[report_target.pk]),
            {"reason": "SPAM", "details": "Misleading content"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(ShortReport.objects.filter(short=report_target, reporter=self.viewer).exists())
