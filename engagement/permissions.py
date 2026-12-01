from django.db.models import Q

from admin.models import BugReport, Game


def managed_games(user):
    if not user.is_authenticated:
        return Game.objects.none()
    if user.is_staff or getattr(user, "role", "") == "ADMIN":
        return Game.objects.all()
    return Game.objects.filter(
        Q(created_by=user) | Q(bugs__developer=user),
    ).distinct()


def can_manage_game(user, game):
    if not user.is_authenticated:
        return False
    if user.is_staff or getattr(user, "role", "") == "ADMIN":
        return True
    if game.created_by_id == user.pk:
        return True
    return getattr(user, "role", "") == "DEVELOPER" and BugReport.objects.filter(
        game=game, developer=user,
    ).exists()
