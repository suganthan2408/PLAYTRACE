from django.urls import path
from streams import views

app_name = "streams"

urlpatterns = [
    path("", views.live_discover, name="discover"),
    path("stream/<int:session_id>/", views.stream_detail, name="stream_detail"),
    path("stream/<int:session_id>/go-live/", views.go_live, name="go_live"),
    path("stream/<int:session_id>/status/", views.check_native_stream_status, name="check_status"),
    path("stream/<int:session_id>/end/", views.end_stream, name="end_stream"),
    path("stream/<int:session_id>/chat/", views.stream_chat_send, name="chat_send"),
    path("stream/<int:session_id>/react/", views.stream_react, name="react"),
    path("stream/<int:session_id>/co-stream/invite/", views.co_stream_invite, name="co_stream_invite"),
    path("co-stream/invitations/", views.co_stream_inbox, name="co_stream_inbox"),
    path(
        "co-stream/invitations/<int:invitation_id>/respond/",
        views.co_stream_respond,
        name="co_stream_respond",
    ),
    path(
        "co-stream/sources/<int:source_id>/",
        views.co_stream_source_detail,
        name="co_stream_source",
    ),
    path(
        "co-stream/sources/<int:source_id>/revoke/",
        views.revoke_co_stream_source,
        name="revoke_co_stream_source",
    ),
    path(
        "co-stream/sources/<int:source_id>/retry/",
        views.retry_co_stream_source,
        name="retry_co_stream_source",
    ),
    path("channel/", views.my_channel, name="my_channel"),
    path("channel/create/", views.create_channel, name="create_channel"),
    path("channel/<int:channel_id>/edit/", views.edit_channel, name="edit_channel"),
    path("channel/<int:channel_id>/collaborators/", views.manage_collaborators, name="manage_collaborators"),
    path(
        "channel/<int:channel_id>/collaborators/<int:user_id>/remove/",
        views.remove_collaborator,
        name="remove_collaborator",
    ),
    path("channel/schedule/", views.schedule_stream, name="schedule_stream"),
    path("stream/<int:session_id>/edit/", views.edit_scheduled_stream, name="edit_scheduled_stream"),
    path("stream/<int:session_id>/cancel/", views.cancel_scheduled_stream, name="cancel_scheduled_stream"),
    path("c/<slug:slug>/", views.creator_channel, name="creator_channel"),
]
