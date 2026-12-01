import hashlib
import hmac
import json
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from admin.models import Game, GameOwnership
from payments.client import (
    RazorpayConfigurationError,
    RazorpayServiceError,
    create_order as create_razorpay_order,
    ensure_configured,
    fetch_payment,
)
from payments.models import PaymentTransaction, PaymentWebhookEvent


class PaymentError(Exception):
    pass


class PaymentUnavailable(PaymentError):
    pass


class PaymentNotEligible(PaymentError):
    pass


class PaymentInProgress(PaymentError):
    pass


class PaymentIntegrityError(PaymentError):
    pass


class PaymentSignatureError(PaymentError):
    pass


def amount_to_paise(price):
    amount = price * 100
    if amount <= 0 or amount != amount.to_integral_value():
        raise PaymentNotEligible("The configured game price is invalid.")
    return int(amount)


def verify_checkout_signature(order_id, payment_id, signature):
    ensure_configured()
    secret = settings.RAZORPAY_KEY_SECRET
    expected = hmac.new(
        secret.encode("utf-8"),
        f"{order_id}|{payment_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


def verify_webhook_signature(body, signature):
    ensure_configured()
    secret = settings.RAZORPAY_WEBHOOK_SECRET
    if not secret:
        raise RazorpayConfigurationError("Razorpay webhook secret is not configured.")
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def create_payment_order(user, game):
    try:
        ensure_configured()
    except RazorpayConfigurationError as exc:
        raise PaymentUnavailable(str(exc)) from exc

    try:
        with transaction.atomic():
            locked_game = Game.objects.select_for_update().get(pk=game.pk)
            if (
                not locked_game.is_store_visible
                or not locked_game.sales_enabled
                or locked_game.price <= 0
            ):
                raise PaymentNotEligible("This game is not currently available for paid sale.")
            amount_paise = amount_to_paise(locked_game.price)
            if GameOwnership.objects.filter(
                user=user,
                game=locked_game,
                is_demo=False,
            ).exists():
                raise PaymentNotEligible("You already own this game.")

            stale_creating = PaymentTransaction.objects.filter(
                user=user,
                game=locked_game,
                status=PaymentTransaction.Status.CREATING,
                created_at__lt=timezone.now() - timedelta(minutes=2),
            )
            stale_creating.update(
                status=PaymentTransaction.Status.FAILED,
                failure_code="order_creation_timeout",
                updated_at=timezone.now(),
            )

            active = PaymentTransaction.objects.filter(
                user=user,
                game=locked_game,
                status__in=(PaymentTransaction.Status.CREATING, PaymentTransaction.Status.PENDING),
            ).first()
            if active:
                if active.status == PaymentTransaction.Status.PENDING and active.razorpay_order_id:
                    return active
                raise PaymentInProgress("A checkout for this game is already being created.")

            payment = PaymentTransaction.objects.create(
                user=user,
                game=locked_game,
                amount_paise=amount_paise,
                currency="INR",
                status=PaymentTransaction.Status.CREATING,
            )
    except IntegrityError as exc:
        raise PaymentInProgress("A checkout for this game is already in progress.") from exc

    try:
        order = create_razorpay_order(payment.amount_paise, f"playtrace-{payment.pk}")
    except RazorpayServiceError as exc:
        PaymentTransaction.objects.filter(pk=payment.pk).update(
            status=PaymentTransaction.Status.FAILED,
            failure_code="order_creation_failed",
            updated_at=timezone.now(),
        )
        raise PaymentUnavailable("Razorpay could not create the order. Please try again.") from exc

    order_id = order.get("id")
    response_amount = order.get("amount")
    if (
        not isinstance(order_id, str)
        or not order_id
        or isinstance(response_amount, bool)
        or not isinstance(response_amount, int)
        or response_amount != payment.amount_paise
        or order.get("currency") != payment.currency
        or order.get("status") != "created"
    ):
        PaymentTransaction.objects.filter(pk=payment.pk).update(
            status=PaymentTransaction.Status.FAILED,
            failure_code="invalid_order_response",
            updated_at=timezone.now(),
        )
        raise PaymentUnavailable("Razorpay returned an order that did not match the requested amount.")

    payment.razorpay_order_id = order_id
    payment.status = PaymentTransaction.Status.PENDING
    payment.save(update_fields=("razorpay_order_id", "status", "updated_at"))
    return payment


def _validate_provider_payment(payment, transaction_record):
    if not isinstance(payment, dict):
        raise PaymentIntegrityError("Razorpay payment details are invalid.")
    payment_id = payment.get("id")
    if not isinstance(payment_id, str) or not payment_id:
        raise PaymentIntegrityError("Razorpay payment details are invalid.")
    if payment.get("order_id") != transaction_record.razorpay_order_id:
        raise PaymentIntegrityError("Payment does not belong to this order.")
    amount = payment.get("amount")
    if (
        isinstance(amount, bool)
        or not isinstance(amount, int)
        or amount != transaction_record.amount_paise
    ):
        raise PaymentIntegrityError("Payment amount does not match the order.")
    if payment.get("currency") != transaction_record.currency:
        raise PaymentIntegrityError("Payment currency does not match the order.")
    return payment_id


def _finalize_payment(transaction_record, provider_payment):
    validation_error = None
    with transaction.atomic():
        payment = PaymentTransaction.objects.select_for_update().get(pk=transaction_record.pk)
        try:
            payment_id = _validate_provider_payment(provider_payment, payment)
        except PaymentIntegrityError as exc:
            if payment.status != PaymentTransaction.Status.PAID:
                payment.status = PaymentTransaction.Status.FAILED
                payment.failure_code = "payment_validation_failed"
                payment.save(update_fields=("status", "failure_code", "updated_at"))
                validation_error = exc
        if validation_error is None:
            status = provider_payment.get("status")

            if payment.status == PaymentTransaction.Status.PAID:
                if payment.razorpay_payment_id != payment_id:
                    raise PaymentIntegrityError("A different payment has already completed this order.")
            elif status == "failed":
                payment.status = PaymentTransaction.Status.FAILED
                payment.failure_code = "provider_payment_failed"
                payment.razorpay_payment_id = payment_id
                payment.save(update_fields=(
                    "status", "failure_code", "razorpay_payment_id", "updated_at",
                ))
            elif status == "captured":
                if PaymentTransaction.objects.filter(
                    razorpay_payment_id=payment_id,
                ).exclude(pk=payment.pk).exists():
                    raise PaymentIntegrityError("This payment is already linked to another order.")

                ownership, _ = GameOwnership.objects.get_or_create(
                    user=payment.user,
                    game=payment.game,
                    defaults={"is_demo": False},
                )
                if ownership.is_demo:
                    ownership.is_demo = False
                    ownership.save(update_fields=("is_demo",))
                payment.status = PaymentTransaction.Status.PAID
                payment.failure_code = ""
                payment.razorpay_payment_id = payment_id
                payment.paid_at = timezone.now()
                payment.save(update_fields=(
                    "status", "failure_code", "razorpay_payment_id", "paid_at", "updated_at",
                ))
    if validation_error:
        raise validation_error
    return payment


def verify_and_finalize(transaction_record, payment_id, signature):
    if not transaction_record.razorpay_order_id:
        raise PaymentIntegrityError("The payment order is not ready.")
    if not verify_checkout_signature(
        transaction_record.razorpay_order_id,
        payment_id,
        signature,
    ):
        raise PaymentSignatureError("Payment signature is invalid.")
    try:
        provider_payment = fetch_payment(payment_id)
    except RazorpayServiceError as exc:
        raise PaymentUnavailable("Razorpay could not confirm the payment. Please check again.") from exc
    return _finalize_payment(transaction_record, provider_payment)


def reconcile_failed_payment(transaction_record, payment_id):
    try:
        provider_payment = fetch_payment(payment_id)
    except RazorpayServiceError as exc:
        raise PaymentUnavailable("Razorpay could not confirm the payment status.") from exc
    if provider_payment.get("status") not in {"failed", "authorized", "captured"}:
        raise PaymentIntegrityError("Razorpay returned an unknown payment status.")
    return _finalize_payment(transaction_record, provider_payment)


def cancel_payment(transaction_record):
    with transaction.atomic():
        payment = PaymentTransaction.objects.select_for_update().get(pk=transaction_record.pk)
        if payment.status in (PaymentTransaction.Status.CREATING, PaymentTransaction.Status.PENDING):
            payment.status = PaymentTransaction.Status.CANCELLED
            payment.failure_code = "checkout_cancelled"
            payment.save(update_fields=("status", "failure_code", "updated_at"))
        return payment


def process_webhook(event_id, event_type, payload, body):
    try:
        envelope = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PaymentIntegrityError("Webhook payload is not valid JSON.") from exc

    if event_type not in {"payment.captured", "payment.failed"}:
        return "ignored"
    if not isinstance(event_id, str) or not event_id or len(event_id) > 128:
        raise PaymentIntegrityError("Webhook event ID is missing or invalid.")

    try:
        provider_payment = envelope["payload"]["payment"]["entity"]
        order_id = provider_payment["order_id"]
    except (KeyError, TypeError) as exc:
        raise PaymentIntegrityError("Webhook payment details are missing.") from exc
    if not isinstance(order_id, str) or not order_id:
        raise PaymentIntegrityError("Webhook order ID is missing.")

    with transaction.atomic():
        payment = PaymentTransaction.objects.select_for_update().filter(
            razorpay_order_id=order_id,
        ).first()
        if not payment:
            raise PaymentUnavailable("No PlayTrace transaction matches this order.")
        if PaymentWebhookEvent.objects.filter(event_id=event_id).exists():
            return "duplicate"
        try:
            _validate_provider_payment(provider_payment, payment)
        except PaymentIntegrityError:
            if payment.status != PaymentTransaction.Status.PAID:
                payment.status = PaymentTransaction.Status.FAILED
                payment.failure_code = "payment_validation_failed"
                payment.save(update_fields=("status", "failure_code", "updated_at"))
            return "invalid"
        if event_type == "payment.captured" and provider_payment.get("status") != "captured":
            raise PaymentIntegrityError("Captured webhook does not contain a captured payment.")
        if event_type == "payment.failed" and provider_payment.get("status") != "failed":
            raise PaymentIntegrityError("Failed webhook does not contain a failed payment.")

        try:
            PaymentWebhookEvent.objects.create(
                event_id=event_id,
                event_type=event_type,
                payload_sha256=hashlib.sha256(body).hexdigest(),
                transaction=payment,
            )
        except IntegrityError:
            return "duplicate"
        if event_type == "payment.captured":
            _finalize_payment(payment, provider_payment)
        elif payment.status != PaymentTransaction.Status.PAID:
            _finalize_payment(payment, provider_payment)
        return "processed"
