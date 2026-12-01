from django.urls import path

from developer import views

app_name = "developer"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("bugs/<int:bug_id>/", views.bug_detail, name="bug_detail"),
]
