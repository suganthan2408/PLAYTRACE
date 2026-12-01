import json
import logging
import textwrap
import unicodedata

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.core.signing import Signer, BadSignature
from django.views.decorators.http import require_POST

from admin.models import Game
from payments.client import RazorpayConfigurationError
from payments.models import PaymentTransaction
from payments.services import (
    PaymentError,
    PaymentInProgress,
    PaymentIntegrityError,
    PaymentNotEligible,
    PaymentSignatureError,
    PaymentUnavailable,
    cancel_payment,
    create_payment_order,
    process_webhook,
    reconcile_failed_payment,
    verify_and_finalize,
    verify_webhook_signature,
)
from user.models import User
from user.permissions import role_required


logger = logging.getLogger(__name__)


@role_required(User.Role.USER)
@require_POST
def create_order(request, slug):
    game = get_object_or_404(Game.objects.published(), slug=slug)
    try:
        payment = create_payment_order(request.user, game)
    except PaymentInProgress as exc:
        return render(request, "payments/checkout_error.html", {
            "game": game,
            "message": str(exc),
        }, status=409)
    except PaymentNotEligible as exc:
        return render(request, "payments/checkout_error.html", {
            "game": game,
            "message": str(exc),
        }, status=400)
    except PaymentUnavailable as exc:
        logger.warning("Razorpay order creation unavailable for game_id=%s", game.pk)
        return render(request, "payments/checkout_error.html", {
            "game": game,
            "message": str(exc),
        }, status=503)
    except PaymentError:
        logger.exception("Unexpected payment order error for game_id=%s", game.pk)
        return render(request, "payments/checkout_error.html", {
            "game": game,
            "message": "Checkout could not be started. Please try again.",
        }, status=502)

    # Build a signed token: "txn_id:user_id" — lets the callback authenticate
    # without relying on the session cookie (which SameSite=Lax blocks on
    # cross-domain POST redirects from Razorpay's hosted checkout page).
    signer = Signer(salt="razorpay-callback")
    cb_token = signer.sign(f"{payment.pk}:{request.user.pk}")

    return render(request, "payments/checkout.html", {
        "payment": payment,
        "amount_inr": payment.amount_inr,
        "checkout_data": {
            "key": settings.RAZORPAY_KEY_ID,
            "amount": payment.amount_paise,
            "currency": payment.currency,
            "order_id": payment.razorpay_order_id,
            "name": "PlayTrace",
            "description": payment.game.title,
            "verify_url": reverse("payments:verify", args=(payment.pk,)),
            "failure_url": reverse("payments:failure", args=(payment.pk,)),
            "cancel_url": reverse("payments:cancel", args=(payment.pk,)),
            "result_url": reverse("payments:result", args=(payment.pk,)),
            "callback_url": request.build_absolute_uri(
                reverse("payments:redirect_callback", args=(payment.pk,))
            ) + f"?t={cb_token}",
        },
    })


def _owned_transaction(request, transaction_id):
    return get_object_or_404(
        PaymentTransaction.objects.select_related("game", "user"),
        pk=transaction_id,
        user=request.user,
    )


