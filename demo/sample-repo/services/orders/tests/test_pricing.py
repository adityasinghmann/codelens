from decimal import Decimal

from app.models import LineItem, Order
from app.pricing.discounts import compute_total


def test_coupon_then_tax():
    order = Order(id="1", customer_id="c", items=[LineItem("a", 2, Decimal("10"))])
    assert compute_total(order, "WELCOME10") == Decimal("19.44")
