import re
import smtplib
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from admin.models import (
    AuditLog,
    BugActivity,
    BugComment,
    BugReport,
    Game,
    GameOwnership,
    Notification,
    PatchNote,
    Release,
    WishlistItem,
)
from events.models import GameEvent
from shorts.models import Short
from streams.models import CreatorChannel, LiveSession
from user.models import User


class UserWorkflowTests(TestCase):
    def setUp(self):
        self.player = User.objects.create_user(
            username="player1", password="Strong-pass-123", email="player@example.test",
        )
        self.other = User.objects.create_user(username="player2", password="Strong-pass-123")
        self.developer = User.objects.create_user(
            username="dev1", password="Strong-pass-123", role=User.Role.DEVELOPER,
        )
        self.game = Game.objects.create(
            title="Test Game", slug="test-game", description="A game for workflow tests.",
            is_published=True,
        )
        self.player.email_verified_at = timezone.now()
        self.player.save(update_fields=("email_verified_at",))

    def test_registration_creates_player_and_ignores_submitted_role(self):
        response = self.client.post(reverse("user:register"), {
            "username": "newplayer",
            "email": "new@example.test",
            "password1": "Strong-pass-456",
            "password2": "Strong-pass-456",
            "role": User.Role.ADMIN,
        })
        self.assertRedirects(response, reverse("user:login"))
        self.assertEqual(User.objects.get(username="newplayer").role, User.Role.USER)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_registration_sends_verification_link_and_verifies_new_account(self):
        response = self.client.post(reverse("user:register"), {
            "username": "email-player",
            "email": "email-player@example.test",
            "password1": "Strong-pass-456",
            "password2": "Strong-pass-456",
        })
        self.assertRedirects(response, reverse("user:login"))
        account = User.objects.get(username="email-player")
        self.assertEqual(account.role, User.Role.USER)
        self.assertIsNone(account.email_verified_at)
        self.assertEqual(len(mail.outbox), 1)
        path_match = re.search(
            r"http://testserver(?P<path>/email/verify/[\w-]+/[\w-]+/)",
            mail.outbox[0].body,
        )
        self.assertIsNotNone(path_match)
        verify_path = path_match.group("path")
        verify_response = self.client.get(verify_path)
        self.assertEqual(verify_response.status_code, 302)
        account.refresh_from_db()
        self.assertIsNotNone(account.email_verified_at)
        self.assertEqual(self.client.get(verify_path).status_code, 400)
        login_response = self.client.post(reverse("user:login"), {
            "username": "email-player",
            "password": "Strong-pass-456",
        })
        self.assertEqual(login_response.status_code, 302)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_unverified_registration_cannot_sign_in_and_can_resend_verification(self):
        registration = self.client.post(reverse("user:register"), {
            "username": "pending-player",
            "email": "pending@example.test",
            "password1": "Strong-pass-456",
            "password2": "Strong-pass-456",
        })
        self.assertRedirects(registration, reverse("user:login"))
        login_response = self.client.post(reverse("user:login"), {
            "username": "pending-player",
            "password": "Strong-pass-456",
        })
        self.assertEqual(login_response.status_code, 200)
        self.assertContains(login_response, "Verify your email address")

        resend_response = self.client.post(
            reverse("user:resend_email_verification"),
            {"email": "pending@example.test"},
        )
        self.assertRedirects(resend_response, reverse("user:login"))
        self.assertEqual(len(mail.outbox), 2)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_expired_email_verification_link_is_rejected(self):
        with override_settings(PASSWORD_RESET_TIMEOUT=-1):
            self.client.post(reverse("user:register"), {
                "username": "expired-player",
                "email": "expired@example.test",
                "password1": "Strong-pass-456",
                "password2": "Strong-pass-456",
            })
            account = User.objects.get(username="expired-player")
            verify_path = re.search(
                r"http://testserver(?P<path>/email/verify/[\w-]+/[\w-]+/)",
                mail.outbox[0].body,
            ).group("path")
            response = self.client.get(verify_path)
        self.assertEqual(response.status_code, 400)
        account.refresh_from_db()
        self.assertIsNone(account.email_verified_at)

    @patch("user.views.send_mail", side_effect=smtplib.SMTPException("SMTP unavailable"))
    def test_registration_email_failure_is_reported_and_account_stays_unverified(
        self,
        send_mail_mock,
    ):
        response = self.client.post(reverse("user:register"), {
            "username": "mail-failure-player",
            "email": "mail-failure@example.test",
            "password1": "Strong-pass-456",
            "password2": "Strong-pass-456",
        })
        account = User.objects.get(username="mail-failure-player")
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse("user:login"))
        self.assertEqual(account.role, User.Role.USER)
        self.assertIsNone(account.email_verified_at)
        self.assertTrue(send_mail_mock.called)
        login_response = self.client.post(reverse("user:login"), {
            "username": "mail-failure-player",
            "password": "Strong-pass-456",
        })
        self.assertEqual(login_response.status_code, 200)
        self.assertContains(login_response, "Verify your email address")

    def test_jwt_token_refresh_requires_verified_account(self):
        token_response = self.client.post(reverse("token_obtain_pair"), {
            "username": self.player.username,
            "password": "Strong-pass-123",
        })
        self.assertEqual(token_response.status_code, 200)
        self.player.email_verified_at = None
        self.player.save(update_fields=("email_verified_at",))
        refresh_response = self.client.post(reverse("token_refresh"), {
            "refresh": token_response.json()["refresh"],
        })
        self.assertEqual(refresh_response.status_code, 400)

    def test_password_reset_token_changes_password_and_allows_login(self):
        response = self.client.post(
            reverse("user:password_reset"),
            {"email": self.player.email},
        )
        self.assertRedirects(response, reverse("user:password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        reset_match = re.search(
            r"http://testserver(?P<path>/password-reset/confirm/[\w-]+/[\w-]+/)",
            mail.outbox[0].body,
        )
        self.assertIsNotNone(reset_match)
        reset_path = reset_match.group("path")
        reset_token = reset_path.rstrip("/").rsplit("/", 1)[-1]
        self.assertTrue(default_token_generator.check_token(self.player, reset_token))
        self.assertTrue(default_token_generator.check_token(
            User.objects.get(pk=self.player.pk),
            reset_token,
        ))
        reset_form = self.client.get(reset_path)
        clean_path = reset_form.headers["Location"]
        self.assertRedirects(reset_form, clean_path)
        reset_response = self.client.post(clean_path, {
            "new_password1": "New-Strong-Pass-9876!",
            "new_password2": "New-Strong-Pass-9876!",
        })
        self.assertEqual(reset_response.status_code, 302)
        self.assertTrue(self.client.login(
            username=self.player.username,
            password="New-Strong-Pass-9876!",
        ))

    def test_login_redirects_to_role_dashboard(self):
        admin = User.objects.create_user(
            username="admin1", password="Strong-pass-123", role=User.Role.ADMIN,
        )
        response = self.client.post(reverse("user:login"), {
            "username": admin.username, "password": "Strong-pass-123",
        })
        self.assertRedirects(response, reverse("playtrace_admin:dashboard"))

    def test_developer_login_redirects_to_developer_dashboard(self):
        response = self.client.post(reverse("user:login"), {
            "username": self.developer.username, "password": "Strong-pass-123",
        })
        self.assertRedirects(response, reverse("developer:dashboard"))

    def test_player_login_redirects_to_user_dashboard(self):
        response = self.client.post(reverse("user:login"), {
            "username": self.player.username, "password": "Strong-pass-123",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("user:dashboard"))

    def test_admin_login_ignores_player_page_next_redirect(self):
        admin = User.objects.create_user(
            username="admin-next", password="Strong-pass-123", role=User.Role.ADMIN,
        )
        response = self.client.post(
            f"{reverse('user:login')}?next={reverse('user:profile')}",
            {"username": admin.username, "password": "Strong-pass-123"},
        )
        self.assertRedirects(response, reverse("playtrace_admin:dashboard"))

    def test_player_login_ignores_next_in_favor_of_role_dashboard(self):
        response = self.client.post(reverse("user:login"), {
            "username": self.player.username,
            "password": "Strong-pass-123",
            "next": reverse("community:my_servers"),
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("user:dashboard"))

    def test_admin_logout_clears_session_and_returns_to_public_site(self):
        admin = User.objects.create_user(
            username="logout-admin", password="Strong-pass-123", role=User.Role.ADMIN,
        )
        self.client.force_login(admin)
        response = self.client.post(reverse("user:logout"))
        self.assertRedirects(response, reverse("user:store"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_published_store_hides_unpublished_game(self):
        Game.objects.create(title="Hidden", slug="hidden", description="Draft")
        response = self.client.get(reverse("user:store"))
        self.assertContains(response, "Test Game")
        self.assertNotContains(response, "Hidden")

    def test_discover_and_store_are_separate_pages(self):
        discover = self.client.get(reverse("user:discover"))
        store = self.client.get(reverse("user:store"))
        events = self.client.get(reverse("events:discover"))
        self.assertEqual(reverse("user:discover"), "/")
        self.assertEqual(reverse("user:store"), "/store/")
        self.assertContains(discover, "Discover your next")
        self.assertContains(discover, "The latest")
        self.assertContains(discover, "user/js/site-enhancements.js")
        self.assertContains(discover, reverse("user:patch_notes"))
        self.assertNotContains(discover, "Join playtests and share useful feedback.")
        self.assertContains(discover, 'data-theme-toggle')
        recent_game = Game.objects.create(
            title="Recently Added", slug="recently-added",
            description="A fresh game to explore.", is_published=True,
        )
        discover = self.client.get(reverse("user:discover"))
        self.assertContains(discover, "More worlds to")
        self.assertContains(discover, recent_game.title)
        self.assertContains(discover, reverse("user:game_detail", args=[recent_game.slug]))
        self.assertIn(recent_game, discover.context["featured_games"])
        self.assertFalse(
            set(discover.context["featured_games"]).intersection(discover.context["recent_games"]),
        )
        self.assertContains(discover, "There’s more to play together.")
        self.assertContains(discover, "Find it. Play it. Make it better.")
        self.assertContains(discover, "Come for the games. Stay for the people.")
        self.assertContains(discover, "EVENTS & TOURNAMENTS")
        self.assertContains(discover, "CREATOR CLIPS")
        self.assertContains(discover, reverse("community:discover"))
        self.assertContains(discover, reverse("events:discover"))
        self.assertContains(discover, reverse("shorts:feed"))
        self.assertContains(discover, reverse("streams:create_channel"))
        self.assertContains(discover, reverse("engagement:leaderboard"))
        self.assertNotContains(discover, "Search titles and descriptions")
        self.assertContains(store, "Search titles and descriptions")
        self.assertContains(store, 'href="/store/"')
        self.assertContains(store, "Test Game")
        self.assertNotContains(store, "Discover your next")
        for response in (discover, store, events):
            self.assertContains(response, ">Communities</a>")
            self.assertContains(response, 'href="/store/"')

    def test_discover_shows_live_streams_upcoming_events_and_published_shorts(self):
        channel = CreatorChannel.objects.create(
            user=self.player,
            name="Player channel",
            slug="player-channel",
        )
        LiveSession.objects.create(
            creator=self.player,
            channel=channel,
            title="Live from the arena",
            provider=LiveSession.Provider.EXTERNAL,
            stream_url="https://example.test/live",
            status=LiveSession.Status.LIVE,
        )
        event = GameEvent.objects.create(
            title="Weekend tournament",
            slug="weekend-tournament",
            description="A friendly tournament.",
            kind=GameEvent.Kind.TOURNAMENT,
            organizer=self.player,
            starts_at=timezone.now() + timedelta(days=2),
        )
        Short.objects.create(
            creator=self.player,
            title="Clean final round",
            video="shorts/clean-final-round.mp4",
            is_published=True,
        )
        Short.objects.create(
            creator=self.player,
            title="Private creator draft",
            video="shorts/private-creator-draft.mp4",
            is_published=False,
        )

        response = self.client.get(reverse("user:discover"))

        self.assertContains(response, "Live from the arena")
        self.assertContains(response, "Weekend tournament")
        self.assertContains(response, reverse("events:detail", args=[event.slug]))
        self.assertContains(response, "Clean final round")
        self.assertNotContains(response, "Private creator draft")

    def test_player_navigation_has_requested_group_destinations(self):
        self.client.force_login(self.player)
        response = self.client.get(reverse("user:store"))
        for label in (
            "Play",
            "Store",
            "My Games",
            "Tournaments",
            "Leaderboard",
            "My PlayTrace",
            "Profile",
            "Friends",
            "Messages",
            "Bug Reports",
            "Notifications",
            "Wishlist",
            "Access History",
            "Communities",
            "Servers",
            "Channels",
            "Discover Communities",
            "Live Streams",
            "Shorts",
            "Events",
            "Find a Team",
            "Parties",
        ):
            self.assertContains(response, label)
        self.assertNotContains(response, "Game Store")
        main_navigation = re.search(
            r'<nav[^>]+aria-label="Main navigation"[^>]*>(.*?)</nav>',
            response.content.decode(),
            re.DOTALL,
        )
        self.assertIsNotNone(main_navigation)
        self.assertEqual(main_navigation.group(1).count('href="/store/"'), 1)
        self.assertEqual(response.content.count(b'href="/servers/"'), 1)
        self.assertContains(response, 'href="/servers/my-servers/"')
        self.assertNotContains(response, ">Playtests</a>")
        self.assertNotContains(response, ">Progress</a>")
        self.assertNotContains(response, ">Achievements</a>")
        self.assertNotContains(response, ">AI Companion</a>")
        self.assertNotContains(response, ">Creator Studio</a>")
        self.assertContains(response, ">Become a Creator</a>")
        self.assertEqual(self.client.get(reverse("engagement:playtests")).status_code, 200)
        self.assertEqual(self.client.get(reverse("engagement:progress")).status_code, 200)
        self.assertEqual(self.client.get(reverse("engagement:ai_assistant")).status_code, 200)
        self.assertEqual(self.client.get(reverse("community:my_servers")).status_code, 200)
        profile = self.client.get(reverse("user:profile"))
        self.assertContains(profile, "AI Companion")
        self.assertContains(profile, "PLAYER PROGRESS")

    def test_store_search_genre_sort_and_pagination_use_published_records(self):
        self.game.genre = Game.Genre.ACTION
        self.game.save(update_fields=("genre",))
        Game.objects.create(
            title="Adventure", slug="adventure", genre=Game.Genre.ADVENTURE,
            description="A real catalog entry", is_published=True,
        )
        response = self.client.get(reverse("user:store"), {"genre": Game.Genre.ACTION})
        action_games = list(response.context["games"].object_list)
        self.assertIn(self.game, action_games)
        self.assertTrue(all(game.genre == Game.Genre.ACTION for game in action_games))
        self.assertNotIn("adventure", [game.slug for game in action_games])
        response = self.client.get(reverse("user:store"), {"q": "real", "sort": "title"})
        self.assertEqual([game.slug for game in response.context["games"].object_list], ["adventure"])
        response = self.client.get(reverse("user:store"), {"sort": "unexpected"})
        self.assertEqual(response.context["selected_sort"], "newest")
        self.assertEqual(
            response.context["games"].paginator.count,
            Game.objects.published().count(),
        )

    def test_store_and_library_genre_filters_are_unique_with_repeated_game_genres(self):
        self.game.genre = Game.Genre.RPG
        self.game.save(update_fields=("genre",))
        other_games = [
            Game.objects.create(
                title=f"RPG Catalog {index}",
                slug=f"rpg-catalog-{index}",
                description="Another published RPG.",
                genre=Game.Genre.RPG,
                is_published=True,
            )
            for index in range(2)
        ]

        store = self.client.get(reverse("user:store"))
        store_genres = [value for value, _ in store.context["genres"]]
        self.assertEqual(len(store_genres), len(set(store_genres)))
        self.assertEqual(store_genres.count(Game.Genre.RPG), 1)
        self.assertEqual(
            store.content.decode().count('option value="RPG"'),
            1,
        )

        for game in [self.game, *other_games]:
            GameOwnership.objects.create(user=self.player, game=game)
        self.client.force_login(self.player)
        library = self.client.get(reverse("user:library"))
        library_genres = [value for value, _ in library.context["genres"]]
        self.assertEqual(len(library_genres), len(set(library_genres)))
        self.assertEqual(library_genres.count(Game.Genre.RPG), 1)
        self.assertEqual(
            library.content.decode().count('option value="RPG"'),
            1,
        )

    def test_discover_has_real_featured_game_and_empty_state_without_games(self):
        Game.objects.exclude(pk=self.game.pk).update(is_published=False)
        response = self.client.get(reverse("user:discover"))
        self.assertEqual(response.context["featured"], self.game)
        self.assertEqual(response.context["featured_games"], [self.game])
        self.assertNotContains(response, "data-pt-home-next")
        Game.objects.filter(is_published=True).update(is_published=False)
        response = self.client.get(reverse("user:discover"))
        self.assertIsNone(response.context["featured"])
        self.assertEqual(response.context["featured_games"], [])
        self.assertContains(response, "New games will appear here as soon as creators publish them.")

    def test_discover_shows_multiple_featured_games_in_slideshow(self):
        Game.objects.exclude(pk=self.game.pk).update(is_published=False)
        games = [
            Game.objects.create(
                title=f"Spotlight {number}",
                slug=f"spotlight-{number}",
                description="A featured game.",
                is_published=True,
            )
            for number in range(5)
        ]

        response = self.client.get(reverse("user:discover"))

        self.assertEqual(len(response.context["featured_games"]), 4)
        self.assertEqual(len(response.context["slideshow_games"]), 6)
        self.assertContains(response, 'aria-label="Featured games"')
        self.assertContains(response, 'data-theme-toggle')
        self.assertContains(response, "user/js/site-enhancements.js")
        self.assertContains(response, "data-pt-home-next")
        self.assertContains(response, "data-pt-home-previous")
        self.assertContains(response, "data-pt-home-slide", count=6)
        self.assertContains(response, "data-pt-home-to=", count=6)
        self.assertContains(response, "user/css/home.css")
        self.assertContains(response, "user/js/home.js")
        self.assertContains(response, "Become a creator")
        for game in games:
            self.assertContains(response, game.title)

    def test_discover_shows_only_published_game_updates(self):
        release = Release.objects.create(
            game=self.game,
            version="1.1",
            status=Release.Status.PUBLISHED,
            created_by=self.developer,
            published_by=self.developer,
            published_at=timezone.now(),
        )
        published_note = PatchNote.objects.create(
            release=release,
            title="New arena update",
            content="Added a new arena and fixed matchmaking.",
            is_published=True,
            published_at=timezone.now(),
        )
        PatchNote.objects.create(
            release=release,
            title="Internal draft update",
            content="This note is not public.",
            is_published=False,
        )

        response = self.client.get(reverse("user:discover"))

        self.assertIn(published_note, response.context["latest_updates"])
        self.assertContains(response, "New arena update")
        self.assertNotContains(response, "Internal draft update")

    def test_seeded_demo_games_use_local_cover_art(self):
        neon_drift = Game.objects.get(slug="neon-drift")

        store = self.client.get(reverse("user:store"))
        art_url = "/static/user/images/game-covers/neon-drift.jpg"
        self.assertContains(store, f'src="{art_url}"')
        self.assertContains(store, 'alt="Original cover artwork for Neon Drift"')

        detail = self.client.get(reverse("user:game_detail", args=(neon_drift.slug,)))
        self.assertContains(detail, f'src="{art_url}"')

    def test_games_without_uploaded_covers_use_distinct_local_artwork(self):
        games = [
            Game.objects.create(
                title="Bike Race",
                slug="bike-race",
                description="Race across rugged trails.",
                is_published=True,
            ),
            Game.objects.create(
                title="Free Fire",
                slug="free-fire",
                description="Survive the last stand.",
                is_published=True,
            ),
        ]

        response = self.client.get(reverse("user:store"))

        for game in games:
            self.assertContains(
                response,
                f'/static/user/images/game-covers/{game.slug}.jpg',
            )
            self.assertContains(response, f'alt="Original cover artwork for {game.title}"')

    def test_store_catalog_uses_published_titles(self):
        Game.objects.create(title="Newer Title", slug="newer-title", is_published=True)
        Game.objects.create(title="Draft only", slug="draft-only", description="Hidden")
        response = self.client.get(reverse("user:store"))
        self.assertContains(response, "Explore the games")
        self.assertContains(response, "Newer Title")
        self.assertContains(response, self.game.title)
        self.assertNotContains(response, "Draft only")

    def test_store_paginates_catalog(self):
        for index in range(10):
            Game.objects.create(
                title=f"Catalog Game {index}",
                slug=f"catalog-game-{index}",
                description="Published for paging.",
                is_published=True,
            )
        response = self.client.get(reverse("user:store"))
        published_game_count = Game.objects.published().count()
        self.assertEqual(response.context["games"].paginator.count, published_game_count)
        self.assertEqual(len(response.context["games"].object_list), 9)
        self.assertTrue(response.context["games"].has_next())
        second_page = self.client.get(reverse("user:store"), {"page": 2})
        self.assertEqual(
            len(second_page.context["games"].object_list),
            published_game_count - 9,
        )

    def test_profile_includes_player_overview_scoped_to_current_user(self):
        own = BugReport.objects.create(
            game=self.game, reporter=self.player, title="Own report",
            description="Description", reproduction_steps="Steps",
            status=BugReport.Status.IN_PROGRESS,
        )
        BugReport.objects.create(
            game=self.game, reporter=self.other, title="Other report",
            description="Description", reproduction_steps="Steps",
        )
        GameOwnership.objects.create(user=self.player, game=self.game)
        WishlistItem.objects.create(user=self.player, game=self.game)
        Notification.objects.create(recipient=self.player, title="Player update", message="Your report changed.")
        Notification.objects.create(recipient=self.other, title="Private update", message="Not yours.")
        self.client.force_login(self.player)
        response = self.client.get(reverse("user:profile"))
        self.assertEqual(response.context["ownership_count"], 1)
        self.assertEqual(response.context["wishlist_count"], 1)
        self.assertEqual(response.context["unread_count"], 1)
        self.assertEqual(response.context["bug_count"], 1)
        self.assertEqual(response.context["open_bug_count"], 1)
        self.assertEqual(response.context["resolved_bug_count"], 0)
        self.assertEqual(list(response.context["recent_bugs"]), [own])
        self.assertEqual(list(response.context["recent_games"]), [self.game])
        self.assertContains(response, "Your activity")
        self.assertContains(response, "Edit profile")
        self.assertContains(response, f'href="{reverse("user:profile_edit")}"')
        self.assertNotContains(response, "Personal information")
        self.assertEqual(response.content.count(b">Change password</a>"), 1)
        self.assertLess(
            response.content.index(b">Edit profile</a>"),
            response.content.index(b">Change password</a>"),
        )
        edit_response = self.client.get(reverse("user:profile_edit"))
        self.assertEqual(edit_response.status_code, 200)
        self.assertContains(edit_response, "Personal information")
        self.assertContains(edit_response, "Save profile")

    def test_player_dashboard_route_redirects_to_profile(self):
        self.client.force_login(self.player)
        response = self.client.get(reverse("user:dashboard"))
        self.assertRedirects(response, reverse("user:profile"))

    def test_global_report_form_only_offers_games_owned_by_current_user(self):
        GameOwnership.objects.create(user=self.player, game=self.game)
        unpublished = Game.objects.create(
            title="Draft", slug="draft", description="Not public",
        )
        GameOwnership.objects.create(user=self.player, game=unpublished)
        self.client.force_login(self.player)
        response = self.client.get(reverse("user:report_bug_any"))
        self.assertContains(response, self.game.title)
        self.assertNotContains(response, unpublished.title)

    def test_library_never_displays_another_users_games(self):
        other_game = Game.objects.create(
            title="Other player's game", slug="other-game", description="Private library entry",
            is_published=True,
        )
        GameOwnership.objects.create(user=self.other, game=other_game)
        GameOwnership.objects.create(user=self.player, game=self.game)
        self.client.force_login(self.player)
        response = self.client.get(reverse("user:library"))
        self.assertContains(response, self.game.title)
        self.assertNotContains(response, other_game.title)

    def test_notification_mark_all_read_persists_only_for_current_user(self):
        own = Notification.objects.create(recipient=self.player, title="Mine", message="Own")
        other = Notification.objects.create(recipient=self.other, title="Theirs", message="Private")
        self.client.force_login(self.player)
        url = reverse("user:mark_all_notifications_read")
        self.assertEqual(self.client.get(url).status_code, 405)
        response = self.client.post(url)
        self.assertRedirects(response, reverse("user:notifications"))
        own.refresh_from_db()
        other.refresh_from_db()
        self.assertIsNotNone(own.read_at)
        self.assertIsNone(other.read_at)

    def test_game_details_only_show_published_release_notes(self):
        published = Release.objects.create(
            game=self.game, version="1.2.0", status=Release.Status.PUBLISHED,
        )
        PatchNote.objects.create(
            release=published, title="Public fix", content="Visible", is_published=True,
        )
        draft = Release.objects.create(game=self.game, version="1.3.0")
        PatchNote.objects.create(
            release=draft, title="Draft fix", content="Hidden", is_published=False,
        )
        response = self.client.get(reverse("user:game_detail", args=(self.game.slug,)))
        self.assertContains(response, "Public fix")
        self.assertNotContains(response, "Draft fix")

    def test_demo_acquisition_is_idempotent_and_post_only(self):
        self.client.force_login(self.player)
        acquire_url = reverse("user:acquire_game", args=(self.game.slug,))
        self.assertEqual(self.client.get(acquire_url).status_code, 405)
        first = self.client.post(acquire_url)
        second = self.client.post(acquire_url)
        self.assertRedirects(first, reverse("user:library"))
        self.assertRedirects(second, reverse("user:library"))
        self.assertEqual(GameOwnership.objects.filter(user=self.player, game=self.game).count(), 1)
        self.assertContains(self.client.get(reverse("user:library")), self.game.title)

    def test_wishlist_rejects_external_next_redirect(self):
        self.client.force_login(self.player)
        response = self.client.post(
            reverse("user:toggle_wishlist", args=(self.game.slug,)),
            {"next": "https://attacker.example/"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response["Location"],
            reverse("user:game_detail", args=(self.game.slug,)),
        )
        self.assertTrue(WishlistItem.objects.filter(user=self.player, game=self.game).exists())

    def test_bug_reporting_requires_owned_published_game(self):
        self.client.force_login(self.player)
        url = reverse("user:report_bug", args=(self.game.slug,))
        self.assertEqual(self.client.get(url).status_code, 404)
        GameOwnership.objects.create(user=self.player, game=self.game)
        response = self.client.post(url, {
            "game": self.game.pk,
            "title": "Crash on launch",
            "description": "The game closes immediately.",
            "expected_behavior": "The game opens.",
            "actual_behavior": "It closes.",
            "reproduction_steps": "1. Launch it.",
            "environment_info": "Windows 11",
            "severity": BugReport.Severity.HIGH,
        })
        self.assertRedirects(response, reverse("user:my_bugs"))
        report = BugReport.objects.get(title="Crash on launch")
        self.assertEqual(report.reporter, self.player)
        self.assertEqual(report.game, self.game)
        self.assertEqual(report.expected_behavior, "The game opens.")
        self.assertEqual(report.actual_behavior, "It closes.")
        self.assertEqual(report.environment_info, "Windows 11")
        self.assertTrue(report.activities.filter(message="Bug report submitted.").exists())
        admin = User.objects.create_user(
            username="triage-admin", password="Strong-pass-123", role=User.Role.ADMIN,
        )
        self.client.post(url, {
            "game": self.game.pk,
            "title": "Second crash",
            "description": "Still failing.",
            "expected_behavior": "It works.",
            "actual_behavior": "It crashes.",
            "reproduction_steps": "Launch again.",
            "environment_info": "Windows 11",
            "severity": BugReport.Severity.HIGH,
        })
        self.assertTrue(Notification.objects.filter(
            recipient=admin, title__startswith="New bug report: Second crash",
        ).exists())

    def test_report_evidence_rejects_unsupported_extension(self):
        GameOwnership.objects.create(user=self.player, game=self.game)
        self.client.force_login(self.player)
        response = self.client.post(
            reverse("user:report_bug", args=(self.game.slug,)),
            {
                "title": "Unsupported evidence",
                "description": "Description",
                "expected_behavior": "It works.",
                "actual_behavior": "It fails.",
                "reproduction_steps": "Steps",
                "game": self.game.pk,
                "severity": BugReport.Severity.LOW,
                "evidence": SimpleUploadedFile("evidence.txt", b"not an image"),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(BugReport.objects.exists())

    def test_user_cannot_view_another_users_bug(self):
        bug = BugReport.objects.create(
            game=self.game, reporter=self.player, title="Private",
            description="Private", reproduction_steps="Private",
        )
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("user:bug_detail", args=(bug.pk,))).status_code, 404)

    def test_player_comment_is_validated_audited_and_notifies_bug_participants(self):
        admin = User.objects.create_user(
            username="comment-admin", role=User.Role.ADMIN,
        )
        bug = BugReport.objects.create(
            game=self.game,
            reporter=self.player,
            developer=self.developer,
            title="Commentable issue",
            description="Issue",
            reproduction_steps="Steps",
        )
        self.client.force_login(self.player)
        url = reverse("user:bug_comment", args=(bug.pk,))

        rejected = self.client.post(url, {"body": " "})
        self.assertRedirects(rejected, reverse("user:bug_detail", args=(bug.pk,)))
        rejected = self.client.post(url, {"body": "x" * 2001})
        self.assertRedirects(rejected, reverse("user:bug_detail", args=(bug.pk,)))
        self.assertFalse(BugComment.objects.filter(bug=bug).exists())

        response = self.client.post(url, {"body": "Additional reproduction detail."})
        self.assertRedirects(response, reverse("user:bug_detail", args=(bug.pk,)))
        comment = BugComment.objects.get(bug=bug)
        self.assertEqual(comment.body, "Additional reproduction detail.")
        self.assertTrue(BugActivity.objects.filter(
            bug=bug, actor=self.player, message="Reporter added a comment.",
        ).exists())
        self.assertTrue(Notification.objects.filter(
            recipient=admin, bug=bug, title__startswith="New comment:",
        ).exists())
        self.assertTrue(Notification.objects.filter(
            recipient=self.developer, bug=bug, title__startswith="New comment:",
        ).exists())
        self.assertFalse(Notification.objects.filter(recipient=self.player, bug=bug).exists())
        self.assertTrue(AuditLog.objects.filter(
            actor=self.player, action="bug_comment", target_id=str(bug.pk),
        ).exists())

    def test_user_cannot_access_developer_dashboard(self):
        self.client.force_login(self.player)
        self.assertEqual(self.client.get(reverse("developer:dashboard")).status_code, 403)

    def test_profile_update_does_not_change_role(self):
        self.client.force_login(self.player)
        self.client.post(reverse("user:profile"), {
            "first_name": "Changed",
            "last_name": "",
            "email": "changed@example.test",
            "bio": "Testing",
            "role": User.Role.ADMIN,
            "is_staff": "on",
        })
        self.player.refresh_from_db()
        self.assertEqual(self.player.role, User.Role.USER)
        self.assertFalse(self.player.is_staff)
        self.assertEqual(self.player.first_name, "Changed")

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_changing_email_resets_verification_and_sends_new_link(self):
        self.player.email_verified_at = timezone.now()
        self.player.save(update_fields=("email_verified_at",))
        self.client.force_login(self.player)
        response = self.client.post(reverse("user:profile"), {
            "first_name": "",
            "last_name": "",
            "email": "new-address@example.test",
            "bio": "",
        })
        self.assertRedirects(response, reverse("user:profile"))
        self.player.refresh_from_db()
        self.assertEqual(self.player.email, "new-address@example.test")
        self.assertIsNone(self.player.email_verified_at)
        self.assertEqual(len(mail.outbox), 1)

    @patch("user.views.send_mail", side_effect=smtplib.SMTPException("SMTP unavailable"))
    def test_email_change_delivery_failure_keeps_new_address_unverified(
        self,
        send_mail_mock,
    ):
        self.client.force_login(self.player)
        response = self.client.post(reverse("user:profile"), {
            "first_name": "",
            "last_name": "",
            "email": "failed-delivery@example.test",
            "bio": "",
        }, follow=True)
        self.player.refresh_from_db()
        self.assertEqual(self.player.email, "failed-delivery@example.test")
        self.assertIsNone(self.player.email_verified_at)
        self.assertContains(response, "verification email could not be sent")
        self.assertTrue(send_mail_mock.called)

    def test_notifications_are_private_and_mark_read_is_post_only(self):
        note = Notification.objects.create(recipient=self.player, title="Update", message="Status changed.")
        self.client.force_login(self.other)
        url = reverse("user:mark_notification_read", args=(note.pk,))
        self.assertEqual(self.client.post(url).status_code, 404)
        self.client.force_login(self.player)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.post(url)
        note.refresh_from_db()
        self.assertIsNotNone(note.read_at)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_api_registration_cannot_set_role_and_public_games_only(self):
        response = self.client.post(
            reverse("user:api_register"),
            {"username": "api-player", "email": "api@example.test", "password": "Secret-pass-123", "role": "ADMIN"},
        )
        self.assertEqual(response.status_code, 201)
        api_user = User.objects.get(username="api-player")
        self.assertEqual(api_user.role, User.Role.USER)
        self.assertIsNone(api_user.email_verified_at)
        self.assertEqual(len(mail.outbox), 1)
        token_response = self.client.post(reverse("token_obtain_pair"), {
            "username": api_user.username,
            "password": "Secret-pass-123",
        })
        self.assertEqual(token_response.status_code, 400)
        Game.objects.create(title="Unlisted", slug="unlisted", description="Draft")
        games = self.client.get(reverse("user:api_games")).json()
        self.assertCountEqual(
            [game["slug"] for game in games],
            Game.objects.published().values_list("slug", flat=True),
        )
        self.assertNotIn("unlisted", [game["slug"] for game in games])

    def test_jwt_token_endpoint_authenticates_custom_user(self):
        response = self.client.post(reverse("token_obtain_pair"), {
            "username": self.player.username,
            "password": "Strong-pass-123",
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn("access", response.json())
