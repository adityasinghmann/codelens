from decimal import Decimal

from ..config import load_settings
from ..net.http_client import HttpClient


class PaymentDeclined(Exception):
    pass


def charge_card(order_id: str, amount: Decimal, payment_token: str) -> str:
    """
    Charge the customer's card through the payment provider.

    The order id is the idempotency key, so a retried request can never charge
    the same order twice.
    """
    client = HttpClient(load_settings().payment_provider_url)
    result = client.post("/charges", {"amount": str(amount), "source": payment_token},
                         headers={"Idempotency-Key": order_id})
    if result.get("status") != "succeeded":
        raise PaymentDeclined(result.get("decline_code", "declined"))
    return result["id"]
