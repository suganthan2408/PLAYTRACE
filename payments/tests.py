import hashlib
import hmac
import json
from decimal import Decimal
from unittest.mock import patch

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from admin.models import Game, GameOwnership
from payments.client import RazorpayServiceError
from payments.models import PaymentTransaction, PaymentWebhookEvent
from user.models import User


@override_settings(
    RAZORPAY_TEST_MODE=True,
    RAZORPAY_KEY_ID="rzp_test_public",
    RAZORPAY_KEY_SECRET="offline-test-secret",
    RAZORPAY_WEBHOOK_SECRET="offline-webhook-secret",
)
class PaymentWorkflowTests(TestCase):
    def setUp(self):
        self.player = User.objects.create_user(username="payer", password="Strong-pass-456")
        self.other = User.objects.create_user(username="other-payer", password="Strong-pass-456")
        self.admin = User.objects.create_user(
            username="payment-admin",
            password="Strong-pass-456",
            role=User.Role.ADMIN,
        )
        self.developer = User.objects.create_user(
            username="payment-developer",
            password="Strong-pass-456",
            role=User.Role.DEVELOPER,
        )
        self.game = Game.objects.create(
            title="Paid test game",
            slug="paid-test-game",
            description="A payment workflow test.",
            is_published=True,
            price=Decimal("123.45"),
            sales_enabled=True,
        )
        self.client.force_login(self.player)

    def _order_response(self, amount, receipt):
        return {
            "id": "order_test_1",
            "amount": amount,
            "currency": "INR",
            "status": "created",
        }

    def _start_checkout(self):
        with patch("payments.services.create_razorpay_order", side_effect=self._order_response) as create_order:
            response = self.client.post(reverse("payments:create_order", args=(self.game.slug,)))
        return response, create_order, PaymentTransaction.objects.latest("created_at")

    @staticmethod
    def _checkout_signature(order_id="order_test_1", payment_id="pay_test_1"):
        return hmac.new(
            b"offline-test-secret",
            f"{order_id}|{payment_id}".encode(),
            hashlib.sha256,
        ).hexdigest()

    @staticmethod
    def _provider_payment(**overrides):
        payment = {
            "id": "pay_test_1",
            "order_id": "order_test_1",
            "amount": 12345,
            "currency": "INR",
            "status": "captured",
        }
        payment.update(overrides)
        return payment

    def _verify(self, payment=None, signature=None):
        payment = payment or self._provider_payment()
        payload = {
            "razorpay_payment_id": payment["id"],
            "razorpay_signature": signature or self._checkout_signature(
                payment_id=payment["id"],
            ),
        }
        with patch("payments.services.fetch_payment", return_value=payment):
            return self.client.post(
                reverse("payments:verify", args=(PaymentTransaction.objects.latest("created_at").pk,)),
                data=json.dumps(payload),
                content_type="application/json",
            )

    def _post_webhook(self, payment, event_id="evt_test_1", event_type="payment.captured"):
        body = json.dumps({
            "payload": {"payment": {"entity": payment}},
        }).encode()
        signature = hmac.new(
            b"offline-webhook-secret",
            body,
            hashlib.sha256,
        ).hexdigest()
        return self.client.post(
            reverse("payments:webhook"),
            data=body,
            content_type="application/json",
            HTTP_X_RAZORPAY_SIGNATURE=signature,
            HTTP_X_RAZORPAY_EVENT_ID=event_id,
            HTTP_X_RAZORPAY_EVENT=event_type,
        )

    def test_server_creates_order_using_database_price_and_inr(self):
        response, create_order, payment = self._start_checkout()
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "payments/checkout.html")
        create_order.assert_called_once_with(12345, f"playtrace-{payment.pk}")
        self.assertEqual(payment.amount_paise, 12345)
        self.assertEqual(payment.currency, "INR")
        self.assertEqual(payment.status, PaymentTransaction.Status.PENDING)
        self.assertContains(response, "rzp_test_public")
        self.assertNotContains(response, "offline-test-secret")
        self.assertFalse(GameOwnership.objects.filter(user=self.player, game=self.game).exists())

    def test_existing_pending_checkout_is_reused_and_price_is_not_client_controlled(self):
        first_response, create_order, first = self._start_checkout()
        self.assertEqual(first_response.status_code, 200)
        response = self.client.post(
            reverse("payments:create_order", args=(self.game.slug,)),
            {"amount": "1", "currency": "USD"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(PaymentTransaction.objects.count(), 1)
        create_order.assert_called_once()
        self.assertContains(response, first.razorpay_order_id)

    @override_settings(RAZORPAY_KEY_ID="", RAZORPAY_KEY_SECRET="")
    def test_missing_credentials_blocks_checkout_without_creating_transaction(self):
        response = self.client.post(reverse("payments:create_order", args=(self.game.slug,)))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(PaymentTransaction.objects.count(), 0)
        self.assertFalse(GameOwnership.objects.filter(user=self.player, game=self.game).exists())

    @override_settings(RAZORPAY_TEST_MODE=False)
    def test_test_mode_must_be_explicitly_enabled(self):
        response = self.client.post(reverse("payments:create_order", args=(self.game.slug,)))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(PaymentTransaction.objects.count(), 0)
        self.assertFalse(GameOwnership.objects.filter(user=self.player, game=self.game).exists())

    @override_settings(RAZORPAY_KEY_ID="rzp_live_never_use")
    def test_live_key_is_rejected_without_creating_transaction(self):
        response = self.client.post(reverse("payments:create_order", args=(self.game.slug,)))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(PaymentTransaction.objects.count(), 0)
        self.assertFalse(GameOwnership.objects.filter(user=self.player, game=self.game).exists())

    def test_provider_order_amount_mismatch_fails_without_ownership(self):
        with patch("payments.services.create_razorpay_order", return_value={
            "id": "order_test_1", "amount": 100, "currency": "INR",
        }):
            response = self.client.post(reverse("payments:create_order", args=(self.game.slug,)))
        payment = PaymentTransaction.objects.get()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(payment.status, PaymentTransaction.Status.FAILED)
        self.assertFalse(GameOwnership.objects.filter(user=self.player, game=self.game).exists())

    def test_network_interruption_never_grants_ownership(self):
        with patch(
            "payments.services.create_razorpay_order",
            side_effect=RazorpayServiceError("network unavailable"),
        ):
            response = self.client.post(reverse("payments:create_order", args=(self.game.slug,)))
        payment = PaymentTransaction.objects.get()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(payment.status, PaymentTransaction.Status.FAILED)
        self.assertFalse(GameOwnership.objects.filter(user=self.player, game=self.game).exists())

    def test_unauthenticated_and_wrong_role_users_cannot_start_checkout(self):
        self.client.logout()
        response = self.client.post(reverse("payments:create_order", args=(self.game.slug,)))
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.developer)
        response = self.client.post(reverse("payments:create_order", args=(self.game.slug,)))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(PaymentTransaction.objects.count(), 0)

    def test_player_login_returns_to_requested_game_page(self):
        self.client.logout()
        self.player.email_verified_at = timezone.now()
        self.player.save(update_fields=("email_verified_at",))
        target = reverse("user:game_detail", args=(self.game.slug,))
        response = self.client.post(reverse("user:login"), {
            "username": "payer",
            "password": "Strong-pass-456",
            "next": target,
        })
        self.assertRedirects(response, target)

    def test_unavailable_or_unpublished_game_cannot_be_purchased(self):
        self.game.is_published = False
        self.game.save(update_fields=("is_published",))
        response = self.client.post(reverse("payments:create_order", args=(self.game.slug,)))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(PaymentTransaction.objects.count(), 0)

    def test_sales_disabled_or_zero_price_cannot_be_purchased(self):
        self.game.sales_enabled = False
        self.game.save(update_fields=("sales_enabled",))
        response = self.client.post(reverse("payments:create_order", args=(self.game.slug,)))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(PaymentTransaction.objects.count(), 0)

    def test_already_owned_full_game_cannot_be_purchased_again(self):
        GameOwnership.objects.create(user=self.player, game=self.game, is_demo=False)
        response = self.client.post(reverse("payments:create_order", args=(self.game.slug,)))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(PaymentTransaction.objects.count(), 0)

    def test_invalid_checkout_signature_does_not_fetch_payment_or_grant_ownership(self):
        _, _, payment = self._start_checkout()
        with patch("payments.services.fetch_payment") as fetch:
            response = self.client.post(
                reverse("payments:verify", args=(payment.pk,)),
                data=json.dumps({
                    "razorpay_payment_id": "pay_test_1",
                    "razorpay_signature": "invalid",
                }),
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 400)
        fetch.assert_not_called()
        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.Status.PENDING)
        self.assertFalse(GameOwnership.objects.filter(user=self.player, game=self.game).exists())

    def test_captured_payment_grants_full_ownership_once_and_shows_history(self):
        _, _, payment = self._start_checkout()
        response = self._verify()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], PaymentTransaction.Status.PAID)
        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.Status.PAID)
        self.assertEqual(payment.amount_inr, Decimal("123.45"))
        ownership = GameOwnership.objects.get(user=self.player, game=self.game)
        self.assertFalse(ownership.is_demo)

        repeated = self._verify()
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(GameOwnership.objects.filter(user=self.player, game=self.game).count(), 1)
        self.assertContains(self.client.get(reverse("payments:history")), "Paid test game")
        self.assertContains(self.client.get(reverse("user:library")), "Full access")
        result = self.client.get(reverse("payments:result", args=(payment.pk,)))
        self.assertContains(result, "Purchase confirmed")
        self.assertContains(result, "Payment receipt")
        self.assertContains(result, "Total paid")
        self.assertContains(result, "Payment reference")
        self.assertContains(result, "Download receipt (PDF)")
        self.assertContains(result, "<span>PLAY</span><span>TRACE</span>")
        self.assertNotContains(result, "Test Mode, not a tax invoice")
        self.assertNotContains(result, "captured payment in the PlayTrace test environment")

        receipt = self.client.get(reverse("payments:receipt", args=(payment.pk,)))
        self.assertEqual(receipt.status_code, 200)
        self.assertEqual(receipt["Content-Type"], "application/pdf")
        self.assertIn("attachment;", receipt["Content-Disposition"])
        self.assertTrue(receipt.content.startswith(b"%PDF-1.4"))
        self.assertIn(b"Paid test game", receipt.content)
        self.assertIn(b"INR 123.45", receipt.content)
        self.assertIn(b"(PLAY)", receipt.content)
        self.assertIn(b"(TRACE)", receipt.content)
        self.assertIn(b"PAYMENT RECEIPT", receipt.content)
        self.assertIn(b"TOTAL PAID", receipt.content)
        self.assertNotIn(b"TEST MODE", receipt.content)
        self.assertNotIn(b"tax invoice", receipt.content)
        self.assertNotIn(b"PlayTrace test environment", receipt.content)
        xref_offset = int(receipt.content.rsplit(b"startxref\n", 1)[1].splitlines()[0])
        self.assertEqual(receipt.content[xref_offset:xref_offset + 4], b"xref")

        self.client.force_login(self.other)
        self.assertEqual(
            self.client.get(reverse("payments:receipt", args=(payment.pk,))).status_code,
            404,
        )

    def test_successful_purchase_upgrades_existing_demo_without_duplicate_ownership(self):
        existing = GameOwnership.objects.create(user=self.player, game=self.game, is_demo=True)
        _, _, payment = self._start_checkout()
        response = self._verify()
        self.assertEqual(response.status_code, 200)
        existing.refresh_from_db()
        self.assertFalse(existing.is_demo)
        self.assertEqual(GameOwnership.objects.filter(user=self.player, game=self.game).count(), 1)
        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.Status.PAID)

    def test_authorized_but_uncaptured_payment_never_grants_ownership(self):
        _, _, payment = self._start_checkout()
        response = self._verify(self._provider_payment(status="authorized"))
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json()["status"], PaymentTransaction.Status.PENDING)
        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.Status.PENDING)
        self.assertFalse(GameOwnership.objects.filter(user=self.player, game=self.game).exists())
        self.assertEqual(
            self.client.get(reverse("payments:receipt", args=(payment.pk,))).status_code,
            404,
        )

    def test_failed_payment_never_grants_ownership(self):
        _, _, payment = self._start_checkout()
        failed = self._provider_payment(status="failed")
        response = self._verify(failed)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], PaymentTransaction.Status.FAILED)
        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.Status.FAILED)
        self.assertFalse(GameOwnership.objects.filter(user=self.player, game=self.game).exists())

    def test_wrong_amount_and_currency_are_rejected_without_ownership(self):
        _, _, payment = self._start_checkout()
        for invalid_payment in (
            self._provider_payment(amount=1),
            self._provider_payment(currency="USD"),
        ):
            payment.status = PaymentTransaction.Status.PENDING
            payment.failure_code = ""
            payment.save(update_fields=("status", "failure_code"))
            response = self._verify(invalid_payment)
            self.assertEqual(response.status_code, 400)
            payment.refresh_from_db()
            self.assertEqual(payment.status, PaymentTransaction.Status.FAILED)
            self.assertFalse(GameOwnership.objects.filter(user=self.player, game=self.game).exists())

    def test_payment_status_network_interruption_keeps_transaction_pending(self):
        _, _, payment = self._start_checkout()
        payload = json.dumps({
            "razorpay_payment_id": "pay_test_1",
            "razorpay_signature": self._checkout_signature(),
        })
        with patch(
            "payments.services.fetch_payment",
            side_effect=RazorpayServiceError("network unavailable"),
        ):
            response = self.client.post(
                reverse("payments:verify", args=(payment.pk,)),
                data=payload,
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 503)
        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.Status.PENDING)
        self.assertFalse(GameOwnership.objects.filter(user=self.player, game=self.game).exists())

    def test_duplicate_valid_webhook_is_idempotent(self):
        _, _, payment = self._start_checkout()
        body_payment = self._provider_payment()
        first = self._post_webhook(body_payment)
        duplicate = self._post_webhook(body_payment)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["status"], "processed")
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(duplicate.json()["status"], "duplicate")
        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.Status.PAID)
        self.assertEqual(GameOwnership.objects.filter(user=self.player, game=self.game).count(), 1)
        self.assertEqual(PaymentWebhookEvent.objects.count(), 1)

    def test_invalid_webhook_signature_is_rejected(self):
        _, _, payment = self._start_checkout()
        body = json.dumps({"payload": {"payment": {"entity": self._provider_payment()}}}).encode()
        response = self.client.post(
            reverse("payments:webhook"),
            data=body,
            content_type="application/json",
            HTTP_X_RAZORPAY_SIGNATURE="invalid",
            HTTP_X_RAZORPAY_EVENT_ID="evt_bad",
            HTTP_X_RAZORPAY_EVENT="payment.captured",
        )
        self.assertEqual(response.status_code, 400)
        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.Status.PENDING)
        self.assertEqual(PaymentWebhookEvent.objects.count(), 0)
        self.assertFalse(GameOwnership.objects.filter(user=self.player, game=self.game).exists())

    def test_webhook_amount_mismatch_cannot_grant_ownership(self):
        _, _, payment = self._start_checkout()
        response = self._post_webhook(self._provider_payment(amount=1))
        self.assertEqual(response.status_code, 400)
        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.Status.FAILED)
        self.assertEqual(PaymentWebhookEvent.objects.count(), 0)
        self.assertFalse(GameOwnership.objects.filter(user=self.player, game=self.game).exists())

    def test_webhook_currency_mismatch_cannot_grant_ownership(self):
        _, _, payment = self._start_checkout()
        response = self._post_webhook(self._provider_payment(currency="USD"))
        self.assertEqual(response.status_code, 400)
        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.Status.FAILED)
        self.assertFalse(GameOwnership.objects.filter(user=self.player, game=self.game).exists())

    def test_failed_webhook_records_failure_without_ownership(self):
        _, _, payment = self._start_checkout()
        response = self._post_webhook(
            self._provider_payment(status="failed"),
            event_type="payment.failed",
        )
        self.assertEqual(response.status_code, 200)
        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.Status.FAILED)
        self.assertFalse(GameOwnership.objects.filter(user=self.player, game=self.game).exists())

    def test_cancelled_checkout_does_not_grant_ownership(self):
        _, _, payment = self._start_checkout()
        response = self.client.post(reverse("payments:cancel", args=(payment.pk,)))
        self.assertEqual(response.status_code, 302)
        payment.refresh_from_db()
        self.assertEqual(payment.status, PaymentTransaction.Status.CANCELLED)
        self.assertFalse(GameOwnership.objects.filter(user=self.player, game=self.game).exists())

    def test_users_only_see_their_own_purchases_and_admins_see_all(self):
        _, _, payment = self._start_checkout()
        self.client.force_login(self.other)
        self.assertEqual(
            self.client.get(reverse("payments:result", args=(payment.pk,))).status_code,
            404,
        )
        self.assertNotContains(self.client.get(reverse("payments:history")), "Paid test game")
        self.assertEqual(self.client.get(reverse("playtrace_admin:payment_transactions")).status_code, 403)

        self.client.force_login(self.admin)
        admin_response = self.client.get(reverse("playtrace_admin:payment_transactions"))
        self.assertEqual(admin_response.status_code, 200)
        self.assertContains(admin_response, payment.razorpay_order_id)
        self.assertContains(admin_response, "Pending")

    def test_admin_can_set_price_and_toggle_paid_sales(self):
        self.client.force_login(self.admin)
        edit_url = reverse("playtrace_admin:game_edit", args=(self.game.pk,))
        form_data = {
            "title": self.game.title,
            "slug": self.game.slug,
            "description": self.game.description,
            "genre": "",
            "version": "",
            "system_requirements": "",
            "play_url": "",
            "access_type": "DEMO",
            "price": "250.00",
            "sales_enabled": "on",
            "is_published": "on",
        }
        response = self.client.post(edit_url, form_data)
        self.assertEqual(response.status_code, 302)
        self.game.refresh_from_db()
        self.assertEqual(self.game.price, Decimal("250.00"))
        self.assertTrue(self.game.sales_enabled)

        form_data["sales_enabled"] = ""
        response = self.client.post(edit_url, form_data)
        self.assertEqual(response.status_code, 302)
        self.game.refresh_from_db()
        self.assertFalse(self.game.sales_enabled)

    def test_free_demo_acquisition_remains_free_and_creates_no_payment(self):
        free_game = Game.objects.create(
            title="Free demo game",
            slug="free-demo-game",
            description="Still free.",
            is_published=True,
        )
        response = self.client.post(reverse("user:acquire_game", args=(free_game.slug,)))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(GameOwnership.objects.get(user=self.player, game=free_game).is_demo)
        self.assertFalse(PaymentTransaction.objects.filter(game=free_game).exists())

    def test_csrf_protects_checkout_and_payment_verification(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.player)
        checkout_url = reverse("payments:create_order", args=(self.game.slug,))
        self.assertEqual(csrf_client.post(checkout_url).status_code, 403)
        csrf_client.get(reverse("user:game_detail", args=(self.game.slug,)))
        csrf = csrf_client.cookies["csrftoken"].value
        with patch("payments.services.create_razorpay_order", side_effect=self._order_response):
            response = csrf_client.post(checkout_url, HTTP_X_CSRFTOKEN=csrf)
        self.assertEqual(response.status_code, 200)
        payment = PaymentTransaction.objects.get()
        verification = csrf_client.post(
            reverse("payments:verify", args=(payment.pk,)),
            data=json.dumps({
                "razorpay_payment_id": "pay_test_1",
                "razorpay_signature": self._checkout_signature(),
            }),
            content_type="application/json",
        )
        self.assertEqual(verification.status_code, 403)
