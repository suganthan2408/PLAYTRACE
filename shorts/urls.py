from django.urls import path
from shorts import views

app_name = "shorts"

urlpatterns = [
    path("", views.shorts_feed, name="feed"),
    path("manage/", views.manage_shorts, name="manage"),
    path("upload/", views.upload_short, name="upload"),
    path("<int:short_id>/edit/", views.edit_short, name="edit"),
    path("<int:short_id>/publish/", views.publish_short, name="publish"),
    path(
        "<int:short_id>/retry-processing/",
        views.retry_short_processing,
        name="retry_processing",
    ),
    path("<int:short_id>/unpublish/", views.unpublish_short, name="unpublish"),
    path("<int:short_id>/media/<str:kind>/", views.protected_short_media, name="media"),
    path("<int:short_id>/", views.short_detail, name="detail"),
    path("<int:short_id>/delete/", views.delete_short, name="delete"),
    path("<int:short_id>/report/", views.report_short, name="report"),
    path("<int:short_id>/like/", views.toggle_like, name="like"),
    path("<int:short_id>/comment/", views.add_comment, name="comment"),
]
