from django.contrib.auth import get_user_model
from django.test import TestCase
from django.test import TransactionTestCase
from django.urls import reverse

from parties.models import PartyInvitation, PartyRoom
from shorts.models import Short
from social.models import Conversation, ConversationMember, Friendship


User = get_user_model()


class PartyRoomFlowTests(TestCase):
    def setUp(self):
        self.host = User.objects.create_user(username="host", password="strongpass123")
        self.friend = User.objects.create_user(username="friend", password="strongpass123")
        self.stranger = User.objects.create_user(username="stranger", password="strongpass123")
        user_a, user_b = sorted((self.host, self.friend), key=lambda user: user.pk)
        Friendship.objects.create(user_a=user_a, user_b=user_b)

    def test_create_private_party_invites_friends_and_reuses_group_chat(self):
        self.client.force_login(self.host)
        response = self.client.post(reverse("parties:create"), {
            "name": "Raid group",
            "description": "Tonight's run",
            "visibility": PartyRoom.Visibility.PRIVATE,
            "max_members": 4,
            "invitees": [self.friend.pk],
        })

        self.assertEqual(response.status_code, 302)
        room = PartyRoom.objects.get(name="Raid group")
        self.assertEqual(room.conversation.kind, Conversation.Kind.GROUP)
        self.assertTrue(ConversationMember.objects.filter(conversation=room.conversation, user=self.host).exists())
        invitation = PartyInvitation.objects.get(room=room, invitee=self.friend)
        self.assertEqual(invitation.status, PartyInvitation.Status.PENDING)

    def test_private_party_hides_from_strangers_and_invitee_can_accept(self):
        conversation = Conversation.objects.create(kind=Conversation.Kind.GROUP, name="Private raid", created_by=self.host)
        ConversationMember.objects.create(conversation=conversation, user=self.host, is_admin=True)
        room = PartyRoom.objects.create(
            name="Private raid",
            host=self.host,
            conversation=conversation,
            visibility=PartyRoom.Visibility.PRIVATE,
        )
        invitation = PartyInvitation.objects.create(room=room, inviter=self.host, invitee=self.friend)
        self.client.force_login(self.stranger)
        self.assertEqual(self.client.get(reverse("parties:detail", args=[room.pk])).status_code, 404)

        self.client.force_login(self.friend)
        response = self.client.post(
            reverse("parties:respond", args=[invitation.pk]),
            {"action": "accept"},
        )
        self.assertEqual(response.status_code, 302)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, PartyInvitation.Status.ACCEPTED)
        self.assertTrue(ConversationMember.objects.filter(conversation=conversation, user=self.friend).exists())

    def test_public_join_respects_capacity_and_host_only_controls(self):
        conversation = Conversation.objects.create(kind=Conversation.Kind.GROUP, name="Public raid", created_by=self.host)
        ConversationMember.objects.create(conversation=conversation, user=self.host, is_admin=True)
        room = PartyRoom.objects.create(
            name="Public raid",
            host=self.host,
            conversation=conversation,
            visibility=PartyRoom.Visibility.PUBLIC,
            max_members=2,
        )
        self.client.force_login(self.stranger)
        response = self.client.post(reverse("parties:join", args=[room.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(room.member_count, 2)

        response = self.client.post(reverse("parties:close", args=[room.pk]))
        self.assertEqual(response.status_code, 404)
        self.client.force_login(self.host)
        self.assertEqual(self.client.post(reverse("parties:close", args=[room.pk])).status_code, 302)
        room.refresh_from_db()
        self.assertFalse(room.is_open)

    def test_declined_or_revoked_invitation_does_not_authorize_private_room(self):
        conversation = Conversation.objects.create(kind=Conversation.Kind.GROUP, name="Private chat", created_by=self.host)
        ConversationMember.objects.create(conversation=conversation, user=self.host, is_admin=True)
        room = PartyRoom.objects.create(
            name="Private chat",
            host=self.host,
            conversation=conversation,
            visibility=PartyRoom.Visibility.PRIVATE,
        )
        invitation = PartyInvitation.objects.create(
            room=room,
            inviter=self.host,
            invitee=self.friend,
            status=PartyInvitation.Status.DECLINED,
        )
        self.client.force_login(self.friend)

        self.assertEqual(self.client.get(reverse("parties:detail", args=[room.pk])).status_code, 404)
        invitation.status = PartyInvitation.Status.REVOKED
        invitation.save(update_fields=("status", "updated_at"))
        self.assertEqual(self.client.get(reverse("parties:detail", args=[room.pk])).status_code, 404)


class WatchTogetherFlowTests(TestCase):
    def setUp(self):
        self.host = User.objects.create_user(username="watch-host", password="strongpass123")
        self.guest = User.objects.create_user(username="watch-guest", password="strongpass123")
        self.outsider = User.objects.create_user(username="watch-outsider", password="strongpass123")
        from admin.models import Game
        self.game = Game.objects.create(
            title="Watch Game",
            slug="watch-game",
            description="Game for shared clips",
            is_published=True,
        )
        self.short = Short.objects.create(
            creator=self.host,
            title="Shared highlight",
            video="shorts/shared-highlight.mp4",
            game=self.game,
        )
        conversation = Conversation.objects.create(
            kind=Conversation.Kind.GROUP,
            name="Watch party",
            created_by=self.host,
        )
        ConversationMember.objects.create(conversation=conversation, user=self.host, is_admin=True)
        ConversationMember.objects.create(conversation=conversation, user=self.guest)
        self.room = PartyRoom.objects.create(
            name="Watch party",
            host=self.host,
            conversation=conversation,
            visibility=PartyRoom.Visibility.PRIVATE,
        )

    def test_host_starts_watch_room_and_members_can_view(self):
        self.client.force_login(self.host)
        response = self.client.post(
            reverse("parties:watch_create", args=[self.room.pk]),
            {"short": self.short.pk},
        )
        self.assertEqual(response.status_code, 302)

        from parties.models import WatchTogetherSession
        session = WatchTogetherSession.objects.get(room=self.room)
        self.client.force_login(self.guest)
        response = self.client.get(reverse("parties:watch", args=[session.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Shared highlight")

        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(reverse("parties:watch", args=[session.pk])).status_code, 404)

    def test_non_host_cannot_start_watch_room(self):
        self.client.force_login(self.guest)
        response = self.client.post(
            reverse("parties:watch_create", args=[self.room.pk]),
            {"short": self.short.pk},
        )
        self.assertEqual(response.status_code, 404)


class WatchTogetherConsumerPermissionTests(TransactionTestCase):
    def test_only_party_members_connect_and_only_host_updates_playback(self):
        from asgiref.sync import async_to_sync
        from admin.models import Game
        from parties.consumers import WatchTogetherConsumer
        from parties.models import WatchTogetherSession

        host = User.objects.create_user(username="sync-host", password="strongpass123")
        guest = User.objects.create_user(username="sync-guest", password="strongpass123")
        outsider = User.objects.create_user(username="sync-outsider", password="strongpass123")
        game = Game.objects.create(title="Sync Game", slug="sync-game", description="Game")
        short = Short.objects.create(creator=host, title="Sync clip", video="shorts/sync.mp4", game=game)
        conversation = Conversation.objects.create(kind=Conversation.Kind.GROUP, created_by=host)
        ConversationMember.objects.create(conversation=conversation, user=host)
        ConversationMember.objects.create(conversation=conversation, user=guest)
        room = PartyRoom.objects.create(name="Sync room", host=host, conversation=conversation)
        session = WatchTogetherSession.objects.create(room=room, short=short)
        consumer = WatchTogetherConsumer()

        self.assertIsNotNone(async_to_sync(consumer._get_state)(guest, session.pk))
        self.assertIsNone(async_to_sync(consumer._get_state)(outsider, session.pk))
        self.assertFalse(async_to_sync(consumer._save_state)(guest, session.pk, 8.0, True))
        self.assertTrue(async_to_sync(consumer._save_state)(host, session.pk, 8.0, True))
        self.assertIsNone(async_to_sync(consumer._save_state)(host, session.pk, 86_401, True))
        session.refresh_from_db()
        self.assertEqual(session.position_seconds, 8.0)
        self.assertTrue(session.is_playing)