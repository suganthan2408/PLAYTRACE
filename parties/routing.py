from django.urls import path

from parties.consumers import PartyRTCConsumer, WatchTogetherConsumer

websocket_urlpatterns = [
    path("ws/parties/<int:room_id>/rtc/", PartyRTCConsumer.as_asgi()),
    path("ws/watch/<int:session_id>/", WatchTogetherConsumer.as_asgi()),
]