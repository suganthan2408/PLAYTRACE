from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.utils import timezone
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from admin.models import AuditLog
from streams.models import (
    CoStreamInvitation,
    CoStreamSource,
    CreatorChannel,
    LiveSession,
    StreamChatMessage,
    StreamReaction,
)
from streams.services import NativeStreamingServiceError


User = get_user_model()


class CreatorStreamFlowTests(TestCase):
	def setUp(self):
		self.creator = User.objects.create_user(username="streamer", password="strongpass123")

	def test_live_discovery_page_renders(self):
		response = self.client.get(reverse("streams:discover"))

		self.assertEqual(response.status_code, 200)
		self.assertTemplateUsed(response, "streams/discover.html")

	def test_creator_pages_render_with_a_session(self):
		channel = CreatorChannel.objects.create(
			user=self.creator,
			name="Streamer Hub",
			slug="streamer-hub",
		)
		session = LiveSession.objects.create(
			creator=self.creator,
			channel=channel,
			title="Evening Session",
			provider=LiveSession.Provider.EXTERNAL,
			status=LiveSession.Status.LIVE,
		)
		self.client.login(username="streamer", password="strongpass123")

		my_channel_response = self.client.get(reverse("streams:my_channel"))
		creator_response = self.client.get(
			reverse("streams:creator_channel", args=[channel.slug]),
		)
		stream_response = self.client.get(
			reverse("streams:stream_detail", args=[session.pk]),
		)

		self.assertEqual(my_channel_response.status_code, 200)
		self.assertEqual(creator_response.status_code, 200)
		self.assertEqual(stream_response.status_code, 200)
		self.assertContains(stream_response, "Evening Session")

	def test_creator_navigation_stays_available_on_stream_pages(self):
		CreatorChannel.objects.create(
			user=self.creator,
			name="Streamer Hub",
			slug="streamer-hub",
		)
		self.client.force_login(self.creator)

		for url in (
			reverse("streams:schedule_stream"),
			reverse("streams:co_stream_inbox"),
		):
			with self.subTest(url=url):
				response = self.client.get(url)
				self.assertEqual(response.status_code, 200)
				self.assertContains(response, "Creator Studio")
				self.assertNotContains(response, "Become a Creator")

	def test_creator_can_create_channel(self):
		self.client.login(username="streamer", password="strongpass123")

		response = self.client.post(
			reverse("streams:create_channel"),
			{"name": "Streamer Hub", "slug": "streamer-hub", "bio": "Co-op streams"},
		)

		self.assertEqual(response.status_code, 302)
		channel = CreatorChannel.objects.get(user=self.creator)
		self.assertEqual(channel.slug, "streamer-hub")
		self.assertContains(self.client.get(reverse("user:store")), "Creator Studio")

	def test_channel_creation_is_role_limited_and_duplicate_safe(self):
		developer = User.objects.create_user(username="stream_dev", role=User.Role.DEVELOPER)
		self.client.force_login(developer)
		response = self.client.post(
			reverse("streams:create_channel"),
			{"name": "Unauthorized", "slug": "unauthorized"},
		)
		self.assertEqual(response.status_code, 403)
		self.assertFalse(CreatorChannel.objects.filter(user=developer).exists())

		self.client.force_login(self.creator)
		payload = {"name": "Streamer Hub", "slug": "streamer-hub"}
		self.assertEqual(self.client.post(reverse("streams:create_channel"), payload).status_code, 302)
		self.assertEqual(self.client.post(reverse("streams:create_channel"), payload).status_code, 302)
		self.assertEqual(CreatorChannel.objects.filter(user=self.creator).count(), 1)

	def test_collaborator_can_manage_channel_but_unrelated_user_cannot(self):
		channel = CreatorChannel.objects.create(
			user=self.creator,
			name="Streamer Hub",
			slug="streamer-hub",
		)
		collaborator = User.objects.create_user(username="stream_collab")
		outsider = User.objects.create_user(username="stream_outsider")
		channel.collaborators.add(collaborator)
		session = LiveSession.objects.create(
			creator=self.creator,
			channel=channel,
			title="Team stream",
			provider=LiveSession.Provider.EXTERNAL,
			stream_url="https://example.com/live",
			status=LiveSession.Status.SCHEDULED,
		)

		self.client.force_login(collaborator)
		dashboard = self.client.get(reverse("streams:my_channel"))
		self.assertEqual(dashboard.status_code, 200)
		self.assertNotContains(
			dashboard,
			reverse("streams:edit_channel", args=[channel.pk]),
		)
		self.assertNotContains(
			dashboard,
			reverse("streams:manage_collaborators", args=[channel.pk]),
		)
		self.assertContains(
			dashboard,
			f"{reverse('streams:schedule_stream')}?channel={channel.pk}",
		)
		self.assertContains(self.client.get(reverse("user:store")), "Creator Studio")
		self.assertEqual(
			self.client.get(
				reverse("streams:edit_channel", args=[channel.pk]),
			).status_code,
			404,
		)
		self.assertEqual(
			self.client.get(
				reverse("streams:manage_collaborators", args=[channel.pk]),
			).status_code,
			404,
		)

		developer = User.objects.create_user(
			username="stream_workspace_dev",
			role=User.Role.DEVELOPER,
		)
		self.client.force_login(developer)
		self.assertEqual(
			self.client.get(reverse("streams:my_channel")).status_code,
			403,
		)
		self.assertEqual(
			self.client.get(
				reverse("streams:edit_channel", args=[channel.pk]),
			).status_code,
			403,
		)
		self.client.force_login(collaborator)
		self.assertEqual(self.client.post(reverse("streams:go_live", args=[session.pk])).status_code, 302)

		self.client.force_login(outsider)
		self.assertEqual(
			self.client.get(
				reverse("streams:edit_channel", args=[channel.pk]),
			).status_code,
			404,
		)
		self.assertEqual(
			self.client.get(
				reverse("streams:manage_collaborators", args=[channel.pk]),
			).status_code,
			404,
		)
		self.assertEqual(self.client.post(reverse("streams:end_stream", args=[session.pk])).status_code, 403)
		self.assertNotContains(self.client.get(reverse("user:store")), ">Creator Studio</a>")

		self.client.force_login(self.creator)
		owner_dashboard = self.client.get(reverse("streams:my_channel"))
		self.assertContains(
			owner_dashboard,
			reverse("streams:edit_channel", args=[channel.pk]),
		)
		self.assertContains(
			owner_dashboard,
			reverse("streams:manage_collaborators", args=[channel.pk]),
		)
		self.assertEqual(self.client.post(reverse("streams:end_stream", args=[session.pk])).status_code, 302)

	def test_suspended_channel_is_not_public_or_manageable(self):
		channel = CreatorChannel.objects.create(
			user=self.creator,
			name="Unavailable channel",
			slug="unavailable-channel",
			is_active=False,
		)
		session = LiveSession.objects.create(
			creator=self.creator,
			channel=channel,
			title="Hidden stream",
			provider=LiveSession.Provider.EXTERNAL,
			status=LiveSession.Status.LIVE,
		)
		self.client.force_login(self.creator)
		self.assertEqual(self.client.get(reverse("streams:creator_channel", args=[channel.slug])).status_code, 404)
		self.assertEqual(self.client.get(reverse("streams:stream_detail", args=[session.pk])).status_code, 404)
		self.assertEqual(self.client.post(reverse("streams:end_stream", args=[session.pk])).status_code, 403)

	def test_creator_can_schedule_and_transition_stream(self):
		channel = CreatorChannel.objects.create(
			user=self.creator,
			name="Streamer Hub",
			slug="streamer-hub",
		)
		self.client.login(username="streamer", password="strongpass123")

		response = self.client.post(
			reverse("streams:schedule_stream"),
			{
				"title": "Evening Session",
				"description": "Ranked matches",
				"provider": LiveSession.Provider.EXTERNAL,
				"stream_url": "https://example.com/live",
				"category": "Action",
			},
		)

		self.assertEqual(response.status_code, 302)
		session = LiveSession.objects.get(creator=self.creator)
		self.assertEqual(session.channel, channel)
		self.assertEqual(session.status, LiveSession.Status.SCHEDULED)

		response = self.client.post(reverse("streams:go_live", args=[session.pk]))
		self.assertEqual(response.status_code, 302)
		session.refresh_from_db()
		channel.refresh_from_db()
		self.assertEqual(session.status, LiveSession.Status.LIVE)
		self.assertTrue(channel.is_live)

		response = self.client.post(reverse("streams:end_stream", args=[session.pk]))
		self.assertEqual(response.status_code, 302)
		session.refresh_from_db()
		channel.refresh_from_db()
		self.assertEqual(session.status, LiveSession.Status.ENDED)
		self.assertFalse(channel.is_live)


	def test_owner_can_edit_channel_profile_but_collaborator_cannot(self):
		channel = CreatorChannel.objects.create(
			user=self.creator,
			name="Streamer Hub",
			slug="streamer-hub",
		)
		collaborator = User.objects.create_user(username="channel_editor")
		channel.collaborators.add(collaborator)

		self.client.force_login(collaborator)
		denied = self.client.post(
			reverse("streams:edit_channel", args=[channel.pk]),
			{"name": "Unauthorized edit", "slug": channel.slug, "bio": "Changed"},
		)
		self.assertEqual(denied.status_code, 404)

		self.client.force_login(self.creator)
		response = self.client.post(
			reverse("streams:edit_channel", args=[channel.pk]),
			{"name": "Updated Hub", "slug": "updated-hub", "bio": "Updated creator bio"},
		)
		self.assertRedirects(
			response,
			f"{reverse('streams:my_channel')}?channel={channel.pk}",
		)
		channel.refresh_from_db()
		self.assertEqual(channel.name, "Updated Hub")
		self.assertEqual(channel.slug, "updated-hub")
		self.assertEqual(channel.bio, "Updated creator bio")

	def test_owner_manages_collaborators_and_removed_collaborator_loses_access(self):
		channel = CreatorChannel.objects.create(
			user=self.creator,
			name="Streamer Hub",
			slug="streamer-hub",
		)
		collaborator = User.objects.create_user(username="managed_collaborator")
		developer = User.objects.create_user(
			username="not_eligible",
			role=User.Role.DEVELOPER,
		)

		self.client.force_login(self.creator)
		add_response = self.client.post(
			reverse("streams:manage_collaborators", args=[channel.pk]),
			{"collaborator": collaborator.pk},
		)
		self.assertRedirects(
			add_response,
			reverse("streams:manage_collaborators", args=[channel.pk]),
		)
		self.assertTrue(channel.collaborators.filter(pk=collaborator.pk).exists())
		self.assertEqual(
			self.client.post(
				reverse("streams:manage_collaborators", args=[channel.pk]),
				{"collaborator": developer.pk},
			).status_code,
			200,
		)
		self.assertFalse(channel.collaborators.filter(pk=developer.pk).exists())

		self.client.force_login(collaborator)
		self.assertEqual(self.client.get(reverse("streams:my_channel")).status_code, 200)
		denied = self.client.post(
			reverse(
				"streams:remove_collaborator",
				args=[channel.pk, collaborator.pk],
			),
		)
		self.assertEqual(denied.status_code, 404)

		self.client.force_login(self.creator)
		self.assertRedirects(
			self.client.post(
				reverse(
					"streams:remove_collaborator",
					args=[channel.pk, collaborator.pk],
				),
			),
			reverse("streams:manage_collaborators", args=[channel.pk]),
		)
		self.assertFalse(channel.collaborators.filter(pk=collaborator.pk).exists())
		self.client.force_login(collaborator)
		self.assertEqual(self.client.get(reverse("streams:my_channel")).status_code, 200)
		self.assertNotContains(
			self.client.get(reverse("streams:my_channel")),
			"Streamer Hub",
		)

	def test_creator_dashboard_counts_channel_streams_and_shorts(self):
		from shorts.models import Short

		channel = CreatorChannel.objects.create(
			user=self.creator,
			name="Streamer Hub",
			slug="streamer-hub",
		)
		LiveSession.objects.create(
			creator=self.creator,
			channel=channel,
			title="Scheduled",
			status=LiveSession.Status.SCHEDULED,
		)
		LiveSession.objects.create(
			creator=self.creator,
			channel=channel,
			title="Live now",
			status=LiveSession.Status.LIVE,
		)
		Short.objects.create(
			creator=self.creator,
			title="Draft clip",
			video="shorts/dashboard-draft.mp4",
			is_published=False,
			view_count=3,
		)
		Short.objects.create(
			creator=self.creator,
			title="Published clip",
			video="shorts/dashboard-published.mp4",
			is_published=True,
			view_count=11,
		)
		self.client.force_login(self.creator)

		response = self.client.get(reverse("streams:my_channel"))

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.context["dashboard"], {
			"live_stream_count": 1,
			"scheduled_stream_count": 1,
			"ended_stream_count": 0,
			"draft_short_count": 1,
			"published_short_count": 1,
			"short_view_count": 14,
		})

	def test_owner_can_edit_and_cancel_only_scheduled_streams(self):
		channel = CreatorChannel.objects.create(
			user=self.creator,
			name="Streamer Hub",
			slug="streamer-hub",
		)
		session = LiveSession.objects.create(
			creator=self.creator,
			channel=channel,
			title="Scheduled",
			provider=LiveSession.Provider.EXTERNAL,
			stream_url="https://example.test/stream",
			status=LiveSession.Status.SCHEDULED,
		)
		collaborator = User.objects.create_user(username="stream_editor")
		outsider = User.objects.create_user(username="stream_outsider")
		channel.collaborators.add(collaborator)

		self.client.force_login(collaborator)
		response = self.client.post(
			reverse("streams:edit_scheduled_stream", args=[session.pk]),
			{
				"title": "Updated schedule",
				"description": "Updated details",
				"provider": LiveSession.Provider.EXTERNAL,
				"stream_url": "https://example.test/updated",
				"channel": channel.pk,
				"game": "",
			},
		)
		self.assertEqual(response.status_code, 302)
		session.refresh_from_db()
		self.assertEqual(session.title, "Updated schedule")
		self.assertEqual(session.stream_url, "https://example.test/updated")

		self.client.force_login(outsider)
		self.assertEqual(
			self.client.post(
				reverse("streams:cancel_scheduled_stream", args=[session.pk]),
			).status_code,
			403,
		)
		self.client.force_login(self.creator)
		self.assertEqual(
			self.client.post(
				reverse("streams:cancel_scheduled_stream", args=[session.pk]),
			).status_code,
			302,
		)
		session.refresh_from_db()
		self.assertEqual(session.status, LiveSession.Status.CANCELLED)
		self.assertEqual(
			self.client.get(
				reverse("streams:edit_scheduled_stream", args=[session.pk]),
			).status_code,
			404,
		)


class CreatorChannelAdminFlowTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="creator_moderator",
            role=User.Role.ADMIN,
        )
        self.creator = User.objects.create_user(username="moderated_creator")
        self.channel = CreatorChannel.objects.create(
            user=self.creator,
            name="Moderated Channel",
            slug="moderated-channel",
        )

    def test_only_admin_can_manage_creator_channels(self):
        self.client.force_login(self.creator)
        self.assertEqual(
            self.client.get(reverse("playtrace_admin:creator_channels")).status_code,
            403,
        )
        self.client.force_login(self.admin)
        response = self.client.get(reverse("playtrace_admin:creator_channels"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.channel.name)

    def test_admin_suspension_ends_sessions_audits_and_can_reactivate(self):
        session = LiveSession.objects.create(
            creator=self.creator,
            channel=self.channel,
            title="Live session to suspend",
            provider=LiveSession.Provider.EXTERNAL,
            stream_url="https://example.test/live",
            status=LiveSession.Status.LIVE,
        )
        invitation = CoStreamInvitation.objects.create(
            session=session,
            invited_by=self.creator,
            invited_user=User.objects.create_user(username="suspended_source_user"),
            status=CoStreamInvitation.Status.ACCEPTED,
        )
        source = CoStreamSource.objects.create(
            invitation=invitation,
            path="suspended_source_path",
            publish_token="suspended-source-token",
        )
        self.client.force_login(self.admin)
        url = reverse("playtrace_admin:creator_channel_status", args=[self.channel.pk])

        with patch("admin.views.remove_native_path") as remove_path:
            response = self.client.post(url, {
                "action": "suspend",
                "reason": "Policy review",
            })

        self.assertRedirects(response, reverse("playtrace_admin:creator_channels"))
        remove_path.assert_called_once_with("suspended_source_path")
        source.refresh_from_db()
        self.assertEqual(source.status, CoStreamSource.Status.REVOKED)
        self.assertEqual(source.publish_token, "")
        self.channel.refresh_from_db()
        session.refresh_from_db()
        self.assertFalse(self.channel.is_active)
        self.assertFalse(self.channel.is_live)
        self.assertEqual(session.status, LiveSession.Status.ENDED)
        self.client.logout()
        self.assertEqual(
            self.client.get(reverse("streams:creator_channel", args=[self.channel.slug])).status_code,
            404,
        )
        self.assertTrue(AuditLog.objects.filter(
            actor=self.admin,
            action="creator_channel_suspended",
            target_id=str(self.channel.pk),
            details="Policy review",
        ).exists())

        self.client.force_login(self.admin)
        response = self.client.post(url, {
            "action": "reactivate",
            "reason": "Review complete",
        })
        self.assertRedirects(response, reverse("playtrace_admin:creator_channels"))
        self.channel.refresh_from_db()
        self.assertTrue(self.channel.is_active)
        self.assertTrue(AuditLog.objects.filter(
            actor=self.admin,
            action="creator_channel_reactivated",
            target_id=str(self.channel.pk),
        ).exists())

    @patch(
        "admin.views.remove_native_stream",
        side_effect=NativeStreamingServiceError("Media server unavailable."),
    )
    def test_failed_native_cleanup_blocks_reactivation_until_cleanup_retry(self, remove_stream):
        session = LiveSession.objects.create(
            creator=self.creator,
            channel=self.channel,
            title="Native session to suspend",
            provider=LiveSession.Provider.NATIVE,
            status=LiveSession.Status.LIVE,
            native_path="private-suspend-path",
            native_publish_token="private-token",
            native_playback_url="https://watch.example.test/private-suspend-path/whep",
            native_hls_url="https://hls.example.test/private-suspend-path/index.m3u8",
        )
        invitation = CoStreamInvitation.objects.create(
            session=session,
            invited_by=self.creator,
            invited_user=User.objects.create_user(username="failed_source_cleanup_user"),
            status=CoStreamInvitation.Status.ACCEPTED,
        )
        source = CoStreamSource.objects.create(
            invitation=invitation,
            path="private_source_cleanup_path",
            publish_token="private-source-cleanup-token",
        )
        self.client.force_login(self.admin)
        url = reverse("playtrace_admin:creator_channel_status", args=[self.channel.pk])
        with patch(
            "admin.views.remove_native_path",
            side_effect=NativeStreamingServiceError("Source cleanup unavailable."),
        ):
            failed_response = self.client.post(
                url,
                {"action": "suspend", "reason": "Safety review"},
                follow=True,
            )
        self.assertContains(failed_response, "could not be stopped")
        self.channel.refresh_from_db()
        session.refresh_from_db()
        self.assertFalse(self.channel.is_active)
        self.assertEqual(session.status, LiveSession.Status.ENDED)
        self.assertEqual(session.native_path, "private-suspend-path")
        self.assertEqual(session.native_playback_url, "")
        source.refresh_from_db()
        self.assertEqual(source.status, CoStreamSource.Status.PROVISIONED)
        self.assertEqual(source.publish_token, "private-source-cleanup-token")

        blocked_reactivation = self.client.post(
            url,
            {"action": "reactivate", "reason": "Not ready"},
            follow=True,
        )
        self.assertContains(blocked_reactivation, "cannot be reactivated")
        self.channel.refresh_from_db()
        self.assertFalse(self.channel.is_active)

        remove_stream.side_effect = None
        with patch("admin.views.remove_native_path") as remove_source:
            retry = self.client.post(url, {
                "action": "suspend",
                "reason": "Retry provider cleanup",
            })
        self.assertRedirects(retry, reverse("playtrace_admin:creator_channels"))
        remove_source.assert_called_once_with("private_source_cleanup_path")
        session.refresh_from_db()
        self.assertIsNone(session.native_path)
        self.assertEqual(session.native_publish_token, "")
        source.refresh_from_db()
        self.assertEqual(source.status, CoStreamSource.Status.REVOKED)
        self.assertEqual(source.publish_token, "")

        reactivated = self.client.post(url, {
            "action": "reactivate",
            "reason": "Cleanup verified",
        })
        self.assertRedirects(reactivated, reverse("playtrace_admin:creator_channels"))
        self.channel.refresh_from_db()
        self.assertTrue(self.channel.is_active)
        self.assertEqual(remove_stream.call_count, 2)


class StreamInteractionTests(TestCase):
	def setUp(self):
		self.creator = User.objects.create_user(username="interaction_streamer", password="test-pass-123")
		self.viewer = User.objects.create_user(username="interaction_viewer", password="test-pass-123")

	def test_live_chat_and_reactions_require_a_live_stream(self):
		session = LiveSession.objects.create(
			creator=self.creator,
			title="Live chat",
			provider=LiveSession.Provider.EXTERNAL,
			stream_url="https://example.com/live",
			status=LiveSession.Status.LIVE,
		)
		self.client.login(username="interaction_viewer", password="test-pass-123")
		chat_url = reverse("streams:chat_send", args=[session.pk])
		reaction_url = reverse("streams:react", args=[session.pk])
		self.assertEqual(self.client.post(chat_url, {"body": "Good game!"}).status_code, 302)
		self.assertTrue(StreamChatMessage.objects.filter(session=session, author=self.viewer).exists())
		self.assertEqual(self.client.post(reaction_url, {"emoji": "🔥"}).status_code, 302)
		self.assertTrue(StreamReaction.objects.filter(session=session, user=self.viewer).exists())

		session.status = LiveSession.Status.ENDED
		session.save(update_fields=("status",))
		self.assertEqual(self.client.post(chat_url, {"body": "After the stream"}).status_code, 403)
		self.assertEqual(self.client.post(reaction_url, {"emoji": "🔥"}).status_code, 403)

	def test_creator_invites_and_invitee_can_accept_co_stream(self):
		session = LiveSession.objects.create(
			creator=self.creator,
			title="Co-stream",
			provider=LiveSession.Provider.EXTERNAL,
			status=LiveSession.Status.SCHEDULED,
		)
		self.client.login(username="interaction_streamer", password="test-pass-123")
		response = self.client.post(
			reverse("streams:co_stream_invite", args=[session.pk]),
			{"username": self.viewer.username},
		)
		self.assertEqual(response.status_code, 302)
		invitation = CoStreamInvitation.objects.get(
			session=session, invited_user=self.viewer,
		)

		self.client.login(username="interaction_viewer", password="test-pass-123")
		self.assertEqual(self.client.get(reverse("streams:co_stream_inbox")).status_code, 200)
		response = self.client.post(
			reverse("streams:co_stream_respond", args=[invitation.pk]),
			{"decision": CoStreamInvitation.Status.ACCEPTED},
		)
		self.assertEqual(response.status_code, 302)
		invitation.refresh_from_db()
		self.assertEqual(invitation.status, CoStreamInvitation.Status.ACCEPTED)

	def test_native_go_live_requires_a_configured_media_server(self):
		session = LiveSession.objects.create(
			creator=self.creator,
			title="Native stream",
			provider=LiveSession.Provider.NATIVE,
			status=LiveSession.Status.SCHEDULED,
		)
		self.client.login(username="interaction_streamer", password="test-pass-123")
		response = self.client.post(
			reverse("streams:go_live", args=[session.pk]),
			follow=True,
		)
		session.refresh_from_db()
		self.assertEqual(session.status, LiveSession.Status.SCHEDULED)
		self.assertContains(response, "Native streaming is unavailable")

	@override_settings(
		PLAYTRACE_STREAM_MTX_API_URL="http://mediamtx.internal:9997",
		PLAYTRACE_STREAM_MTX_API_USERNAME="playtrace",
		PLAYTRACE_STREAM_MTX_API_PASSWORD="test-api-password",
		PLAYTRACE_STREAM_RTMP_BASE_URL="rtmp://ingest.example.test/live",
		PLAYTRACE_STREAM_WHEP_BASE_URL="https://watch.example.test",
		PLAYTRACE_STREAM_HLS_BASE_URL="https://hls.example.test",
	)
	def test_native_stream_provisions_media_server_path_and_playback_urls(self):
		import json
		from unittest.mock import patch
		from streams.services import provision_native_stream

		class Response:
			status = 200

			def __enter__(self):
				return self

			def __exit__(self, *args):
				return False

		session = LiveSession.objects.create(
			creator=self.creator,
			title="Native integration",
			provider=LiveSession.Provider.NATIVE,
		)
		with patch("streams.services.urlopen", return_value=Response()) as urlopen:
			result = provision_native_stream(session)

		request = urlopen.call_args.args[0]
		payload = json.loads(request.data.decode("utf-8"))
		self.assertEqual(request.method, "PUT")
		self.assertIn("/v3/config/paths/add/", request.full_url)
		self.assertEqual(payload["source"], "publisher")
		self.assertEqual(payload["publishUser"], "playtrace")
		self.assertTrue(payload["publishPass"])
		self.assertIn("rtmp://playtrace:", result["ingest_url"])
		self.assertTrue(result["native_playback_url"].endswith("/whep"))
		self.assertIn("/index.m3u8", result["native_hls_url"])


class NativeStreamLifecycleTests(TestCase):
    def setUp(self):
        self.creator = User.objects.create_user(username="native_creator")
        self.viewer = User.objects.create_user(username="native_viewer")
        self.channel = CreatorChannel.objects.create(
            user=self.creator,
            name="Native Channel",
            slug="native-channel",
        )
        self.session = LiveSession.objects.create(
            creator=self.creator,
            channel=self.channel,
            title="Native test stream",
            provider=LiveSession.Provider.NATIVE,
            status=LiveSession.Status.SCHEDULED,
        )
        self.client.force_login(self.creator)

    def test_native_stream_becomes_live_only_after_media_server_reports_ready(self):
        provisioned = {
            "native_path": "playtrace_test_path",
            "native_publish_token": "private-publish-token",
            "native_playback_url": "https://watch.example.test/path/whep",
            "native_hls_url": "https://hls.example.test/path/index.m3u8",
            "ingest_url": "rtmp://private-ingest",
        }
        with patch("streams.views.provision_native_stream", return_value=provisioned):
            response = self.client.post(
                reverse("streams:go_live", args=[self.session.pk]),
            )
        self.assertRedirects(
            response,
            reverse("streams:stream_detail", args=[self.session.pk]),
        )
        self.session.refresh_from_db()
        self.channel.refresh_from_db()
        self.assertEqual(self.session.status, LiveSession.Status.STARTING)
        self.assertIsNone(self.session.started_at)
        self.assertIsNotNone(self.session.start_requested_at)
        self.assertFalse(self.channel.is_live)

        with patch("streams.views.native_stream_is_ready", side_effect=[False, True]):
            pending = self.client.post(
                reverse("streams:check_status", args=[self.session.pk]),
            )
            self.session.refresh_from_db()
            self.assertEqual(pending.json()["status"], LiveSession.Status.STARTING)
            self.assertIsNone(self.session.started_at)

            ready = self.client.post(
                reverse("streams:check_status", args=[self.session.pk]),
            )

        self.session.refresh_from_db()
        self.channel.refresh_from_db()
        self.assertEqual(ready.json()["status"], LiveSession.Status.LIVE)
        self.assertEqual(self.session.status, LiveSession.Status.LIVE)
        self.assertIsNotNone(self.session.started_at)
        self.assertIsNone(self.session.start_requested_at)
        self.assertTrue(self.channel.is_live)

    def test_stale_start_removes_provider_resources_and_can_be_retried(self):
        from datetime import timedelta

        self.session.status = LiveSession.Status.STARTING
        self.session.start_requested_at = timezone.now() - timedelta(seconds=2)
        self.session.native_path = "stale_native_path"
        self.session.native_publish_token = "stale-token"
        self.session.native_playback_url = "https://watch.example.test/stale/whep"
        self.session.save()
        with (
            override_settings(PLAYTRACE_STREAM_START_TIMEOUT_SECONDS=1),
            patch("streams.views.native_stream_is_ready", return_value=False),
            patch("streams.views.remove_native_stream") as remove_stream,
        ):
            response = self.client.post(
                reverse("streams:check_status", args=[self.session.pk]),
            )

        self.session.refresh_from_db()
        self.assertEqual(response.json()["status"], LiveSession.Status.FAILED)
        self.assertIn("startup timeout", response.json()["message"])
        remove_stream.assert_called_once()
        self.assertEqual(self.session.status, LiveSession.Status.FAILED)
        self.assertIsNone(self.session.native_path)
        self.assertEqual(self.session.native_publish_token, "")
        self.assertEqual(self.session.native_playback_url, "")
        self.assertIsNone(self.session.start_requested_at)

        provisioned = {
            "native_path": "playtrace_retried_path",
            "native_publish_token": "fresh-token",
            "native_playback_url": "https://watch.example.test/retried/whep",
            "native_hls_url": "",
            "ingest_url": "rtmp://private-ingest",
        }
        with patch("streams.views.provision_native_stream", return_value=provisioned):
            self.client.post(reverse("streams:go_live", args=[self.session.pk]))
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, LiveSession.Status.STARTING)
        self.assertEqual(self.session.native_path, "playtrace_retried_path")

    def test_stale_start_fails_explicitly_when_status_and_cleanup_services_are_down(self):
        from datetime import timedelta

        self.session.status = LiveSession.Status.STARTING
        self.session.start_requested_at = timezone.now() - timedelta(seconds=2)
        self.session.native_path = "unreachable_native_path"
        self.session.native_publish_token = "unreachable-token"
        self.session.save()
        with (
            override_settings(PLAYTRACE_STREAM_START_TIMEOUT_SECONDS=1),
            patch(
                "streams.views.native_stream_is_ready",
                side_effect=NativeStreamingServiceError("Media server unreachable."),
            ),
            patch(
                "streams.views.remove_native_stream",
                side_effect=NativeStreamingServiceError("Cleanup unavailable."),
            ),
        ):
            response = self.client.post(
                reverse("streams:check_status", args=[self.session.pk]),
            )

        self.session.refresh_from_db()
        self.assertEqual(response.json()["status"], LiveSession.Status.FAILED)
        self.assertIn("Status check failed", response.json()["message"])
        self.assertIn("could not be removed", response.json()["message"])
        self.assertEqual(self.session.status, LiveSession.Status.FAILED)
        self.assertEqual(self.session.native_path, "unreachable_native_path")
        self.assertEqual(self.session.native_publish_token, "unreachable-token")
        self.assertEqual(self.session.native_playback_url, "")

    def test_only_channel_managers_can_poll_or_see_ingest_credentials(self):
        self.session.status = LiveSession.Status.STARTING
        self.session.start_requested_at = timezone.now()
        self.session.native_path = "private_path"
        self.session.native_publish_token = "private-token"
        self.session.save()

        self.client.force_login(self.viewer)
        detail = self.client.get(
            reverse("streams:stream_detail", args=[self.session.pk]),
        )
        self.assertEqual(detail.status_code, 200)
        self.assertNotContains(detail, "private-token")
        denied = self.client.post(
            reverse("streams:check_status", args=[self.session.pk]),
        )
        self.assertEqual(denied.status_code, 403)

    def test_cancelling_start_revokes_native_path_and_token(self):
        self.session.status = LiveSession.Status.STARTING
        self.session.start_requested_at = timezone.now()
        self.session.native_path = "cancelled_path"
        self.session.native_publish_token = "cancelled-token"
        self.session.save()
        with patch("streams.views.remove_native_stream") as remove_stream:
            response = self.client.post(
                reverse("streams:end_stream", args=[self.session.pk]),
            )
        self.assertRedirects(response, reverse("streams:my_channel"))
        remove_stream.assert_called_once()
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, LiveSession.Status.ENDED)
        self.assertIsNone(self.session.start_requested_at)
        self.assertIsNone(self.session.native_path)
        self.assertEqual(self.session.native_publish_token, "")

    @override_settings(
        PLAYTRACE_STREAM_MTX_API_URL="http://mediamtx.internal:9997",
        PLAYTRACE_STREAM_MTX_API_USERNAME="playtrace",
        PLAYTRACE_STREAM_MTX_API_PASSWORD="test-api-password",
        PLAYTRACE_STREAM_RTMP_BASE_URL="rtmp://ingest.example.test/live",
        PLAYTRACE_STREAM_WHEP_BASE_URL="https://watch.example.test",
    )
    def test_media_server_readiness_uses_authenticated_path_status(self):
        import json
        from streams.services import native_stream_is_ready

        class Response:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({"online": True}).encode("utf-8")

        self.session.native_path = "path with spaces"
        self.session.save(update_fields=("native_path",))
        with patch("streams.services.urlopen", return_value=Response()) as urlopen:
            ready = native_stream_is_ready(self.session)

        request = urlopen.call_args.args[0]
        self.assertTrue(ready)
        self.assertEqual(request.method, "GET")
        self.assertIn("/v3/paths/get/path%20with%20spaces", request.full_url)
        self.assertTrue(request.get_header("Authorization").startswith("Basic "))


