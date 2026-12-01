from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q


class PaymentTransaction(models.Model):
    class Status(models.TextChoices):
        CREATING = "CREATING", "Creating order"
        PENDING = "PENDING", "Pending"
        PAID = "PAID", "Paid"
        FAILED = "FAILED", "Failed"
        CANCELLED = "CANCELLED", "Cancelled"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="payment_transactions",
    )
    game = models.ForeignKey(
        "playtrace_admin.Game",
        on_delete=models.PROTECT,
        related_name="payment_transactions",
    )
    amount_paise = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3, default="INR")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.CREATING)
    razorpay_order_id = models.CharField(max_length=80, unique=True, null=True, blank=True)
    razorpay_payment_id = models.CharField(max_length=80, unique=True, null=True, blank=True)
    failure_code = models.CharField(max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=("user", "game"),
                condition=Q(status__in=("CREATING", "PENDING")),
                name="one_active_game_payment",
            ),
        ]

    def __str__(self):
        return f"{self.game} · {self.get_status_display()} · {self.user}"

    @property
    def amount_inr(self):
        return Decimal(self.amount_paise) / Decimal("100")


class PaymentWebhookEvent(models.Model):
    event_id = models.CharField(max_length=128, unique=True)
    event_type = models.CharField(max_length=80)
    payload_sha256 = models.CharField(max_length=64)
    transaction = models.ForeignKey(
        PaymentTransaction,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="webhook_events",
    )
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-received_at",)
