from channels.generic.websocket import AsyncJsonWebsocketConsumer
from channels.db import database_sync_to_async


class ChannelConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        user = self.scope["user"]
        if not user.is_authenticated:
            await self.close(code=4401)
            return
        self.channel_id = self.scope["url_route"]["kwargs"]["channel_id"]
        if not await self._can_access(user, self.channel_id):
            await self.close(code=4403)
            return
        self.group_name = f"channel_{self.channel_id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive_json(self, content):
        if content.get("type") == "typing" and await self._can_send(
            self.scope["user"], self.channel_id,
        ):
            await self.channel_layer.group_send(self.group_name, {
                "type": "chat.typing",
                "username": self.scope["user"].username,
            })

    async def chat_message(self, event):
        await self.send_json({
            "type": "message",
            "message_id": event["message_id"],
            "author": event["author"],
            "body": event["body"],
            "created_at": event["created_at"],
        })

    async def chat_typing(self, event):
        if event["username"] != self.scope["user"].username:
            await self.send_json({"type": "typing", "username": event["username"]})

    @database_sync_to_async
    def _can_access(self, user, channel_id):
        from community.models import ChannelRolePermission, ServerChannel, ServerMembership
        try:
            ch = ServerChannel.objects.select_related("server").get(pk=channel_id)
        except ServerChannel.DoesNotExist:
            return False
        membership = ServerMembership.objects.filter(
            server=ch.server, user=user,
        ).select_related("role").first()
        if membership and membership.is_banned:
            return False
        if ch.server.owner_id == user.pk:
            return True
        if membership:
            permission = ChannelRolePermission.objects.filter(
                channel=ch, role_id=membership.role_id,
            ).first() if membership.role_id else None
            return permission.can_view if permission else True
        return ch.server.is_public and not ch.is_private

    @database_sync_to_async
    def _can_send(self, user, channel_id):
        from django.utils import timezone
        from community.models import ChannelRolePermission, ServerChannel, ServerMembership
        try:
            channel = ServerChannel.objects.select_related("server").get(pk=channel_id)
        except ServerChannel.DoesNotExist:
            return False
        membership = ServerMembership.objects.filter(
            server=channel.server, user=user, is_banned=False,
        ).select_related("role").first()
        if not membership or (membership.timeout_until and membership.timeout_until > timezone.now()):
            return False
        permission = ChannelRolePermission.objects.filter(
            channel=channel, role_id=membership.role_id,
        ).first() if membership.role_id else None
        return (
            permission.can_send_messages if permission
            else not membership.role or membership.role.can_send_messages
        )