class CoStreamSourceFlowTests(TestCase):
    def setUp(self):
        self.creator = User.objects.create_user(username="costream_owner")
        self.invitee = User.objects.create_user(username="costream_guest")
        self.other_user = User.objects.create_user(username="costream_other")
        self.channel = CreatorChannel.objects.create(
            user=self.creator,
            name="Co-stream Channel",
            slug="costream-channel",
        )
        self.session = LiveSession.objects.create(
            creator=self.creator,
            channel=self.channel,
            title="Co-stream session",
            provider=LiveSession.Provider.NATIVE,
            status=LiveSession.Status.LIVE,
            native_path="program_path",
            native_publish_token="program-token",
        )
        self.invitation = CoStreamInvitation.objects.create(
            session=self.session,
            invited_by=self.creator,
            invited_user=self.invitee,
            status=CoStreamInvitation.Status.PENDING,
        )

    @override_settings(
        PLAYTRACE_STREAM_MTX_API_URL="http://mediamtx.internal:9997",
        PLAYTRACE_STREAM_MTX_API_USERNAME="playtrace",
        PLAYTRACE_STREAM_MTX_API_PASSWORD="test-api-password",
        PLAYTRACE_STREAM_RTMP_BASE_URL="rtmp://ingest.example.test/live",
        PLAYTRACE_STREAM_WHEP_BASE_URL="https://watch.example.test",
    )
    def test_native_acceptance_provisions_source_for_invitee_only(self):
        self.client.force_login(self.invitee)
        with patch(
            "streams.views.provision_co_stream_source",
            return_value={
                "path": "private_costream_path",
                "publish_token": "private-costream-token",
                "ingest_url": "rtmp://private-costream",
            },
        ) as provision:
            response = self.client.post(
                reverse("streams:co_stream_respond", args=[self.invitation.pk]),
                {"decision": CoStreamInvitation.Status.ACCEPTED},
            )
        self.assertRedirects(
            response,
            reverse("streams:stream_detail", args=[self.session.pk]),
        )
        provision.assert_called_once_with(self.invitation)
        self.invitation.refresh_from_db()
        source = CoStreamSource.objects.get(invitation=self.invitation)
        self.assertEqual(self.invitation.status, CoStreamInvitation.Status.ACCEPTED)
        self.assertEqual(source.status, CoStreamSource.Status.PROVISIONED)
        self.assertEqual(source.path, "private_costream_path")
        self.assertEqual(source.publish_token, "private-costream-token")

        source_url = reverse("streams:co_stream_source", args=[source.pk])
        self.assertContains(self.client.get(source_url), "rtmp://")
        self.assertContains(self.client.get(source_url), "private-costream-token")
        self.client.force_login(self.other_user)
        self.assertEqual(self.client.get(source_url).status_code, 404)
        self.client.force_login(self.creator)
        self.assertEqual(self.client.get(source_url).status_code, 404)

    def test_only_active_player_accounts_can_be_invited(self):
        developer = User.objects.create_user(
            username="costream_developer",
            role=User.Role.DEVELOPER,
        )
        self.client.force_login(self.creator)
        response = self.client.post(
            reverse("streams:co_stream_invite", args=[self.session.pk]),
            {"username": developer.username},
            follow=True,
        )
        self.assertContains(response, "Only active player accounts can be invited")
        self.assertFalse(
            CoStreamInvitation.objects.filter(
                session=self.session,
                invited_user=developer,
            ).exists(),
        )

    def test_failed_participant_source_can_be_retried_by_session_manager(self):
        self.client.force_login(self.invitee)
        with patch(
            "streams.views.provision_co_stream_source",
            side_effect=NativeStreamingServiceError("Media server unavailable."),
        ):
            self.client.post(
                reverse("streams:co_stream_respond", args=[self.invitation.pk]),
                {"decision": CoStreamInvitation.Status.ACCEPTED},
            )
        source = CoStreamSource.objects.get(invitation=self.invitation)
        self.assertEqual(source.status, CoStreamSource.Status.FAILED)
        self.assertIn("Media server unavailable", source.error_message)

        self.client.force_login(self.creator)
        with patch(
            "streams.views.provision_co_stream_source",
            return_value={
                "path": "retried_costream_path",
                "publish_token": "retried-token",
                "ingest_url": "rtmp://private-retried",
            },
        ) as provision:
            response = self.client.post(
                reverse("streams:retry_co_stream_source", args=[source.pk]),
            )
        self.assertRedirects(
            response,
            reverse("streams:stream_detail", args=[self.session.pk]),
        )
        provision.assert_called_once_with(self.invitation)
        source.refresh_from_db()
        self.assertEqual(source.status, CoStreamSource.Status.PROVISIONED)
        self.assertEqual(source.path, "retried_costream_path")

    def test_source_revoke_requires_manager_and_clears_credential_after_provider_cleanup(self):
        self.invitation.status = CoStreamInvitation.Status.ACCEPTED
        self.invitation.save(update_fields=("status",))
        source = CoStreamSource.objects.create(
            invitation=self.invitation,
            path="private_source_path",
            publish_token="private-source-token",
        )
        revoke_url = reverse("streams:revoke_co_stream_source", args=[source.pk])

        self.client.force_login(self.other_user)
        self.assertEqual(self.client.post(revoke_url).status_code, 403)
        source.refresh_from_db()
        self.assertEqual(source.status, CoStreamSource.Status.PROVISIONED)
        self.assertEqual(source.publish_token, "private-source-token")

        self.client.force_login(self.creator)
        with patch(
            "streams.views.remove_native_path",
            side_effect=NativeStreamingServiceError("Media server unavailable."),
        ):
            failure = self.client.post(revoke_url, follow=True)
        self.assertContains(failure, "could not be revoked")
        source.refresh_from_db()
        self.assertEqual(source.status, CoStreamSource.Status.PROVISIONED)
        self.assertEqual(source.publish_token, "private-source-token")

        with patch("streams.views.remove_native_path") as remove_path:
            success = self.client.post(revoke_url)
        self.assertRedirects(
            success,
            reverse("streams:stream_detail", args=[self.session.pk]),
        )
        remove_path.assert_called_once_with("private_source_path")
        source.refresh_from_db()
        self.assertEqual(source.status, CoStreamSource.Status.REVOKED)
        self.assertEqual(source.publish_token, "")
        self.assertIsNotNone(source.revoked_at)
        self.invitation.refresh_from_db()
        self.assertEqual(self.invitation.status, CoStreamInvitation.Status.REVOKED)

    def test_manager_cannot_exceed_three_active_invitations(self):
        for index in range(2):
            user = User.objects.create_user(username=f"costream_limit_{index}")
            CoStreamInvitation.objects.create(
                session=self.session,
                invited_by=self.creator,
                invited_user=user,
                status=CoStreamInvitation.Status.PENDING,
            )
        self.client.force_login(self.creator)
        additional_user = User.objects.create_user(username="costream_limit_excess")
        response = self.client.post(
            reverse("streams:co_stream_invite", args=[self.session.pk]),
            {"username": additional_user.username},
            follow=True,
        )
        self.assertContains(response, "at most three active co-stream invitations")
        self.assertFalse(
            CoStreamInvitation.objects.filter(
                session=self.session,
                invited_user=additional_user,
            ).exists(),
        )


