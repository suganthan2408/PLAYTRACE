from django.db import migrations
from django.utils import timezone


def seed_demo_games(apps, schema_editor):
    Game = apps.get_model("playtrace_admin", "Game")
    Release = apps.get_model("playtrace_admin", "Release")
    PatchNote = apps.get_model("playtrace_admin", "PatchNote")

    demo_games = [
        {
            "title": "Neon Drift",
            "slug": "neon-drift",
            "description": "A synthwave arcade racer where every corner becomes a weapon and every boost chain matters.",
            "genre": "RACING",
            "version": "1.0.0",
            "system_requirements": "Windows 10+, GTX 1060, 16 GB RAM, SSD recommended.",
            "access_type": "DEMO",
        },
        {
            "title": "Echoes of the Wild",
            "slug": "echoes-of-the-wild",
            "description": "Explore an ancient forest, gather surviving lore, and decide which mysteries are worth saving.",
            "genre": "ADVENTURE",
            "version": "1.0.0",
            "system_requirements": "Windows 10+, GTX 970, 8 GB RAM.",
            "access_type": "DEMO",
        },
        {
            "title": "Frostbound Tactics",
            "slug": "frostbound-tactics",
            "description": "Lead a small squad through hostile snowfields and turn every tactical decision into survival.",
            "genre": "RPG",
            "version": "1.0.0",
            "system_requirements": "Windows 10+, GTX 1080, 16 GB RAM.",
            "access_type": "DEMO",
        },
        {
            "title": "Skyforge Arena",
            "slug": "skyforge-arena",
            "description": "Battle airborne rivals in a floating tournament ring and master high-risk aerial combos.",
            "genre": "ACTION",
            "version": "1.0.0",
            "system_requirements": "Windows 11+, RTX 2060, 16 GB RAM.",
            "access_type": "DEMO",
        },
    ]

    for payload in demo_games:
        game, created = Game.objects.get_or_create(
            slug=payload["slug"],
            defaults={
                "title": payload["title"],
                "description": payload["description"],
                "genre": payload["genre"],
                "version": payload["version"],
                "system_requirements": payload["system_requirements"],
                "access_type": payload["access_type"],
                "is_published": True,
                "is_archived": False,
            },
        )

        if not created:
            Game.objects.filter(pk=game.pk).update(
                title=payload["title"],
                description=payload["description"],
                genre=payload["genre"],
                version=payload["version"],
                system_requirements=payload["system_requirements"],
                access_type=payload["access_type"],
                is_published=True,
                is_archived=False,
            )
            game.refresh_from_db()

        release, _ = Release.objects.get_or_create(
            game=game,
            version=payload["version"],
            defaults={"status": "PUBLISHED", "published_at": timezone.now()},
        )
        if release.status != "PUBLISHED":
            release.status = "PUBLISHED"
            release.published_at = release.published_at or timezone.now()
            release.save(update_fields=["status", "published_at"])

        PatchNote.objects.get_or_create(
            release=release,
            title=f"{game.title} demo launch",
            defaults={
                "content": f"{game.title} is available in the demo storefront with a playable first build, quick-start controls, and an early feature preview.",
                "is_published": True,
                "published_at": release.published_at or timezone.now(),
            },
        )


def remove_demo_games(apps, schema_editor):
    Game = apps.get_model("playtrace_admin", "Game")
    Game.objects.filter(slug__in=[
        "neon-drift",
        "echoes-of-the-wild",
        "frostbound-tactics",
        "skyforge-arena",
    ]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("playtrace_admin", "0004_bugreport_affected_version_bugreport_bug_type_and_more"),
    ]

    operations = [
        migrations.RunPython(seed_demo_games, remove_demo_games),
    ]
