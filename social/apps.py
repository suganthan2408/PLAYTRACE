from django.apps import AppConfig


class SocialConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "social"

    def ready(self):
        # Auto-create UserProfile when a new User is created
        from django.db.models.signals import post_save
        from django.conf import settings

        def create_profile(sender, instance, created, **kwargs):
            if created:
                from social.models import UserProfile
                UserProfile.objects.get_or_create(user=instance)

        post_save.connect(create_profile, sender=settings.AUTH_USER_MODEL)