class StreamChatSocketTests(TransactionTestCase):
	def setUp(self):
		self.creator = User.objects.create_user(username="socket_creator", password="test-pass-123")
		self.viewer = User.objects.create_user(username="socket_viewer", password="test-pass-123")
		self.session = LiveSession.objects.create(
			creator=self.creator, title="Socket stream", status=LiveSession.Status.LIVE,
		)

	async def test_authenticated_viewer_chat_uses_websocket_and_updates_metrics(self):
		from channels.routing import URLRouter
		from channels.testing import WebsocketCommunicator
		from channels.db import database_sync_to_async
		from django.urls import path
		from streams.consumers import StreamChatConsumer

		application = URLRouter([
			path("ws/streams/<int:session_id>/chat/", StreamChatConsumer.as_asgi()),
		])
		class AuthenticatedApplication:
			def __init__(self, inner, user):
				self.inner = inner
				self.user = user

			async def __call__(self, scope, receive, send):
				scope = dict(scope)
				scope["user"] = self.user
				await self.inner(scope, receive, send)

		communicator = WebsocketCommunicator(
			AuthenticatedApplication(application, self.viewer),
			f"/ws/streams/{self.session.pk}/chat/",
		)
		connected, _ = await communicator.connect()
		self.assertTrue(connected)
		viewer_count = await database_sync_to_async(
			lambda: LiveSession.objects.get(pk=self.session.pk).viewer_count,
		)()
		self.assertEqual(viewer_count, 1)
		await communicator.send_json_to({"type": "message", "body": "Hello live"})
		event = await communicator.receive_json_from()
		self.assertEqual(event["type"], "message")
		self.assertEqual(event["body"], "Hello live")
		await communicator.disconnect()

		def session_stats():
			updated = LiveSession.objects.get(pk=self.session.pk)
			return updated.viewer_count, updated.peak_viewers, updated.chat_messages.count()

		viewer_count, peak_viewers, chat_count = await database_sync_to_async(session_stats)()
		self.assertEqual(viewer_count, 0)
		self.assertEqual(peak_viewers, 1)
		self.assertEqual(chat_count, 1)
