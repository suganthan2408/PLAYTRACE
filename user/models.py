from django.db import models

# Create your models here.
from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    class Role(models.TextChoices):
        USER = "USER", "Player"
        ADMIN = "ADMIN", "Administrator"
        DEVELOPER = "DEVELOPER", "Developer"

    role = models.CharField(max_length=12, choices=Role.choices, default=Role.USER)
    bio = models.TextField(blank=True, max_length=500)
    email_verified_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.get_full_name() or self.username