@role_required(User.Role.USER)
@require_POST
def verify_payment(request, transaction_id):
    payment = _owned_transaction(request, transaction_id)
    try:
        data = json.loads(request.body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({"error": "Invalid payment response."}, status=400)
    if not isinstance(data, dict):
        return JsonResponse({"error": "Invalid payment response."}, status=400)
    payment_id = data.get("razorpay_payment_id")
    signature = data.get("razorpay_signature")
    if not isinstance(payment_id, str) or not isinstance(signature, str):
        return JsonResponse({"error": "Payment verification data is incomplete."}, status=400)

    try:
        payment = verify_and_finalize(payment, payment_id, signature)
    except PaymentSignatureError:
        return JsonResponse({"error": "Payment signature verification failed."}, status=400)
    except PaymentIntegrityError:
        return JsonResponse({"error": "Payment could not be verified against this order."}, status=400)
    except PaymentUnavailable:
        return JsonResponse({"error": "Payment status is temporarily unavailable."}, status=503)
    except RazorpayConfigurationError:
        return JsonResponse({"error": "Payment verification is not configured."}, status=503)

    if payment.status == PaymentTransaction.Status.PAID:
        return JsonResponse({"status": payment.status, "result_url": f"/payments/transactions/{payment.pk}/"})
    if payment.status == PaymentTransaction.Status.FAILED:
        return JsonResponse({"status": payment.status, "result_url": f"/payments/transactions/{payment.pk}/"})
    return JsonResponse({"status": PaymentTransaction.Status.PENDING}, status=202)


@role_required(User.Role.USER)
@require_POST
def payment_failure(request, transaction_id):
    payment = _owned_transaction(request, transaction_id)
    payment_id = request.POST.get("razorpay_payment_id", "")
    if payment_id:
        try:
            reconcile_failed_payment(payment, payment_id)
        except (PaymentError, RazorpayConfigurationError):
            logger.info("Unable to reconcile checkout failure for transaction_id=%s", payment.pk)
    return redirect("payments:result", transaction_id=payment.pk)


@role_required(User.Role.USER)
@require_POST
def cancel_checkout(request, transaction_id):
    payment = _owned_transaction(request, transaction_id)
    cancel_payment(payment)
    return redirect("payments:result", transaction_id=payment.pk)


@role_required(User.Role.USER)
def payment_result(request, transaction_id):
    payment = _owned_transaction(request, transaction_id)
    return render(request, "payments/result.html", {
        "payment": payment,
        "receipt_date": timezone.localtime(payment.paid_at) if payment.paid_at else None,
    })


def _receipt_pdf(payment):
    local_paid_at = timezone.localtime(payment.paid_at) if payment.paid_at else None
    commands = []

    def clean_text(value):
        normalized = unicodedata.normalize("NFKD", str(value))
        return normalized.encode("ascii", "replace").decode("ascii")

    def draw_text(
        x,
        y,
        value,
        *,
        size=10,
        bold=False,
        color=(0.12, 0.17, 0.28),
        spacing=0,
    ):
        text = clean_text(value)
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        font = "F2" if bold else "F1"
        red, green, blue = color
        commands.append(
            f"{red:.3f} {green:.3f} {blue:.3f} rg BT /{font} {size} Tf {spacing} Tc "
            f"1 0 0 1 {x} {y} Tm ({escaped}) Tj ET",
        )

    def draw_rect(x, y, width, height, color):
        red, green, blue = color
        commands.append(
            f"{red:.3f} {green:.3f} {blue:.3f} rg "
            f"{x} {y} {width} {height} re f",
        )

    def draw_rule(y, color=(0.86, 0.89, 0.93)):
        red, green, blue = color
        commands.append(f"{red:.3f} {green:.3f} {blue:.3f} RG 54 {y} m 558 {y} l S")

    navy = (0.08, 0.12, 0.23)
    blue = (0.30, 0.43, 0.78)
    cyan = (0.34, 0.85, 0.91)
    violet = (0.64, 0.52, 1.0)
    muted = (0.40, 0.45, 0.55)
    white = (1.0, 1.0, 1.0)
    receipt_number = f"PT-{payment.pk:08d}"
    paid_date = local_paid_at.strftime("%d %b %Y, %H:%M %Z") if local_paid_at else "Not available"
    amount = f"{payment.currency} {payment.amount_inr:,.2f}"

    draw_rect(0, 642, 612, 150, navy)
    draw_rect(54, 735, 30, 30, (0.10, 0.12, 0.24))
    commands.append(
        f"{cyan[0]:.3f} {cyan[1]:.3f} {cyan[2]:.3f} rg "
        "60 749 m 61.2 754 63 756 66 756 c 68 756 70 755.5 72 755.5 "
        "c 74 755.5 76 756 78 756 c 81 756 82.8 754 84 749 "
        "l 85 745 c 85.5 743 83.5 742 82 743 l 79.5 745 "
        "l 64.5 745 l 62 743 c 60.5 742 58.5 743 59 745 h f",
    )
    commands.append(
        f"{violet[0]:.3f} {violet[1]:.3f} {violet[2]:.3f} RG 1.4 w "
        "63 751 m 69 751 l 66 748 l 66 754 l S",
    )
    draw_rect(75, 750, 2, 2, white)
    draw_rect(79, 748, 2, 2, white)
    draw_rect(75, 746, 2, 2, white)
    draw_text(94, 744, "PLAY", size=17, bold=True, color=white, spacing=1.5)
    draw_text(145, 744, "TRACE", size=17, bold=True, color=violet, spacing=1.5)
    draw_text(54, 716, "PAYMENT RECEIPT", size=11, bold=True, color=(0.73, 0.80, 1.0))
    draw_text(54, 687, f"Receipt {receipt_number}", size=10, color=white)
    draw_text(54, 669, f"Issued {paid_date}", size=9, color=(0.83, 0.87, 0.94))
    draw_rect(500, 706, 58, 24, (0.12, 0.45, 0.33))
    draw_text(512, 714, "PAID", size=10, bold=True, color=white)

    draw_text(54, 605, "PURCHASE SUMMARY", size=9, bold=True, color=blue)
    draw_text(54, 580, "Purchased by", size=9, color=muted)
    draw_text(54, 562, payment.user.username, size=11, bold=True)
    draw_text(320, 580, "Payment date", size=9, color=muted)
    draw_text(320, 562, paid_date, size=10, bold=True)

    draw_rect(54, 505, 504, 32, (0.94, 0.96, 0.99))
    draw_text(68, 517, "ITEM", size=9, bold=True, color=muted)
    draw_text(455, 517, "AMOUNT", size=9, bold=True, color=muted)
    game_lines = textwrap.wrap(clean_text(payment.game.title), width=48) or ["Game purchase"]
    for index, line in enumerate(game_lines[:3]):
        draw_text(68, 480 - index * 16, line, size=11 if index == 0 else 10, bold=index == 0)
    draw_text(455, 480, amount, size=10, bold=True)

    total_y = 411 - max(0, len(game_lines[:3]) - 1) * 16
    draw_rule(total_y)
    draw_text(345, total_y - 29, "TOTAL PAID", size=10, bold=True)
    draw_text(455, total_y - 31, amount, size=13, bold=True, color=blue)
    draw_rule(total_y - 48)

    details_y = total_y - 82
    draw_text(54, details_y, "PAYMENT DETAILS", size=9, bold=True, color=blue)
    draw_text(54, details_y - 24, "Payment reference", size=9, color=muted)
    draw_text(54, details_y - 41, payment.razorpay_payment_id or "Not available", size=9)
    draw_text(320, details_y - 24, "Order reference", size=9, color=muted)
    draw_text(320, details_y - 41, payment.razorpay_order_id or "Not available", size=9)
    draw_rule(88)
    draw_text(54, 66, "Thank you for your purchase.", size=10, bold=True, color=navy)
    draw_text(54, 48, f"PlayTrace receipt {receipt_number}", size=8, color=muted)
    stream = "\n".join(commands).encode("ascii")

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R /F2 6 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
    ]
    pdf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for object_number, body in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{object_number} 0 obj\n".encode("ascii"))
        pdf.extend(body)
        pdf.extend(b"\nendobj\n")
    xref_offset = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    pdf.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    pdf.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n".encode("ascii"),
    )
    return bytes(pdf)


