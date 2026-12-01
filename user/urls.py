from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from user import views

app_name = "user"

urlpatterns = [
    # Public discovery and game catalog
    path("", views.discover, name="discover"),
    path("store/", views.store, name="store"),
    path("patch-notes/", views.patch_notes, name="patch_notes"),
    path("games/<slug:slug>/", views.game_detail, name="game_detail"),

    # Auth
    path("register/", views.register, name="register"),
    path("login/", views.RoleLoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),

    # Password change (requires login)
    path("password/", views.RolePasswordChangeView.as_view(), name="password_change"),

    # Password reset flow (no login required)
    path(
        "password-reset/",
        auth_views.PasswordResetView.as_view(
            template_name="user/password_reset.html",
            email_template_name="user/password_reset_email.txt",
            success_url=reverse_lazy("user:password_reset_done"),
        ),
        name="password_reset",
    ),
    path(
        "password-reset/done/",
        auth_views.PasswordResetDoneView.as_view(template_name="user/password_reset_done.html"),
        name="password_reset_done",
    ),
    path(
        "password-reset/confirm/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(
            template_name="user/password_reset_confirm.html",
            success_url=reverse_lazy("user:password_reset_complete"),
        ),
        name="password_reset_confirm",
    ),
    path(
        "password-reset/complete/",
        auth_views.PasswordResetCompleteView.as_view(template_name="user/password_reset_complete.html"),
        name="password_reset_complete",
    ),
    path("email/verify/<uidb64>/<token>/", views.verify_email, name="verify_email"),
    path("email/resend/", views.resend_email_verification, name="resend_email_verification"),

    # Keep old player dashboard links working; the player overview now lives in the profile.
    path("dashboard/", views.dashboard, name="dashboard"),
    path("profile/edit/", views.profile_edit, name="profile_edit"),
    path("profile/", views.profile, name="profile"),

    # Library, wishlist, history
    path("games/<slug:slug>/acquire/", views.acquire_game, name="acquire_game"),
    path("library/", views.library, name="library"),
    path("wishlist/", views.wishlist, name="wishlist"),
    path("games/<slug:slug>/wishlist/", views.toggle_wishlist, name="toggle_wishlist"),
    path("history/", views.access_history, name="access_history"),

    # Bug reports
    path("games/<slug:slug>/report/", views.report_bug, name="report_bug"),
    path("bugs/new/", views.report_bug, name="report_bug_any"),
    path("bugs/", views.my_bugs, name="my_bugs"),
    path("bugs/<int:bug_id>/", views.bug_detail, name="bug_detail"),
    path("bugs/<int:bug_id>/comment/", views.bug_comment, name="bug_comment"),

    # Notifications
    path("notifications/", views.notifications, name="notifications"),
    path("notifications/<int:notification_id>/read/", views.mark_notification_read, name="mark_notification_read"),
    path("notifications/read-all/", views.mark_all_notifications_read, name="mark_all_notifications_read"),

    # REST API
    path("api/register/", views.RegisterAPI.as_view(), name="api_register"),
    path("api/games/", views.PublishedGamesAPI.as_view(), name="api_games"),
    path("api/bugs/", views.MyBugsAPI.as_view(), name="api_bugs"),
]
