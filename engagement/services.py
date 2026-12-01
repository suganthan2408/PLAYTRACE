from datetime import timedelta

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from engagement.models import (
    Achievement,
    Quest,
    QuestProgress,
    UserAchievement,
    XPEvent,
)


ACTIVITY_POINTS = {
    "bug_verified": 50,
    "fix_approved": 40,
    "event_attended": 10,
    "community_contribution": 5,
}


def quest_period_start(quest, on_date=None):
    on_date = on_date or timezone.localdate()
    if quest.cadence == Quest.Cadence.WEEKLY:
        return on_date - timedelta(days=on_date.weekday())
    return on_date


@transaction.atomic
def record_activity(user, activity_type, idempotency_key):
    if user is None:
        return False
    points = ACTIVITY_POINTS.get(activity_type, 0)
    _, created = XPEvent.objects.get_or_create(
        user=user,
        idempotency_key=idempotency_key,
        defaults={
            "user": user,
            "activity_type": activity_type,
            "points": points,
        },
    )
    if not created:
        return False

    for quest in Quest.objects.filter(is_active=True, activity_type=activity_type):
        period_start = quest_period_start(quest)
        progress, _ = QuestProgress.objects.get_or_create(
            user=user, quest=quest, period_start=period_start,
        )
        if progress.completed_at:
            continue
        progress.progress = min(progress.progress + 1, quest.target_count)
        if progress.progress >= quest.target_count:
            progress.completed_at = timezone.now()
            XPEvent.objects.get_or_create(
                idempotency_key=f"quest:{user.pk}:{quest.pk}:{period_start.isoformat()}",
                defaults={
                    "user": user,
                    "activity_type": "quest_reward",
                    "points": quest.reward_points,
                },
            )
        progress.save(update_fields=("progress", "completed_at"))

    activity_count = XPEvent.objects.filter(
        user=user, activity_type=activity_type,
    ).count()
    for achievement in Achievement.objects.filter(
        is_active=True,
        activity_type=activity_type,
        target_count__lte=activity_count,
    ):
        _, unlocked = UserAchievement.objects.get_or_create(
            user=user, achievement=achievement,
        )
        if unlocked:
            XPEvent.objects.get_or_create(
                idempotency_key=f"achievement:{user.pk}:{achievement.pk}",
                defaults={
                    "user": user,
                    "activity_type": "achievement_reward",
                    "points": achievement.reward_points,
                },
            )
    return True


def user_xp(user):
    return XPEvent.objects.filter(user=user).aggregate(total=Sum("points"))["total"] or 0


def user_level(total_xp):
    return total_xp // 100 + 1
