from django.urls import path

from engagement import views

app_name = "engagement"

urlpatterns = [
    path("assistant/", views.ai_assistant, name="ai_assistant"),
    path("progress/", views.progress, name="progress"),
    path("leaderboard/", views.leaderboard, name="leaderboard"),
    path("playtests/", views.playtest_list, name="playtests"),
    path("playtests/create/", views.playtest_create, name="playtest_create"),
    path("playtests/<int:campaign_id>/", views.playtest_detail, name="playtest_detail"),
    path("playtests/<int:campaign_id>/edit/", views.playtest_edit, name="playtest_edit"),
    path("playtests/<int:campaign_id>/apply/", views.playtest_apply, name="playtest_apply"),
    path(
        "playtests/<int:campaign_id>/applications/<int:application_id>/",
        views.playtest_review,
        name="playtest_review",
    ),
    path(
        "playtests/<int:campaign_id>/build/",
        views.playtest_build_download,
        name="playtest_build_download",
    ),
    path("games/<slug:game_slug>/roadmap/", views.roadmap, name="roadmap"),
    path("roadmap/<int:item_id>/vote/", views.roadmap_vote, name="roadmap_vote"),
    path(
        "roadmap/<int:item_id>/status/",
        views.roadmap_update_status,
        name="roadmap_update_status",
    ),
    path("games/<slug:game_slug>/health/", views.game_health, name="game_health"),
    path(
        "games/<slug:game_slug>/compatibility/",
        views.compatibility_submit,
        name="compatibility_submit",
    ),
    path("incidents/<int:incident_id>/status/", views.incident_update, name="incident_update"),
]
