import os

from django.test import SimpleTestCase

from config.settings import (
    _database_config,
    _email_backend_config,
    _validate_email_transport,
)


class DatabaseConfigurationTests(SimpleTestCase):
    def test_postgresql_url_builds_django_configuration(self):
        config = _database_config(
            "postgresql://playtrace:p%40ss@db.example:5433/playtrace?sslmode=require",
        )
        self.assertEqual(config["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(config["NAME"], "playtrace")
        self.assertEqual(config["USER"], "playtrace")
        self.assertEqual(config["PASSWORD"], "p@ss")
        self.assertEqual(config["PORT"], "5433")
        self.assertEqual(config["OPTIONS"]["sslmode"], "require")

    def test_default_and_windows_sqlite_urls_preserve_database_paths(self):
        self.assertEqual(_database_config("")["ENGINE"], "django.db.backends.sqlite3")
        config = _database_config("sqlite:///C:/data/playtrace.sqlite3")
        self.assertEqual(config["ENGINE"], "django.db.backends.sqlite3")
        if os.name == "nt":
            self.assertEqual(config["NAME"], "C:/data/playtrace.sqlite3")

    def test_unsupported_database_scheme_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "PostgreSQL or SQLite"):
            _database_config("mysql://db.example/playtrace")


class EmailConfigurationTests(SimpleTestCase):
    def test_smtp_host_selects_smtp_backend_in_development(self):
        self.assertEqual(
            _email_backend_config(True, "", "smtp.example.test"),
            "django.core.mail.backends.smtp.EmailBackend",
        )

    def test_development_without_smtp_host_uses_console_backend(self):
        self.assertEqual(
            _email_backend_config(True, "", ""),
            "django.core.mail.backends.console.EmailBackend",
        )

    def test_explicit_backend_takes_precedence(self):
        self.assertEqual(
            _email_backend_config(
                True,
                "django.core.mail.backends.locmem.EmailBackend",
                "smtp.example.test",
            ),
            "django.core.mail.backends.locmem.EmailBackend",
        )

    def test_production_defaults_to_smtp_backend(self):
        self.assertEqual(
            _email_backend_config(False, "", ""),
            "django.core.mail.backends.smtp.EmailBackend",
        )

    def test_tls_and_ssl_cannot_both_be_enabled(self):
        with self.assertRaisesRegex(RuntimeError, "cannot both be enabled"):
            _validate_email_transport(True, True)
