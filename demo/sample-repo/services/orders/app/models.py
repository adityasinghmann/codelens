from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import List


@dataclass
class LineItem:
    sku: str
    quantity: int
    unit_price: Decimal

    def subtotal(self) -> Decimal:
        return self.unit_price * self.quantity


@dataclass
class Order:
    """A customer's order and its line items."""
    id: str
    customer_id: str
    items: List[LineItem] = field(default_factory=list)
    status: str = "pending"
    created_at: datetime = field(default_factory=datetime.utcnow)

    def total(self) -> Decimal:
        return sum((item.subtotal() for item in self.items), Decimal("0"))
