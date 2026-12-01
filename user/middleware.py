from django.shortcuts import redirect
from django.utils.deprecation import MiddlewareMixin

from user.models import User


class AdminConsoleOnlyMiddleware(MiddlewareMixin):
    allowed_user_views = {
        "logout",
        "password_change",
        "password_reset",
        "password_reset_done",
        "password_reset_confirm",
        "password_reset_complete",
    }

    def process_view(self, request, view_func, view_args, view_kwargs):
        is_lfg_moderation_route = (
            request.resolver_match.namespace == "lfg"
            and request.resolver_match.url_name in {"reports", "review_report"}
        )
        if (
            request.user.is_authenticated
            and request.user.role == User.Role.ADMIN
            and request.resolver_match.namespace != "playtrace_admin"
            and request.resolver_match.url_name not in self.allowed_user_views
            and not is_lfg_moderation_route
        ):
            return redirect("playtrace_admin:dashboard")
        return None
