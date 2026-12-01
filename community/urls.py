from django.urls import path
from community import views

app_name = "community"

urlpatterns = [
    path("", views.server_discover, name="discover"),
    path("my-servers/", views.my_servers, name="my_servers"),
    path("channels/", views.channel_discover, name="channels"),
    path("create/", views.server_create, name="create"),
    path("invite/<str:code>/", views.join_by_invite, name="invite"),
    path("<slug:slug>/edit/", views.server_edit, name="server_edit"),
    path("<slug:slug>/invites/", views.server_invites, name="server_invites"),
    path("<slug:slug>/invites/create/", views.server_invite_create, name="server_invite_create"),
    path(
        "<slug:slug>/invites/<int:invite_id>/revoke/",
        views.server_invite_revoke,
        name="server_invite_revoke",
    ),
    path("<slug:slug>/channels/create/", views.channel_create, name="channel_create"),
    path("<slug:slug>/channels/<int:channel_id>/edit/", views.channel_edit, name="channel_edit"),
    path("<slug:slug>/channels/<int:channel_id>/delete/", views.channel_delete, name="channel_delete"),
    path(
        "<slug:slug>/channels/<int:channel_id>/permissions/",
        views.channel_permissions,
        name="channel_permissions",
    ),
    path("<slug:slug>/moderation/", views.moderation_queue, name="moderation_queue"),
    path(
        "<slug:slug>/moderation/members/<int:user_id>/",
        views.moderate_member,
        name="moderate_member",
    ),
    path(
        "<slug:slug>/moderation/reports/<int:report_id>/",
        views.update_report,
        name="update_report",
    ),
    path("<slug:slug>/audit/", views.server_audit_log, name="audit_log"),
    path("<slug:slug>/roles/", views.server_roles, name="server_roles"),
    path("<slug:slug>/roles/create/", views.role_create, name="role_create"),
    path("<slug:slug>/roles/<int:role_id>/edit/", views.role_edit, name="role_edit"),
    path("<slug:slug>/roles/<int:role_id>/delete/", views.role_delete, name="role_delete"),
    path(
        "<slug:slug>/members/<int:user_id>/role/",
        views.role_assign,
        name="role_assign",
    ),
    path("<slug:slug>/", views.server_home, name="server"),
    path("<slug:slug>/join/", views.join_server, name="join"),
    path("<slug:slug>/leave/", views.leave_server, name="leave"),
    path("<slug:slug>/channels/<int:channel_id>/", views.channel_view, name="channel"),
    path("messages/<int:message_id>/delete/", views.delete_message, name="delete_message"),
    path("messages/<int:message_id>/react/", views.react_message, name="react_message"),
    path("messages/<int:message_id>/report/", views.report_message, name="report_message"),
]
