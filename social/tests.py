from datetime import timedelta

from asgiref.sync import async_to_sync
from django.test import TestCase
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from social.models import (
    Conversation,
    ConversationMember,
    DirectMessage,
    Block,
    Follow,
    FriendRequest,
    Friendship,
    UserProfile,
)
from social.consumers import ConversationConsumer
from user.models import User


class SocialWorkflowTests(TestCase):
    def setUp(self):
        self.viewer = User.objects.create_user(
            username="viewer", password="Strong-pass-123",
        )
        self.target = User.objects.create_user(
            username="target", password="Strong-pass-123",
        )

    def test_public_profile_and_friend_request_pages_render(self):
        self.client.force_login(self.viewer)
        response = self.client.get(reverse("social:profile", kwargs={"username": self.target.username}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.target.username)

        response = self.client.post(
            reverse("social:send_friend_request", kwargs={"username": self.target.username})
        )
        self.assertRedirects(response, reverse("social:profile", kwargs={"username": self.target.username}))
        self.assertTrue(
            FriendRequest.objects.filter(
                sender=self.viewer,
                receiver=self.target,
                status=FriendRequest.Status.PENDING,
            ).exists()
        )

    def test_private_profile_is_visible_only_to_its_owner(self):
        profile, _ = UserProfile.objects.get_or_create(user=self.target)
        profile.profile_visibility = UserProfile.Visibility.PRIVATE
        profile.save(update_fields=("profile_visibility",))

        self.client.force_login(self.viewer)
        response = self.client.get(
            reverse("social:profile", kwargs={"username": self.target.username}),
        )
        self.assertEqual(response.status_code, 404)

        profile.profile_visibility = UserProfile.Visibility.FRIENDS
        profile.save(update_fields=("profile_visibility",))
        self.assertEqual(
            self.client.get(
                reverse("social:profile", kwargs={"username": self.target.username}),
            ).status_code,
            404,
        )

        user_a, user_b = sorted((self.viewer, self.target), key=lambda user: user.pk)
        Friendship.objects.create(user_a=user_a, user_b=user_b)
        self.assertEqual(
            self.client.get(
                reverse("social:profile", kwargs={"username": self.target.username}),
            ).status_code,
            200,
        )

        self.client.force_login(self.target)
        response = self.client.get(
            reverse("social:profile", kwargs={"username": self.target.username}),
        )
        self.assertEqual(response.status_code, 200)

    def test_profile_displays_public_details_and_presence_privately(self):
        profile, _ = UserProfile.objects.get_or_create(user=self.target)
        profile.location = "Seattle"
        profile.website = "https://example.test/"
        profile.presence = UserProfile.Presence.ONLINE
        profile.last_seen = timezone.now() - timedelta(minutes=1)
        profile.save()
        self.client.force_login(self.viewer)
        url = reverse("social:profile", kwargs={"username": self.target.username})

        response = self.client.get(url)
        self.assertContains(response, "Seattle")
        self.assertContains(response, "https://example.test/")
        self.assertContains(response, "Online")
        self.assertEqual(response.context["show_presence"], True)

        Block.objects.create(blocker=self.viewer, blocked=self.target)
        blocked_response = self.client.get(url)
        self.assertEqual(blocked_response.context["show_presence"], False)
        self.assertNotContains(blocked_response, "Last seen")

    def test_authenticated_activity_updates_visible_presence_throttled(self):
        profile, _ = UserProfile.objects.get_or_create(user=self.viewer)
        profile.presence = UserProfile.Presence.ONLINE
        profile.last_seen = timezone.now() - timedelta(hours=1)
        profile.save()
        self.client.force_login(self.viewer)
        self.client.get(reverse("user:store"))
        profile.refresh_from_db()
        updated_seen = profile.last_seen
        self.assertGreater(updated_seen, timezone.now() - timedelta(minutes=2))

        self.client.get(reverse("user:store"))
        profile.refresh_from_db()
        self.assertEqual(profile.last_seen, updated_seen)

    def test_following_and_dm_pages_render_for_members(self):
        self.client.force_login(self.viewer)
        response = self.client.get(reverse("social:friends"))
        self.assertEqual(response.status_code, 200)

        response = self.client.get(reverse("social:following"))
        self.assertEqual(response.status_code, 200)

        Follow.objects.create(follower=self.viewer, followee=self.target)
        response = self.client.get(reverse("social:following"))
        self.assertContains(response, self.target.username)

        conversation = Conversation.objects.create(kind=Conversation.Kind.DIRECT, created_by=self.viewer)
        ConversationMember.objects.create(conversation=conversation, user=self.viewer)
        ConversationMember.objects.create(conversation=conversation, user=self.target)
        DirectMessage.objects.create(
            conversation=conversation,
            sender=self.viewer,
            body="Hello there",
        )

        response = self.client.get(reverse("social:inbox"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Hello there")

        response = self.client.get(reverse("social:conversation", kwargs={"conv_id": conversation.pk}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Hello there")

    def test_conversation_search_filters_messages_and_inbox_search_works(self):
        conversation = Conversation.objects.create(kind=Conversation.Kind.DIRECT, created_by=self.viewer)
        ConversationMember.objects.create(conversation=conversation, user=self.viewer)
        ConversationMember.objects.create(conversation=conversation, user=self.target)
        DirectMessage.objects.create(conversation=conversation, sender=self.viewer, body="Hello world")
        DirectMessage.objects.create(conversation=conversation, sender=self.target, body="Plan meeting")
        DirectMessage.objects.create(conversation=conversation, sender=self.viewer, body="Later today")

        self.client.force_login(self.viewer)
        response = self.client.get(
            reverse("social:conversation", kwargs={"conv_id": conversation.pk}),
            {"q": "meeting"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["messages_page"].object_list.values_list("body", flat=True)), ["Plan meeting"])

        inbox_response = self.client.get(reverse("social:inbox"), {"q": "meeting"})
        self.assertEqual(inbox_response.status_code, 200)
        self.assertEqual(len(inbox_response.context["memberships"]), 1)

    def test_block_prevents_access_to_existing_direct_conversation(self):
        conversation = Conversation.objects.create(kind=Conversation.Kind.DIRECT, created_by=self.viewer)
        ConversationMember.objects.create(conversation=conversation, user=self.viewer)
        ConversationMember.objects.create(conversation=conversation, user=self.target)
        DirectMessage.objects.create(
            conversation=conversation,
            sender=self.viewer,
            body="Existing message",
        )
        Block.objects.create(blocker=self.viewer, blocked=self.target)

        self.client.force_login(self.target)
        response = self.client.get(
            reverse("social:conversation", kwargs={"conv_id": conversation.pk}),
        )
        self.assertEqual(response.status_code, 403)

        response = self.client.post(
            reverse("social:conversation", kwargs={"conv_id": conversation.pk}),
            {"body": "New message"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(DirectMessage.objects.filter(body="New message").exists())


class ConversationConsumerPermissionTests(TransactionTestCase):
    def test_blocked_member_is_rejected_by_websocket_authorization(self):
        viewer = User.objects.create_user(username="ws-viewer", password="strongpass123")
        blocked_user = User.objects.create_user(username="ws-blocked", password="strongpass123")
        conversation = Conversation.objects.create(kind=Conversation.Kind.DIRECT, created_by=viewer)
        ConversationMember.objects.create(conversation=conversation, user=viewer)
        ConversationMember.objects.create(conversation=conversation, user=blocked_user)
        Block.objects.create(blocker=viewer, blocked=blocked_user)

        consumer = ConversationConsumer()

        self.assertFalse(async_to_sync(consumer._is_member)(blocked_user, conversation.pk))
