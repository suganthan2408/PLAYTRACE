from django.urls import path

from events import views

app_name = "events"

urlpatterns = [
    path("", views.event_discover, name="discover"),
    path("create/", views.event_create, name="create"),
    path("<slug:slug>/edit/", views.event_edit, name="edit"),
    path("<int:event_id>/cancel/", views.event_cancel, name="cancel"),
    path("<int:event_id>/tournament/generate/", views.tournament_generate, name="tournament_generate"),
    path(
        "<int:event_id>/tournament/matches/<int:match_id>/result/",
        views.tournament_record_result,
        name="tournament_result",
    ),
    path(
        "<int:event_id>/tournament/matches/<int:match_id>/schedule/",
        views.tournament_schedule_match,
        name="match_schedule",
    ),
    path("<slug:slug>/", views.event_detail, name="detail"),
    path("<int:event_id>/register/", views.event_register, name="register"),
    path("<int:event_id>/unregister/", views.event_unregister, name="unregister"),
]