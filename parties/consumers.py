import math

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer


class PartyRTCConsumer(AsyncJsonWebsocketConsumer):
    max_participants = 6

    async def connect(self):
        user = self.scope["user"]
        if not user.is_authenticated:
            await self.close(code=4401)
            return
        self.room_id = self.scope["url_route"]["kwargs"]["room_id"]
        peers = await self._get_peer_ids(user.pk, self.room_id)
        if peers is None:
            await self.close(code=4403)
            return
        if len(peers) >= self.max_participants:
            await self.close(code=4429)
            return

        self.room_group = f"party_rtc_room_{self.room_id}"
        self.user_group = f"party_rtc_room_{self.room_id}_user_{user.pk}"
        await self.channel_layer.group_add(self.room_group, self.channel_name)
        await self.channel_layer.group_add(self.user_group, self.channel_name)
        await self.accept()
        await self.send_json({"type": "ready", "user_id": user.pk, "peers": peers})
        await self.channel_layer.group_send(
            self.room_group,
            {"type": "rtc.peer_joined", "user_id": user.pk},
        )

    async def disconnect(self, close_code):
        if hasattr(self, "room_group"):
            await self.channel_layer.group_discard(self.room_group, self.channel_name)
            await self.channel_layer.group_discard(self.user_group, self.channel_name)
            await self.channel_layer.group_send(
                self.room_group,
                {"type": "rtc.peer_left", "user_id": self.scope["user"].pk},
            )

    async def receive_json(self, content):
        if content.get("type") != "signal":
            return
        target_id = content.get("target")
        signal = content.get("signal")
        if (
            not isinstance(target_id, int)
            or isinstance(target_id, bool)
            or target_id == self.scope["user"].pk
            or not isinstance(signal, dict)
        ):
            return
        signal_type = signal.get("type")
        if signal_type in {"offer", "answer"}:
            sdp = signal.get("sdp")
            if not isinstance(sdp, str) or not sdp or len(sdp) > 24_000:
                return
            validated_signal = {"type": signal_type, "sdp": sdp}
        elif signal_type == "ice":
            candidate = signal.get("candidate")
            if not isinstance(candidate, str) or len(candidate) > 2_048:
                return
            sdp_mid = signal.get("sdpMid")
            line_index = signal.get("sdpMLineIndex")
            if sdp_mid is not None and (
                not isinstance(sdp_mid, str) or len(sdp_mid) > 64
            ):
                return
            if line_index is not None and (
                not isinstance(line_index, int)
                or isinstance(line_index, bool)
                or line_index < 0
            ):
                return
            validated_signal = {
                "type": "ice",
                "candidate": candidate,
                "sdpMid": sdp_mid,
                "sdpMLineIndex": line_index,
            }
            username_fragment = signal.get("usernameFragment")
            if isinstance(username_fragment, str) and len(username_fragment) <= 256:
                validated_signal["usernameFragment"] = username_fragment
        else:
            return
        if await self._can_signal(self.room_id, self.scope["user"].pk, target_id):
            await self.channel_layer.group_send(
                f"party_rtc_room_{self.room_id}_user_{target_id}",
                {
                    "type": "rtc.signal",
                    "sender_id": self.scope["user"].pk,
                    "signal": validated_signal,
                },
            )

    async def rtc_peer_joined(self, event):
        if event["user_id"] != self.scope["user"].pk:
            await self.send_json({"type": "peer_joined", "user_id": event["user_id"]})

    async def rtc_peer_left(self, event):
        if event["user_id"] != self.scope["user"].pk:
            await self.send_json({"type": "peer_left", "user_id": event["user_id"]})

    async def rtc_signal(self, event):
        await self.send_json({
            "type": "signal",
            "sender_id": event["sender_id"],
            "signal": event["signal"],
        })

    @database_sync_to_async
    def _get_peer_ids(self, user_id, room_id):
        from parties.models import PartyRoom
        from social.models import Block, ConversationMember
        from django.db.models import Q

        try:
            room = PartyRoom.objects.get(pk=room_id, is_open=True)
        except PartyRoom.DoesNotExist:
            return None
        if not ConversationMember.objects.filter(
            conversation=room.conversation,
            user_id=user_id,
        ).exists():
            return None
        members = list(
            ConversationMember.objects.filter(
                conversation=room.conversation,
            ).values_list("user_id", flat=True)
        )
        if len(members) > self.max_participants:
            return None
        peers = [member_id for member_id in members if member_id != user_id]
        blocked = set(Block.objects.filter(
            Q(blocker_id=user_id, blocked_id__in=peers)
            | Q(blocked_id=user_id, blocker_id__in=peers)
        ).values_list("blocked_id", flat=True))
        blocked.update(Block.objects.filter(
            Q(blocker_id=user_id, blocked_id__in=peers)
            | Q(blocked_id=user_id, blocker_id__in=peers)
        ).values_list("blocker_id", flat=True))
        return [peer_id for peer_id in peers if peer_id not in blocked]

    @database_sync_to_async
    def _can_signal(self, room_id, sender_id, target_id):
        from django.db.models import Q
        from parties.models import PartyRoom
        from social.models import Block, ConversationMember

        try:
            room = PartyRoom.objects.get(pk=room_id, is_open=True)
        except PartyRoom.DoesNotExist:
            return False
        members = ConversationMember.objects.filter(
            conversation=room.conversation,
            user_id__in=(sender_id, target_id),
        ).values_list("user_id", flat=True)
        if set(members) != {sender_id, target_id}:
            return False
        return not Block.objects.filter(
            Q(blocker_id=sender_id, blocked_id=target_id)
            | Q(blocker_id=target_id, blocked_id=sender_id)
        ).exists()


class WatchTogetherConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        user = self.scope["user"]
        if not user.is_authenticated:
            await self.close(code=4401)
            return
        self.session_id = self.scope["url_route"]["kwargs"]["session_id"]
        state = await self._get_state(user, self.session_id)
        if state is None:
            await self.close(code=4403)
            return
        self.group_name = f"watch_{self.session_id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()
        await self.send_json({"type": "state", **state})

    async def disconnect(self, close_code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive_json(self, content):
        if content.get("type") != "playback":
            return
        position = content.get("position")
        is_playing = content.get("is_playing")
        if not isinstance(position, (int, float)) or isinstance(position, bool):
            return
        try:
            position = float(position)
        except (OverflowError, ValueError):
            return
        if (
            not math.isfinite(position)
            or position < 0
            or position > 86_400
            or not isinstance(is_playing, bool)
        ):
            return
        state = await self._save_state(
            self.scope["user"],
            self.session_id,
            position,
            is_playing,
        )
        if state:
            await self.channel_layer.group_send(
                self.group_name,
                {"type": "watch.state", **state},
            )

    async def watch_state(self, event):
        await self.send_json({
            "type": "state",
            "position": event["position"],
            "is_playing": event["is_playing"],
            "updated_by": event["updated_by"],
        })

    @database_sync_to_async
    def _get_state(self, user, session_id):
        from django.db.models import Q
        from parties.models import WatchTogetherSession
        from social.models import ConversationMember

        try:
            session = WatchTogetherSession.objects.filter(
                short__is_published=True,
                short__moderation_status="CLEAR",
                short__creator__is_active=True,
            ).filter(
                Q(short__creator__creator_channel__isnull=True)
                | Q(
                    short__creator__creator_channel__is_active=True,
                    short__creator__creator_channel__user__is_active=True,
                ),
            ).select_related("room", "updated_by").get(pk=session_id)
        except WatchTogetherSession.DoesNotExist:
            return None
        if not ConversationMember.objects.filter(
            conversation=session.room.conversation,
            user=user,
        ).exists():
            return None
        return {
            "position": session.position_seconds,
            "is_playing": session.is_playing,
            "updated_by": session.updated_by.username if session.updated_by else "",
        }

    @database_sync_to_async
    def _save_state(self, user, session_id, position, is_playing):
        from django.db.models import Q
        from parties.models import WatchTogetherSession
        from social.models import ConversationMember

        try:
            session = WatchTogetherSession.objects.filter(
                short__is_published=True,
                short__moderation_status="CLEAR",
                short__creator__is_active=True,
            ).filter(
                Q(short__creator__creator_channel__isnull=True)
                | Q(
                    short__creator__creator_channel__is_active=True,
                    short__creator__creator_channel__user__is_active=True,
                ),
            ).select_related("room").get(pk=session_id)
        except WatchTogetherSession.DoesNotExist:
            return None
        if session.room.host_id != user.pk:
            return None
        if not math.isfinite(position) or position < 0 or position > 86_400:
            return None
        if not isinstance(is_playing, bool):
            return None
        if not ConversationMember.objects.filter(
            conversation=session.room.conversation,
            user=user,
        ).exists():
            return None
        session.position_seconds = position
        session.is_playing = is_playing
        session.updated_by = user
        session.save(update_fields=("position_seconds", "is_playing", "updated_by", "updated_at"))
        return {
            "position": session.position_seconds,
            "is_playing": session.is_playing,
            "updated_by": user.username,
        }