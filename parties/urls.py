from django.urls import path

from parties import views

app_name = "parties"

urlpatterns = [
    path("", views.party_discover, name="discover"),
    path("create/", views.party_create, name="create"),
    path("<int:room_id>/", views.party_detail, name="detail"),
    path("<int:room_id>/watch/", views.watch_create, name="watch_create"),
    path("watch/<int:session_id>/", views.watch_session, name="watch"),
    path("<int:room_id>/join/", views.party_join, name="join"),
    path("<int:room_id>/invite/", views.party_invite, name="invite"),
    path("invitations/<int:invitation_id>/respond/", views.party_respond_invitation, name="respond"),
    path("<int:room_id>/leave/", views.party_leave, name="leave"),
    path("<int:room_id>/close/", views.party_close, name="close"),
]