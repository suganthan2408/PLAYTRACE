from channels.generic.websocket import AsyncJsonWebsocketConsumer
from channels.db import database_sync_to_async


class ConversationConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        user = self.scope["user"]
        if not user.is_authenticated:
            await self.close(code=4401)
            return
        self.conv_id = self.scope["url_route"]["kwargs"]["conv_id"]
        # Verify membership
        if not await self._is_member(user, self.conv_id):
            await self.close(code=4403)
            return
        self.group_name = f"conv_{self.conv_id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive_json(self, content):
        """Client sends {type: 'typing'} for typing indicators."""
        if content.get("type") == "typing":
            await self.channel_layer.group_send(self.group_name, {
                "type": "chat.typing",
                "username": self.scope["user"].username,
            })

    async def chat_message(self, event):
        await self.send_json({
            "type": "message",
            "message_id": event["message_id"],
            "sender": event["sender"],
            "body": event["body"],
            "created_at": event["created_at"],
        })

    async def chat_typing(self, event):
        if event["username"] != self.scope["user"].username:
            await self.send_json({
                "type": "typing",
                "username": event["username"],
            })

    @database_sync_to_async
    def _is_member(self, user, conv_id):
        from django.db.models import Q
        from social.models import Block, Conversation, ConversationMember

        conversation = Conversation.objects.filter(pk=conv_id).first()
        if not conversation or not ConversationMember.objects.filter(
            conversation=conversation, user=user,
        ).exists():
            return False
        if conversation.kind == Conversation.Kind.DIRECT:
            other_member_ids = conversation.memberships.exclude(user=user).values_list(
                "user_id", flat=True,
            )
            return not Block.objects.filter(
                Q(blocker=user, blocked_id__in=other_member_ids)
                | Q(blocker_id__in=other_member_ids, blocked=user)
            ).exists()
        return True
