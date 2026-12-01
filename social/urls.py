from django.urls import path
from social import views

app_name = "social"

urlpatterns = [
    # Profiles
    path("u/<str:username>/", views.public_profile, name="profile"),
    path("u/<str:username>/follow/", views.toggle_follow, name="toggle_follow"),
    path("u/<str:username>/friend-request/", views.send_friend_request, name="send_friend_request"),
    path("u/<str:username>/remove-friend/", views.remove_friend, name="remove_friend"),
    path("u/<str:username>/block/", views.toggle_block, name="toggle_block"),
    path("u/<str:username>/message/", views.start_dm, name="start_dm"),

    # Friend requests
    path("friends/", views.friends_list, name="friends"),
    path("friends/respond/<int:request_id>/", views.respond_friend_request, name="respond_friend_request"),

    # Following
    path("following/", views.following_list, name="following"),

    # Profile edit
    path("profile/edit/", views.edit_profile, name="edit_profile"),

    # Direct messages
    path("messages/", views.inbox, name="inbox"),
    path("messages/<int:conv_id>/", views.conversation, name="conversation"),
]
