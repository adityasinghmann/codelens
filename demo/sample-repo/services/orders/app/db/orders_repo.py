import uuid
from typing import List, Optional

from ..models import LineItem, Order
from .connection import get_connection


class OrderRepository:
    """Reads and writes orders in the database."""

    def new_order(self, customer_id: str, items) -> Order:
        return Order(id=str(uuid.uuid4()), customer_id=customer_id,
                     items=[LineItem(**item) for item in items])

    def insert(self, order: Order) -> None:
        conn = get_connection()
        with conn:
            conn.execute("INSERT INTO orders (id, customer_id, status) VALUES (?, ?, ?)",
                         (order.id, order.customer_id, order.status))

    def find_by_id(self, order_id: str) -> Optional[Order]:
        row = get_connection().execute(
            "SELECT id, customer_id, status FROM orders WHERE id = ?", (order_id,)).fetchone()
        return Order(id=row[0], customer_id=row[1], status=row[2]) if row else None

    def list_for_customer(self, customer_id: str, page: int = 1, per_page: int = 20) -> List[dict]:
        """One page of a customer's orders, newest first."""
        rows = get_connection().execute(
            "SELECT id, status, created_at FROM orders WHERE customer_id = ? "
            "ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (customer_id, per_page, (page - 1) * per_page)).fetchall()
        return [{"id": r[0], "status": r[1], "created_at": r[2]} for r in rows]
