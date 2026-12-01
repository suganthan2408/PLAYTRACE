from django.urls import path

from streams.consumers import StreamChatConsumer

websocket_urlpatterns = [
    path("ws/streams/<int:session_id>/chat/", StreamChatConsumer.as_asgi()),
]
