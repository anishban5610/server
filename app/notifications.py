"""In-app notifications (stored in the ``notifications`` collection)."""
from .db import get_db
from .realtime import hub
from .utils import serialize, utcnow

# Buyer-facing text for each status an order can move to.
_BUYER_TEXT = {
    "confirmed": "was confirmed by the store.",
    "ready_for_pickup": "is ready for pickup.",
    "delivered": "was delivered. Thanks for shopping!",
}


def notify(user_id, kind: str, message: str, order: dict | None = None) -> None:
    """Create an unread notification for ``user_id`` (optionally linked to ``order``)."""
    doc = {
        "user_id": user_id, "type": kind, "message": message, "read": False, "created_at": utcnow(),
        "order_id": order["_id"] if order else None,
        "order_number": order["order_number"] if order else None,
    }
    doc["_id"] = get_db().notifications.insert_one(doc).inserted_id
    hub.publish(user_id, {"type": "notification", "notification": serialize(doc)})  # instant push


def notify_new_order(order: dict) -> None:
    """Tell the seller someone bought something."""
    items = sum(i["quantity"] for i in order["items"])
    notify(order["seller_id"], "order_placed",
           f"New order {order['order_number']} from {order['buyer_name']}: {items} item(s), ${order['total']:.2f} "
           f"({order['fulfillment']}).", order)


def notify_status_change(order: dict, new_status: str, actor: dict, note: str = "", tracking: str = "") -> None:
    """Tell the other party about a status change made by ``actor``."""
    num = order["order_number"]
    if new_status == "cancelled":
        if actor["_id"] == order["buyer_id"]:
            notify(order["seller_id"], "order_cancelled", f"Order {num} was cancelled by {order['buyer_name']}.", order)
        else:
            reason = f" Reason: {note}" if note else ""
            notify(order["buyer_id"], "order_cancelled", f"Your order {num} was cancelled by the store.{reason}", order)
    elif new_status == "shipped":
        notify(order["buyer_id"], "order_shipped", f"Your order {num} has been shipped. Tracking: {tracking}", order)
    elif new_status in _BUYER_TEXT:
        notify(order["buyer_id"], f"order_{new_status}", f"Your order {num} {_BUYER_TEXT[new_status]}", order)
