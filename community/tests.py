from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from community.models import (
	ChannelRolePermission,
	ChannelMessage,
	GamingServer,
	ModerationAction,
	ModerationReport,
	MessageReaction,
	ServerChannel,
	ServerInvite,
	ServerMembership,
	ServerRole,
)


User = get_user_model()


class CommunityServerFlowTests(TestCase):
	def setUp(self):
		self.user = User.objects.create_user(username="creator", password="strongpass123")
		self.other_user = User.objects.create_user(username="visitor", password="strongpass123")

	def test_server_discover_lists_public_servers(self):
		server = GamingServer.objects.create(
			name="Public Hangout",
			slug="public-hangout",
			owner=self.user,
			is_public=True,
		)
		ServerMembership.objects.create(server=server, user=self.user)

		response = self.client.get(reverse("community:discover"))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, "Public Hangout")

	def test_public_server_join_controls_refresh_and_membership_is_idempotent(self):
		server = GamingServer.objects.create(
			name="Joinable Community",
			slug="joinable-community",
			owner=self.user,
		)
		role = ServerRole.objects.create(
			server=server,
			name="Member",
			is_default=True,
		)
		channel = ServerChannel.objects.create(server=server, name="general")
		self.client.force_login(self.other_user)

		discovery = self.client.get(reverse("community:discover"))
		self.assertEqual(discovery.status_code, 200)
		self.assertContains(discovery, "Join server")

		channel_url = reverse("community:channel", args=(server.slug, channel.pk))
		self.assertContains(self.client.get(channel_url), "Join server")
		joined = self.client.post(reverse("community:join", args=(server.slug,)))
		self.assertEqual(joined.status_code, 302)
		self.assertEqual(
			ServerMembership.objects.filter(
				server=server, user=self.other_user, is_banned=False,
			).count(),
			1,
		)
		refreshed = self.client.get(channel_url)
		self.assertContains(refreshed, "Joined")
		self.assertContains(refreshed, "Leave server")

		self.client.post(reverse("community:join", args=(server.slug,)))
		self.assertEqual(
			ServerMembership.objects.filter(server=server, user=self.other_user).count(),
			1,
		)
		self.assertEqual(
			ServerMembership.objects.get(server=server, user=self.other_user).role,
			role,
		)

		self.client.post(reverse("community:leave", args=(server.slug,)))
		self.assertFalse(
			ServerMembership.objects.filter(server=server, user=self.other_user).exists(),
		)
		self.assertContains(self.client.get(channel_url), "Join server")

	def test_private_or_banned_server_does_not_offer_public_join(self):
		private_server = GamingServer.objects.create(
			name="Invite Only",
			slug="join-private",
			owner=self.user,
			is_public=False,
		)
		public_server = GamingServer.objects.create(
			name="Restricted",
			slug="restricted-server",
			owner=self.user,
		)
		ServerMembership.objects.create(
			server=public_server,
			user=self.other_user,
			is_banned=True,
		)
		self.client.force_login(self.other_user)

		private_page = self.client.get(reverse("community:server", args=(private_server.slug,)))
		self.assertEqual(private_page.status_code, 200)
		self.assertContains(private_page, "invite-only")
		self.assertNotContains(private_page, reverse("community:join", args=(private_server.slug,)))
		self.client.post(reverse("community:join", args=(private_server.slug,)))
		self.assertFalse(
			ServerMembership.objects.filter(
				server=private_server, user=self.other_user, is_banned=False,
			).exists(),
		)

		discovery = self.client.get(reverse("community:discover"))
		self.assertContains(discovery, "Access restricted")
		self.assertNotContains(
			discovery,
			f'action="{reverse("community:join", args=(public_server.slug,))}"',
		)

	def test_my_servers_and_discover_communities_are_distinct_destinations(self):
		joined = GamingServer.objects.create(
			name="My Co-op Group",
			slug="my-co-op-group",
			owner=self.user,
			is_public=True,
		)
		ServerMembership.objects.create(server=joined, user=self.user)
		GamingServer.objects.create(
			name="Another Public Group",
			slug="another-public-group",
			owner=self.other_user,
			is_public=True,
		)
		self.client.force_login(self.user)

		my_servers_url = reverse("community:my_servers")
		discover_url = reverse("community:discover")
		my_servers_response = self.client.get(my_servers_url)
		discover_response = self.client.get(discover_url)

		self.assertNotEqual(my_servers_url, discover_url)
		self.assertEqual(my_servers_response.status_code, 200)
		self.assertTemplateUsed(my_servers_response, "community/my_servers.html")
		self.assertContains(my_servers_response, "My Co-op Group")
		self.assertNotContains(my_servers_response, "Another Public Group")
		self.assertEqual(discover_response.status_code, 200)
		self.assertTemplateUsed(discover_response, "community/discover.html")
		self.assertContains(discover_response, "Another Public Group")
		self.assertContains(discover_response, "Discover communities")

	def test_channel_discover_lists_only_public_channels(self):
		public_server = GamingServer.objects.create(
			name="Open Community",
			slug="open-community",
			owner=self.user,
			is_public=True,
		)
		public_channel = ServerChannel.objects.create(
			server=public_server,
			name="general-chat",
			topic="Talk about games",
		)
		ServerChannel.objects.create(
			server=public_server,
			name="private-chat",
			is_private=True,
		)
		ServerChannel.objects.create(
			server=public_server,
			name="adult-chat",
			is_nsfw=True,
		)
		private_server = GamingServer.objects.create(
			name="Private Community",
			slug="private-community",
			owner=self.user,
			is_public=False,
		)
		ServerChannel.objects.create(server=private_server, name="private-server-chat")

		response = self.client.get(reverse("community:channels"))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, "general-chat")
		self.assertContains(response, "Open Community")
		self.assertNotContains(response, "private-chat")
		self.assertNotContains(response, "adult-chat")
		self.assertNotContains(response, "Private Community")
		self.assertEqual(list(response.context["channels"].object_list), [public_channel])

		filtered = self.client.get(reverse("community:channels"), {"q": "games"})
		self.assertEqual(list(filtered.context["channels"].object_list), [public_channel])
		self.client.force_login(self.other_user)
		joined_controls = self.client.get(reverse("community:channels"))
		self.assertContains(joined_controls, "Join server")

	def test_user_can_create_server_and_defaults_are_created(self):
		self.client.login(username="creator", password="strongpass123")

		response = self.client.post(
			reverse("community:create"),
			{
				"name": "Night Shift",
				"slug": "night-shift",
				"description": "Late-night co-op and banter",
				"category": GamingServer.Category.GAMING,
				"is_public": True,
			},
		)

		self.assertEqual(response.status_code, 302)
		server = GamingServer.objects.get(slug="night-shift")
		self.assertEqual(server.owner, self.user)
		self.assertTrue(server.channels.filter(name="general").exists())
		self.assertTrue(server.memberships.filter(user=self.user).exists())

	def test_private_server_requires_membership_to_view(self):
		server = GamingServer.objects.create(
			name="Hidden Club",
			slug="hidden-club",
			owner=self.user,
			is_public=False,
		)
		ServerMembership.objects.create(server=server, user=self.user)

		response = self.client.get(reverse("community:server", args=[server.slug]))

		self.assertEqual(response.status_code, 200)
		self.assertTemplateUsed(response, "community/server_private.html")

		self.client.login(username="visitor", password="strongpass123")
		response = self.client.get(reverse("community:server", args=[server.slug]))
		self.assertEqual(response.status_code, 200)
		self.assertTemplateUsed(response, "community/server_private.html")

		response = self.client.post(reverse("community:join", args=[server.slug]))
		self.assertEqual(response.status_code, 302)
		self.assertFalse(ServerMembership.objects.filter(server=server, user=self.other_user).exists())

	def test_invite_requires_post_acceptance_and_counts_use(self):
		server = GamingServer.objects.create(
			name="Invite Only",
			slug="invite-only",
			owner=self.user,
			is_public=False,
		)
		invite = ServerInvite.objects.create(
			server=server,
			created_by=self.user,
			code="JOIN1234",
			max_uses=1,
		)
		self.client.login(username="visitor", password="strongpass123")
		invite_url = reverse("community:invite", args=[invite.code])

		response = self.client.get(invite_url)
		self.assertEqual(response.status_code, 200)
		self.assertFalse(ServerMembership.objects.filter(server=server, user=self.other_user).exists())
		invite.refresh_from_db()
		self.assertEqual(invite.uses, 0)

		response = self.client.post(invite_url)
		self.assertEqual(response.status_code, 302)
		self.assertTrue(ServerMembership.objects.filter(server=server, user=self.other_user).exists())
		invite.refresh_from_db()
		self.assertEqual(invite.uses, 1)

	def test_read_only_role_cannot_post_to_channel(self):
		server = GamingServer.objects.create(
			name="Read Only",
			slug="read-only",
			owner=self.user,
			is_public=True,
		)
		role = ServerRole.objects.create(
			server=server,
			name="Reader",
			can_send_messages=False,
		)
		channel = ServerChannel.objects.create(server=server, name="updates")
		ServerMembership.objects.create(server=server, user=self.other_user, role=role)
		self.client.login(username="visitor", password="strongpass123")

		response = self.client.post(
			reverse("community:channel", args=[server.slug, channel.pk]),
			{"body": "Should not be accepted"},
		)

		self.assertEqual(response.status_code, 403)
		self.assertFalse(ChannelMessage.objects.filter(channel=channel).exists())

	def test_server_owner_can_edit_settings(self):
		server = GamingServer.objects.create(
			name="Owner Server",
			slug="owner-server",
			owner=self.user,
		)
		self.client.login(username="creator", password="strongpass123")

		response = self.client.post(
			reverse("community:server_edit", args=[server.slug]),
			{
				"name": "Updated Server",
				"slug": server.slug,
				"description": "Updated details",
				"category": GamingServer.Category.GAMING,
				"is_public": "on",
			},
		)

		self.assertEqual(response.status_code, 302)
		server.refresh_from_db()
		self.assertEqual(server.name, "Updated Server")

	def test_member_manager_can_create_and_revoke_invites(self):
		server = GamingServer.objects.create(
			name="Invite Management",
			slug="invite-management",
			owner=self.user,
		)
		role = ServerRole.objects.create(server=server, name="Member", can_manage_members=False)
		ServerMembership.objects.create(server=server, user=self.other_user, role=role)
		self.client.login(username="visitor", password="strongpass123")
		url = reverse("community:server_invite_create", args=[server.slug])
		expires_at = (timezone.now() + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M")

		self.assertEqual(self.client.post(url, {"max_uses": 2, "expires_at": expires_at}).status_code, 403)
		role.can_manage_members = True
		role.save(update_fields=("can_manage_members",))
		self.assertEqual(self.client.post(url, {"max_uses": 2, "expires_at": expires_at}).status_code, 302)
		invite = ServerInvite.objects.get(server=server)
		self.assertEqual(invite.max_uses, 2)
		self.assertIsNotNone(invite.expires_at)

		response = self.client.post(
			reverse("community:server_invite_revoke", args=[server.slug, invite.pk]),
		)
		self.assertEqual(response.status_code, 302)
		self.assertFalse(ServerInvite.objects.filter(pk=invite.pk).exists())
		self.assertEqual(
			self.client.get(reverse("community:invite", args=[invite.code])).status_code,
			404,
		)

	def test_only_owner_or_channel_manager_can_manage_channels(self):
		server = GamingServer.objects.create(
			name="Managed Server",
			slug="managed-server",
			owner=self.user,
		)
		channel = ServerChannel.objects.create(server=server, name="general")
		role = ServerRole.objects.create(server=server, name="Member")
		ServerMembership.objects.create(server=server, user=self.other_user, role=role)
		self.client.login(username="visitor", password="strongpass123")

		response = self.client.post(
			reverse("community:channel_create", args=[server.slug]),
			{"name": "unauthorized", "kind": ServerChannel.Kind.TEXT},
		)
		self.assertEqual(response.status_code, 403)
		self.assertEqual(
			self.client.post(reverse("community:channel_delete", args=[server.slug, channel.pk])).status_code,
			403,
		)

		role.can_manage_channels = True
		role.save(update_fields=("can_manage_channels",))
		response = self.client.post(
			reverse("community:channel_create", args=[server.slug]),
			{
				"name": "announcements",
				"kind": ServerChannel.Kind.ANNOUNCEMENT,
				"topic": "News and updates",
				"is_private": "",
				"slowmode_seconds": 0,
			},
		)
		self.assertEqual(response.status_code, 302)
		created_channel = ServerChannel.objects.get(server=server, name="announcements")
		response = self.client.post(
			reverse("community:channel_edit", args=[server.slug, created_channel.pk]),
			{
				"name": "news",
				"kind": ServerChannel.Kind.ANNOUNCEMENT,
				"topic": "Official updates",
				"is_private": "",
				"slowmode_seconds": 0,
			},
		)
		self.assertEqual(response.status_code, 302)
		created_channel.refresh_from_db()
		self.assertEqual(created_channel.name, "news")
		response = self.client.post(
			reverse("community:channel_delete", args=[server.slug, created_channel.pk]),
		)
		self.assertEqual(response.status_code, 302)
		self.assertFalse(ServerChannel.objects.filter(pk=created_channel.pk).exists())

	def test_channel_manager_cannot_override_same_or_higher_ranked_roles(self):
		server = GamingServer.objects.create(
			name="Privilege Guard",
			slug="privilege-guard",
			owner=self.user,
		)
		channel = ServerChannel.objects.create(server=server, name="general")
		manager_role = ServerRole.objects.create(
			server=server,
			name="Moderator",
			can_manage_channels=True,
			position=10,
		)
		equal_rank_role = ServerRole.objects.create(
			server=server,
			name="Trusted",
			position=10,
		)
		ServerMembership.objects.create(server=server, user=self.other_user, role=manager_role)
		self.client.login(username="visitor", password="testpass123")

		response = self.client.post(
			reverse("community:channel_permissions", args=(server.slug, channel.pk)),
			{
				f"override_{equal_rank_role.pk}": "on",
				f"view_{equal_rank_role.pk}": "on",
				f"send_{equal_rank_role.pk}": "on",
			},
		)
		self.assertEqual(response.status_code, 302)
		self.assertFalse(
			ChannelRolePermission.objects.filter(channel=channel, role=equal_rank_role).exists()
		)


class CommunityModerationAndPermissionsTests(TestCase):
	def setUp(self):
		self.owner = User.objects.create_user(username="server_owner", password="test-pass-123")
		self.member = User.objects.create_user(username="server_member", password="test-pass-123")
		self.server = GamingServer.objects.create(
			name="Test community",
			slug="test-community",
			owner=self.owner,
			is_public=True,
		)
		self.channel = ServerChannel.objects.create(server=self.server, name="general")
		self.role = ServerRole.objects.create(
			server=self.server,
			name="Member",
			is_default=True,
			position=0,
		)
		owner_role = ServerRole.objects.create(
			server=self.server, name="Owner", position=100, can_moderate=True,
		)
		ServerMembership.objects.create(server=self.server, user=self.owner, role=owner_role)
		self.membership = ServerMembership.objects.create(
			server=self.server, user=self.member, role=self.role,
		)

	def test_banned_member_cannot_read_or_react_in_public_channel(self):
		message = ChannelMessage.objects.create(
			channel=self.channel, author=self.owner, body="reported message",
		)
		self.membership.is_banned = True
		self.membership.save(update_fields=("is_banned",))
		self.client.login(username="server_member", password="test-pass-123")

		self.assertEqual(
			self.client.get(reverse("community:channel", args=(self.server.slug, self.channel.pk))).status_code,
			403,
		)
		self.assertEqual(
			self.client.post(reverse("community:react_message", args=(message.pk,)), {"emoji": "👍"}).status_code,
			403,
		)
		self.assertFalse(message.reactions.exists())

	def test_message_reactions_require_membership_and_toggle_or_change(self):
		message = ChannelMessage.objects.create(
			channel=self.channel,
			author=self.owner,
			body="React to this message",
		)
		non_member = User.objects.create_user(username="channel_visitor")
		reaction_url = reverse("community:react_message", args=(message.pk,))
		self.client.logout()
		self.assertEqual(self.client.post(reaction_url, {"emoji": "👍"}).status_code, 302)
		self.assertFalse(message.reactions.exists())

		self.client.force_login(non_member)
		self.assertEqual(
			self.client.post(reaction_url, {"emoji": "👍"}).status_code,
			403,
		)
		self.assertFalse(message.reactions.exists())
		self.client.force_login(self.member)
		self.assertEqual(self.client.post(reaction_url, {"emoji": "👍"}).status_code, 302)
		self.assertEqual(
			list(message.reactions.values_list("user_id", "emoji")),
			[(self.member.pk, "👍")],
		)
		channel_url = reverse(
			"community:channel",
			args=(self.server.slug, self.channel.pk),
		)
		page = self.client.get(channel_url)
		self.assertContains(page, 'aria-pressed="true"')

		self.assertEqual(self.client.post(reaction_url, {"emoji": "❤️"}).status_code, 302)
		self.assertEqual(
			list(message.reactions.values_list("user_id", "emoji")),
			[(self.member.pk, "❤️")],
		)
		self.assertEqual(self.client.post(reaction_url, {"emoji": "❤️"}).status_code, 302)
		self.assertFalse(message.reactions.exists())

		self.client.logout()
		self.assertEqual(self.client.post(reaction_url, {"emoji": "👍"}).status_code, 302)
		self.assertFalse(message.reactions.exists())

	def test_channel_role_override_controls_read_and_write_access(self):
		ChannelRolePermission.objects.create(
			channel=self.channel, role=self.role, can_view=False, can_send_messages=False,
		)
		self.client.login(username="server_member", password="test-pass-123")
		url = reverse("community:channel", args=(self.server.slug, self.channel.pk))
		self.assertEqual(self.client.get(url).status_code, 403)

		permission = ChannelRolePermission.objects.get(channel=self.channel, role=self.role)
		permission.can_view = True
		permission.save(update_fields=("can_view",))
		self.assertEqual(self.client.get(url).status_code, 200)
		self.assertEqual(self.client.post(url, {"body": "not allowed"}).status_code, 403)
		self.assertFalse(ChannelMessage.objects.filter(body="not allowed").exists())

	def test_channel_permission_management_view_saves_role_override(self):
		self.client.login(username="server_owner", password="test-pass-123")
		url = reverse(
			"community:channel_permissions", args=(self.server.slug, self.channel.pk),
		)
		self.assertEqual(self.client.get(url).status_code, 200)
		response = self.client.post(url, {
			f"override_{self.role.pk}": "on",
			f"view_{self.role.pk}": "on",
		})
		self.assertEqual(response.status_code, 302)
		permission = ChannelRolePermission.objects.get(
			channel=self.channel, role=self.role,
		)
		self.assertTrue(permission.can_view)
		self.assertFalse(permission.can_send_messages)

	def test_slowmode_prevents_rapid_repeat_messages(self):
		self.channel.slowmode_seconds = 120
		self.channel.save(update_fields=("slowmode_seconds",))
		ChannelMessage.objects.create(
			channel=self.channel, author=self.member, body="First message",
		)
		self.client.login(username="server_member", password="test-pass-123")
		response = self.client.post(
			reverse("community:channel", args=(self.server.slug, self.channel.pk)),
			{"body": "Second message"},
		)
		self.assertEqual(response.status_code, 302)
		self.assertFalse(ChannelMessage.objects.filter(body="Second message").exists())

	def test_message_report_is_visible_to_moderator_and_audited(self):
		message = ChannelMessage.objects.create(
			channel=self.channel, author=self.owner, body="unsafe message",
		)
		self.client.login(username="server_member", password="test-pass-123")
		response = self.client.post(
			reverse("community:report_message", args=(message.pk,)),
			{"reason": ModerationReport.Reason.HARASSMENT, "details": "Please review"},
		)
		self.assertEqual(response.status_code, 302)
		report = ModerationReport.objects.get(message=message)
		self.assertEqual(report.reporter, self.member)

		self.role.can_moderate = True
		self.role.save(update_fields=("can_moderate",))
		self.assertEqual(
			self.client.get(reverse("community:moderation_queue", args=(self.server.slug,))).status_code,
			200,
		)
		self.client.post(
			reverse("community:update_report", args=(self.server.slug, report.pk)),
			{"status": ModerationReport.Status.RESOLVED, "reviewer_note": "Reviewed"},
		)
		report.refresh_from_db()
		self.assertEqual(report.status, ModerationReport.Status.RESOLVED)
		self.assertEqual(report.reviewed_by, self.member)
		self.assertTrue(self.server.audit_logs.filter(action="report.created").exists())
		self.assertTrue(self.server.audit_logs.filter(action="report.reviewed").exists())

	def test_timeout_blocks_message_creation_and_moderation_is_recorded(self):
		self.role.can_moderate = True
		self.role.position = 50
		self.role.save(update_fields=("can_moderate", "position"))
		self.membership.timeout_until = timezone.now() + timedelta(minutes=30)
		self.membership.save(update_fields=("timeout_until",))
		self.client.login(username="server_member", password="test-pass-123")
		channel_url = reverse("community:channel", args=(self.server.slug, self.channel.pk))
		self.assertEqual(self.client.post(channel_url, {"body": "timed out"}).status_code, 403)
		self.assertFalse(ChannelMessage.objects.filter(body="timed out").exists())

		self.membership.timeout_until = None
		self.membership.save(update_fields=("timeout_until",))
		self.assertEqual(self.client.post(
			reverse("community:moderate_member", args=(self.server.slug, self.owner.pk)),
			{"action": ModerationAction.Kind.BAN, "reason": "test"},
		).status_code, 403)
		junior = User.objects.create_user(username="junior_member", password="test-pass-123")
		junior_role = ServerRole.objects.create(server=self.server, name="Junior", position=1)
		junior_membership = ServerMembership.objects.create(
			server=self.server, user=junior, role=junior_role,
		)
		response = self.client.post(
			reverse("community:moderate_member", args=(self.server.slug, junior.pk)),
			{"action": ModerationAction.Kind.BAN, "reason": "Repeated disruption"},
		)
		self.assertEqual(response.status_code, 302)
		junior_membership.refresh_from_db()
		self.assertTrue(junior_membership.is_banned)
		self.assertTrue(
			ModerationAction.objects.filter(
				server=self.server, target=junior, kind=ModerationAction.Kind.BAN,
			).exists()
		)

	def test_owner_can_create_and_assign_custom_roles_but_members_cannot(self):
		self.client.force_login(self.owner)
		create_url = reverse("community:role_create", args=(self.server.slug,))
		created = self.client.post(create_url, {
			"name": "Event helper",
			"color": "#2A74D9",
			"can_manage_channels": "",
			"can_manage_members": "",
			"can_moderate": "",
			"can_view_audit_log": "",
			"can_send_messages": "on",
			"position": 10,
		})
		self.assertEqual(created.status_code, 302)
		role = ServerRole.objects.get(server=self.server, name="Event helper")

		assigned = self.client.post(
			reverse(
				"community:role_assign",
				args=(self.server.slug, self.member.pk),
			),
			{"role": role.pk},
		)
		self.assertEqual(assigned.status_code, 302)
		self.membership.refresh_from_db()
		self.assertEqual(self.membership.role, role)
		self.assertTrue(self.server.audit_logs.filter(
			action="role.created", target_id=role.pk,
		).exists())
		self.assertTrue(self.server.audit_logs.filter(
			action="member.role_assigned", target_id=self.membership.pk,
		).exists())

		self.assertEqual(
			self.client.post(
				reverse("community:role_delete", args=(self.server.slug, self.role.pk)),
			).status_code,
			302,
		)
		self.assertTrue(ServerRole.objects.filter(pk=self.role.pk).exists())
		self.client.force_login(self.member)
		self.assertEqual(self.client.post(create_url, {
			"name": "Unauthorized role",
			"color": "#123456",
			"position": 1,
		}).status_code, 403)
