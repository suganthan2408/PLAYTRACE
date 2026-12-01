import base64
import json
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from django.conf import settings


RAZORPAY_API_URL = "https://api.razorpay.com/v1"


class RazorpayConfigurationError(Exception):
    pass


class RazorpayServiceError(Exception):
    pass


def ensure_configured():
    if not settings.RAZORPAY_TEST_MODE:
        raise RazorpayConfigurationError("Razorpay Test Mode must be explicitly enabled.")
    if not settings.RAZORPAY_KEY_ID or not settings.RAZORPAY_KEY_SECRET:
        raise RazorpayConfigurationError("Razorpay Test Mode credentials are not configured.")
    if not settings.RAZORPAY_KEY_ID.startswith("rzp_test_"):
        raise RazorpayConfigurationError("Only Razorpay Test Mode key IDs are supported.")


def _request(method, endpoint, payload=None):
    ensure_configured()
    credentials = f"{settings.RAZORPAY_KEY_ID}:{settings.RAZORPAY_KEY_SECRET}".encode("utf-8")
    headers = {
        "Authorization": f"Basic {base64.b64encode(credentials).decode('ascii')}",
        "Accept": "application/json",
    }
    data = None
    if payload is not None:
        data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = Request(f"{RAZORPAY_API_URL}/{endpoint}", data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=10) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise RazorpayServiceError(f"Razorpay API returned HTTP {exc.code}.") from None
    except (URLError, TimeoutError, OSError):
        raise RazorpayServiceError("Razorpay API could not be reached.") from None
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RazorpayServiceError("Razorpay API returned an invalid response.") from None
    if not isinstance(result, dict):
        raise RazorpayServiceError("Razorpay API returned an invalid response.")
    return result


def create_order(amount_paise, receipt):
    return _request(
        "POST",
        "orders",
        {"amount": amount_paise, "currency": "INR", "receipt": receipt},
    )


def fetch_payment(payment_id):
    return _request("GET", f"payments/{quote(payment_id, safe='')}")
