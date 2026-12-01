from social.models import UserProfile


class PresenceMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            profile = UserProfile.objects.filter(user_id=user.pk).first()
            if profile:
                profile.mark_online()
        return self.get_response(request)
