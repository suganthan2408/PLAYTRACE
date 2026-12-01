from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer


class StreamChatConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        user = self.scope["user"]
        if not user.is_authenticated:
            await self.close(code=4401)
            return
        self.session_id = self.scope["url_route"]["kwargs"]["session_id"]
        self.group_name = f"stream_{self.session_id}"
        connection_id = await self._connect_viewer(user, self.session_id)
        if not connection_id:
            await self.close(code=4404)
            return
        self.connection_id = connection_id
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)
        if hasattr(self, "connection_id"):
            await self._disconnect_viewer(self.connection_id)

    async def receive_json(self, content):
        if content.get("type") != "message":
            return
        body = content.get("body", "")
        if not isinstance(body, str):
            await self.send_json({"type": "error", "message": "Message body must be text."})
            return
        body = body.strip()
        if not body or len(body) > 500:
            await self.send_json({"type": "error", "message": "Messages must contain 1-500 characters."})
            return
        message = await self._save_message(
            self.scope["user"], self.session_id, body,
        )
        if not message:
            await self.send_json({"type": "error", "message": "Stream chat rate limit reached."})
            return
        await self.channel_layer.group_send(
            self.group_name,
            {
                "type": "stream.chat_message",
                "message_id": message["id"],
                "author": message["author"],
                "body": message["body"],
                "created_at": message["created_at"],
            },
        )

    async def stream_chat_message(self, event):
        await self.send_json({
            "type": "message",
            "message_id": event["message_id"],
            "author": event["author"],
            "body": event["body"],
            "created_at": event["created_at"],
        })

    @database_sync_to_async
    def _connect_viewer(self, user, session_id):
        from django.db.models import Q
        from streams.models import LiveSession, StreamViewer

        session = LiveSession.objects.filter(
            pk=session_id, status=LiveSession.Status.LIVE,
            creator__is_active=True,
        ).filter(
            Q(channel__isnull=True)
            | Q(channel__is_active=True, channel__user__is_active=True),
        ).first()
        if not session:
            return None
        viewer = StreamViewer.objects.create(session=session, user=user)
        count = StreamViewer.objects.filter(
            session=session, disconnected_at__isnull=True,
        ).values("user_id").distinct().count()
        session.viewer_count = count
        session.peak_viewers = max(session.peak_viewers, count)
        session.save(update_fields=("viewer_count", "peak_viewers", "updated_at"))
        return str(viewer.connection_id)

    @database_sync_to_async
    def _disconnect_viewer(self, connection_id):
        from django.utils import timezone
        from streams.models import LiveSession, StreamViewer

        viewer = StreamViewer.objects.filter(
            connection_id=connection_id, disconnected_at__isnull=True,
        ).select_related("session").first()
        if not viewer:
            return
        viewer.disconnected_at = timezone.now()
        viewer.save(update_fields=("disconnected_at",))
        active = StreamViewer.objects.filter(
            session=viewer.session, disconnected_at__isnull=True,
        ).values("user_id").distinct().count()
        LiveSession.objects.filter(pk=viewer.session_id).update(viewer_count=active)

    @database_sync_to_async
    def _save_message(self, user, session_id, body):
        from datetime import timedelta
        from django.db.models import Q
        from django.utils import timezone
        from streams.models import LiveSession, StreamChatMessage

        session = LiveSession.objects.filter(
            pk=session_id, status=LiveSession.Status.LIVE,
            creator__is_active=True,
        ).filter(
            Q(channel__isnull=True)
            | Q(channel__is_active=True, channel__user__is_active=True),
        ).first()
        if not session:
            return None
        if StreamChatMessage.objects.filter(
            session=session,
            author=user,
            created_at__gte=timezone.now() - timedelta(seconds=60),
        ).count() >= 10:
            return None
        message = StreamChatMessage.objects.create(
            session=session, author=user, body=body,
        )
        return {
            "id": message.pk,
            "author": user.username,
            "body": body,
            "created_at": message.created_at.isoformat(),
        }
