from django.urls import path
from social.consumers import ConversationConsumer

websocket_urlpatterns = [
    path("ws/messages/<int:conv_id>/", ConversationConsumer.as_asgi()),
]
