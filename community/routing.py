from django.urls import path
from community.consumers import ChannelConsumer

websocket_urlpatterns = [
    path("ws/servers/<int:channel_id>/", ChannelConsumer.as_asgi()),
]
