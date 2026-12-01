from django.db import migrations


QUESTS = (
    {
        "name": "Verify a bug fix today",
        "description": "Help the community by submitting a bug report that is verified as fixed.",
        "activity_type": "bug_verified",
        "target_count": 1,
        "reward_points": 20,
        "cadence": "DAILY",
    },
    {
        "name": "Verify three fixes this week",
        "description": "Contribute three bug reports that are verified as fixed this week.",
        "activity_type": "bug_verified",
        "target_count": 3,
        "reward_points": 75,
        "cadence": "WEEKLY",
    },
)

ACHIEVEMENTS = (
    {
        "name": "First Verified Fix",
        "description": "A bug report you submitted led to a verified fix.",
        "activity_type": "bug_verified",
        "target_count": 1,
        "reward_points": 25,
    },
    {
        "name": "Trusted Tester",
        "description": "Three bug reports you submitted led to verified fixes.",
        "activity_type": "bug_verified",
        "target_count": 3,
        "reward_points": 100,
    },
)


def seed_progression(apps, schema_editor):
    Quest = apps.get_model("engagement", "Quest")
    Achievement = apps.get_model("engagement", "Achievement")
    for fields in QUESTS:
        Quest.objects.get_or_create(name=fields["name"], defaults=fields)
    for fields in ACHIEVEMENTS:
        Achievement.objects.get_or_create(name=fields["name"], defaults=fields)


def remove_progression(apps, schema_editor):
    apps.get_model("engagement", "Quest").objects.filter(
        name__in=[item["name"] for item in QUESTS],
    ).delete()
    apps.get_model("engagement", "Achievement").objects.filter(
        name__in=[item["name"] for item in ACHIEVEMENTS],
    ).delete()


class Migration(migrations.Migration):
    dependencies = [("engagement", "0001_initial")]

    operations = [migrations.RunPython(seed_progression, remove_progression)]
