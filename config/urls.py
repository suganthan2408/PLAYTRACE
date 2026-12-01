from django.contrib import admin as django_admin
from django.conf import settings
from django.conf.urls.static import static
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from django.urls import include, path
from django.views.generic import RedirectView

from user.views import VerifiedTokenObtainPairView, VerifiedTokenRefreshView

urlpatterns = [
    path("django-admin/", django_admin.site.urls),
    path("control/", include("admin.urls", namespace="playtrace_admin")),
    path("developer/", include("developer.urls", namespace="developer")),
    path("payments/", include("payments.urls", namespace="payments")),
    path("community/", include("community.urls", namespace="community")),
    path("servers/", RedirectView.as_view(pattern_name="community:discover", permanent=False)),
    path("servers/my-servers/", RedirectView.as_view(pattern_name="community:my_servers", permanent=False)),
    path("engagement/", include("engagement.urls", namespace="engagement")),
    path("events/", include("events.urls", namespace="events")),
    path("lfg/", include("lfg.urls", namespace="lfg")),
    path("parties/", include("parties.urls", namespace="parties")),
    path("shorts/", include("shorts.urls", namespace="shorts")),
    path("social/", include("social.urls", namespace="social")),
    path("streams/", include("streams.urls", namespace="streams")),
    path("", include("user.urls", namespace="user")),
    path("api/token/", VerifiedTokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("api/token/refresh/", VerifiedTokenRefreshView.as_view(), name="token_refresh"),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += staticfiles_urlpatterns()
