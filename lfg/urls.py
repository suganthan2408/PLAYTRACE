from django.urls import path

from lfg import views

app_name = "lfg"

urlpatterns = [
    path("", views.lfg_discover, name="discover"),
    path("reports/", views.report_queue, name="reports"),
    path("reports/<int:report_id>/review/", views.review_report, name="review_report"),
    path("create/", views.lfg_create, name="create"),
    path("<int:listing_id>/edit/", views.lfg_edit, name="edit"),
    path("<int:listing_id>/", views.lfg_detail, name="detail"),
    path("<int:listing_id>/request/", views.request_to_join, name="request"),
    path("<int:listing_id>/requests/<int:request_id>/decide/", views.decide_request, name="decide"),
    path("<int:listing_id>/leave/", views.leave_group, name="leave"),
    path("<int:listing_id>/close/", views.close_listing, name="close"),
    path("<int:listing_id>/report/", views.report_listing, name="report"),
]