@role_required(User.Role.USER)
def payment_receipt(request, transaction_id):
    payment = _owned_transaction(request, transaction_id)
    if payment.status != PaymentTransaction.Status.PAID:
        return HttpResponse("A receipt is available after payment is confirmed.", status=404)
    response = HttpResponse(_receipt_pdf(payment), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="playtrace-receipt-{payment.pk}.pdf"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


@role_required(User.Role.USER)
def purchase_history(request):
    payments = PaymentTransaction.objects.filter(user=request.user).select_related(
        "game",
    ).order_by("-created_at")
    return render(request, "payments/history.html", {"payments": payments})


@csrf_exempt
@require_POST
def redirect_callback(request, transaction_id):
    """
    Razorpay redirect-mode callback. Razorpay POSTs payment data here after
    the user completes checkout on Razorpay's hosted page.

    Session cookies are NOT available here (SameSite=Lax blocks them on
    cross-domain POST redirects). Instead we authenticate via a signed token
    in the query string that was embedded in the callback_url at order creation.
    """
    signer = Signer(salt="razorpay-callback")
    token = request.GET.get("t", "")
    try:
        value = signer.unsign(token)
        txn_id_str, user_id_str = value.split(":", 1)
        if int(txn_id_str) != transaction_id:
            raise BadSignature("transaction_id mismatch")
        user_id = int(user_id_str)
    except (BadSignature, ValueError, TypeError):
        logger.warning("Invalid callback token for transaction_id=%s", transaction_id)
        return redirect("user:login")

    payment = get_object_or_404(
        PaymentTransaction.objects.select_related("game"),
        pk=transaction_id,
        user_id=user_id,
    )

    payment_id = request.POST.get("razorpay_payment_id", "")
    signature = request.POST.get("razorpay_signature", "")

    if not payment_id or not signature:
        try:
            if payment_id:
                reconcile_failed_payment(payment, payment_id)
            else:
                cancel_payment(payment)
        except (PaymentError, RazorpayConfigurationError):
            pass
        return redirect("payments:result", transaction_id=payment.pk)

    try:
        verify_and_finalize(payment, payment_id, signature)
    except (PaymentSignatureError, PaymentIntegrityError, PaymentUnavailable, RazorpayConfigurationError) as e:
        logger.warning("Redirect callback verification failed for transaction_id=%s: %s", payment.pk, e)

    return redirect("payments:result", transaction_id=payment.pk)


@csrf_exempt
@require_POST
def razorpay_webhook(request):
    signature = request.headers.get("X-Razorpay-Signature", "")
    event_id = request.headers.get("X-Razorpay-Event-Id", "")
    event_type = request.headers.get("X-Razorpay-Event", "")
    try:
        if not verify_webhook_signature(request.body, signature):
            return HttpResponse(status=400)
        result = process_webhook(event_id, event_type, request.body, request.body)
    except RazorpayConfigurationError:
        return HttpResponse(status=503)
    except PaymentIntegrityError:
        return HttpResponse(status=400)
    except PaymentUnavailable:
        return HttpResponse(status=503)
    except PaymentError:
        logger.exception("Unexpected Razorpay webhook processing failure")
        return HttpResponse(status=500)
    if result == "invalid":
        return HttpResponse(status=400)
    return JsonResponse({"status": result})
