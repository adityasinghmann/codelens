from ..db.orders_repo import OrderRepository
from ..notifications.email import send_order_confirmation
from ..payments.charge import charge_card
from ..pricing.discounts import compute_total
from .middleware import log_requests, require_bearer_token

repo = OrderRepository()


@log_requests
@require_bearer_token
def create_order(request):
    """POST /orders - price the cart, charge the card, store the order, email a receipt."""
    order = repo.new_order(request.user["sub"], request.json["items"])
    total = compute_total(order, request.json.get("coupon"))
    charge_card(order.id, total, request.json["payment_token"])
    repo.insert(order)
    send_order_confirmation(order)
    return {"id": order.id, "total": str(total)}, 201


@log_requests
@require_bearer_token
def get_order(request, order_id: str):
    """GET /orders/<id> - only the owner may read an order."""
    order = repo.find_by_id(order_id)
    if order is None or order.customer_id != request.user["sub"]:
        return {"error": "not found"}, 404
    return order.__dict__, 200


@log_requests
@require_bearer_token
def list_orders(request):
    """GET /orders - the caller's orders, newest first, paginated."""
    page = int(request.args.get("page", 1))
    return {"orders": repo.list_for_customer(request.user["sub"], page=page)}, 200
