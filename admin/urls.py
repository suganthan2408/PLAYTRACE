from django.urls import path

from admin import views

app_name = "playtrace_admin"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("games/", views.game_list, name="game_list"),
    path("games/new/", views.game_create, name="game_create"),
    path("games/<int:game_id>/", views.game_detail, name="game_detail"),
    path("games/<int:game_id>/edit/", views.game_edit, name="game_edit"),
    path("games/<int:game_id>/delete/", views.game_delete, name="game_delete"),
    path("games/<int:game_id>/screenshots/", views.screenshot_upload, name="screenshot_upload"),
    path("screenshots/<int:screenshot_id>/delete/", views.screenshot_delete, name="screenshot_delete"),
    path("payments/", views.payment_transactions, name="payment_transactions"),
    path("users/", views.user_list, name="user_list"),
    path("users/<int:user_id>/", views.user_detail, name="user_detail"),
    path("users/<int:user_id>/edit/", views.user_edit, name="user_edit"),
    path("developers/", views.developer_list, name="developer_list"),
    path("bugs/", views.bug_list, name="bug_list"),
    path("bugs/<int:bug_id>/", views.bug_detail, name="bug_detail"),
    path("bugs/<int:bug_id>/comment/", views.bug_comment, name="bug_comment"),
    path("builds/", views.build_list, name="build_list"),
    path("builds/<int:build_id>/", views.build_detail, name="build_detail"),
    path("releases/", views.release_list, name="release_list"),
    path("releases/new/", views.release_create, name="release_create"),
    path("releases/<int:release_id>/", views.release_edit, name="release_edit"),
    path("audit/", views.audit_log, name="audit_log"),
    path("uploads/<str:kind>/<int:object_id>/", views.protected_upload, name="protected_upload"),
    path("creator-channels/", views.creator_channels, name="creator_channels"),
    path("creator-channels/<int:channel_id>/status/", views.creator_channel_status, name="creator_channel_status"),
    path("community-moderation/", views.community_moderation, name="community_moderation"),
    path("community-moderation/<int:report_id>/review/", views.community_moderation_review, name="community_moderation_review"),
]
