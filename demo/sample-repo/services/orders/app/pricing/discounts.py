from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

COUPONS = {"WELCOME10": Decimal("0.10"), "VIP25": Decimal("0.25")}
TAX_RATE = Decimal("0.08")


def apply_coupon(amount: Decimal, code: Optional[str]) -> Decimal:
    """Take a percentage off for a known coupon code; unknown codes change nothing."""
    rate = COUPONS.get((code or "").upper(), Decimal("0"))
    return amount * (1 - rate)


def compute_total(order, coupon: Optional[str] = None) -> Decimal:
    """Order total after discount plus sales tax, rounded to cents."""
    discounted = apply_coupon(order.total(), coupon)
    return (discounted * (1 + TAX_RATE)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
