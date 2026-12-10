from decimal import Decimal

from ..config import load_settings
from ..net.http_client import HttpClient


def refund_order(charge_id: str, amount: Decimal, reason: str = "requested_by_customer") -> str:
    """Give money back for a charge, fully or partially."""
    client = HttpClient(load_settings().payment_provider_url)
    return client.post("/refunds", {"charge": charge_id, "amount": str(amount), "reason": reason})["id"]
