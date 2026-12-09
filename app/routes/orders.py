"""Buyer order routes: checkout (cash on delivery), history, cancel.

Mounted at ``/api/orders``. One checkout produces one order *per seller*.
"""
import secrets
from urllib.parse import urlparse

from flask import Blueprint, current_app, g, jsonify, request

from ..auth import login_required, role_required
from ..db import get_db
from ..notifications import notify_new_order, notify_status_change
from ..utils import ApiError, get_str, json_body, oid, serialize, utcnow
from .auth import _address

bp = Blueprint("orders", __name__, url_prefix="/api/orders")

FULFILLMENTS = ("delivery", "pickup")
ORDER_STATUSES = ("placed", "confirmed", "shipped", "ready_for_pickup", "delivered", "cancelled")

# status -> statuses it may move to. The fulfilment-specific step is resolved in next_statuses().
_TRANSITIONS = {
    "placed": ["confirmed", "cancelled"],
    "confirmed": ["shipped", "ready_for_pickup", "cancelled"],
    "shipped": ["delivered", "cancelled"],
    "ready_for_pickup": ["delivered", "cancelled"],
    "delivered": [],
    "cancelled": [],
}


def tracking_url(tracking: str) -> str:
    """Return ``tracking`` as a safe http(s) link, or ``""`` when it is a plain tracking number."""
    value = tracking.strip()
    if value.lower().startswith("www."):
        value = "https://" + value
    if "://" not in value:
        return ""
    parts = urlparse(value)
    if parts.scheme not in ("http", "https") or not parts.netloc or " " in value:
        raise ApiError("Tracking link must be a valid http(s) URL, or just enter the tracking number")
    return value


def next_statuses(order: dict) -> list[str]:
    """Statuses the seller may move ``order`` to (respecting delivery vs pickup)."""
    out = list(_TRANSITIONS[order["status"]])
    drop = "ready_for_pickup" if order["fulfillment"] == "delivery" else "shipped"
    return [s for s in out if s != drop]


def restock(order: dict) -> None:
    """Return the stock of every line in ``order`` to inventory."""
    db = get_db()
    for item in order["items"]:
        db.products.update_one({"_id": item["product_id"]}, {"$inc": {"stock": item["quantity"]}})


def apply_status(order: dict, new_status: str, actor: dict, note: str = "", tracking: str = "") -> dict:
    """Move ``order`` to ``new_status`` after validating the transition.

    ``tracking`` (number or URL) is stored when the order is ``shipped``.

    Side effects: ``delivered`` marks the cash payment as collected and bumps
    product ``sold_count``; ``cancelled`` restocks. Returns the updated order.
    """
    if new_status not in next_statuses(order):
        raise ApiError(f"Cannot move order from '{order['status']}' to '{new_status}'", 409)
    db = get_db()
    now = utcnow()
    update = {"$set": {"status": new_status, "updated_at": now},
              "$push": {"status_history": {"status": new_status, "at": now, "by": actor["_id"], "note": note}}}
    if new_status == "shipped":
        update["$set"].update({"tracking": tracking, "tracking_url": tracking_url(tracking), "shipped_at": now})
        update["$push"]["status_history"]["note"] = f"Tracking: {tracking}"
    if new_status == "cancelled":
        update["$set"].update({"cancel_reason": note, "cancelled_by": "buyer" if actor["_id"] == order["buyer_id"] else "store"})
    if new_status == "delivered":
        update["$set"].update({"payment.status": "paid", "payment.paid_at": now})
        for item in order["items"]:
            db.products.update_one({"_id": item["product_id"]}, {"$inc": {"sold_count": item["quantity"]}})
    # Guard against concurrent updates: only transition from the status we validated.
    res = db.orders.update_one({"_id": order["_id"], "status": order["status"]}, update)
    if res.matched_count == 0:
        raise ApiError("Order was modified by someone else, please retry", 409)
    if new_status == "cancelled":
        restock(order)
    notify_status_change(order, new_status, actor, note, tracking)
    return db.orders.find_one({"_id": order["_id"]})


def present_order(order: dict, viewer: dict) -> dict:
    """Serialise an order for ``viewer``; sellers also get their allowed next statuses."""
    data = serialize(order)
    if viewer["_id"] == order["seller_id"]:
        data["next_statuses"] = next_statuses(order)
    return data


@bp.post("/checkout")
@role_required("buyer")
def checkout():
    """Turn the cart into orders (one per seller). Payment: cash on delivery only.

    Body: ``fulfillment`` (``"delivery"|"pickup"`` or ``{seller_id: method}``),
    ``payment_method`` (``"cod"``), ``delivery_address`` (required for delivery),
    ``phone``, ``notes``.
    """
    data = json_body()
    method = str(data.get("payment_method", "cod")).lower()
    if method not in current_app.config["SUPPORTED_PAYMENT_METHODS"]:
        raise ApiError("Only cash on delivery ('cod') is currently supported")

    db = get_db()
    cart = db.carts.find_one({"user_id": g.user["_id"]})
    if not cart or not cart["items"]:
        raise ApiError("Your cart is empty")
    products = {p["_id"]: p for p in db.products.find({"_id": {"$in": [i["product_id"] for i in cart["items"]]}})}

    by_seller: dict = {}
    for item in cart["items"]:
        p = products.get(item["product_id"])
        if not p or not p["is_active"]:
            raise ApiError("An item in your cart is no longer available. Please review your cart.", 409)
        if p["seller_id"] == g.user["_id"]:
            raise ApiError("You cannot buy your own product")
        by_seller.setdefault(p["seller_id"], []).append((p, item["quantity"]))

    requested = data.get("fulfillment", "delivery")
    choices: dict = {}
    for sid in by_seller:
        choice = requested.get(str(sid)) if isinstance(requested, dict) else requested
        if choice not in FULFILLMENTS:
            raise ApiError("Choose 'delivery' or 'pickup' for each seller's items")
        flag = "delivery_available" if choice == "delivery" else "pickup_available"
        bad = [p["title"] for p, _ in by_seller[sid] if not p[flag]]
        if bad:
            raise ApiError(f"{', '.join(bad)} not available for {choice}", 409)
        choices[sid] = choice

    address = None
    if "delivery" in choices.values():
        raw = data.get("delivery_address")
        if not isinstance(raw, dict):
            raise ApiError("'delivery_address' is required for delivery orders")
        address = _address(raw)
    phone = get_str(data, "phone", min_len=7, max_len=20) if not address else address["phone"]
    notes = get_str(data, "notes", required=False, max_len=500, default="")

    # Reserve stock atomically per line; undo on any failure (no multi-doc transactions needed).
    reserved: list[tuple] = []
    try:
        for plist in by_seller.values():
            for p, qty in plist:
                ok = db.products.find_one_and_update(
                    {"_id": p["_id"], "is_active": True, "stock": {"$gte": qty}}, {"$inc": {"stock": -qty}})
                if not ok:
                    raise ApiError(f"'{p['title']}' does not have enough stock", 409)
                reserved.append((p["_id"], qty))
    except Exception:
        for pid, qty in reserved:
            db.products.update_one({"_id": pid}, {"$inc": {"stock": qty}})
        raise

    now = utcnow()
    orders = []
    for sid, plist in by_seller.items():
        fulfillment = choices[sid]
        items = [{"product_id": p["_id"], "title": p["title"], "price": p["price"], "quantity": q,
                  "image": (p.get("images") or [""])[0], "line_total": round(p["price"] * q, 2)} for p, q in plist]
        subtotal = round(sum(i["line_total"] for i in items), 2)
        fee = max(p.get("delivery_fee", 0.0) for p, _ in plist) if fulfillment == "delivery" else 0.0
        orders.append({
            "order_number": f"ORD-{now:%y%m%d}-{secrets.token_hex(3).upper()}",
            "buyer_id": g.user["_id"], "buyer_name": g.user["name"], "buyer_phone": phone,
            "seller_id": sid, "seller_name": plist[0][0].get("seller_name", ""),
            "items": items, "subtotal": subtotal, "delivery_fee": fee, "total": round(subtotal + fee, 2),
            "fulfillment": fulfillment,
            "delivery_address": address if fulfillment == "delivery" else None,
            "pickup_address": plist[0][0].get("pickup_address", "") if fulfillment == "pickup" else None,
            "payment": {"method": "cod", "status": "pending", "paid_at": None},
            "status": "placed", "notes": notes,
            "status_history": [{"status": "placed", "at": now, "by": g.user["_id"], "note": ""}],
            "created_at": now, "updated_at": now,
        })
    try:
        ids = db.orders.insert_many(orders).inserted_ids
    except Exception:
        for pid, qty in reserved:
            db.products.update_one({"_id": pid}, {"$inc": {"stock": qty}})
        raise
    for o, i in zip(orders, ids):
        o["_id"] = i
    db.carts.delete_one({"user_id": g.user["_id"]})
    for o in orders:
        notify_new_order(o)
    return jsonify(orders=serialize(orders), message="Order placed. Pay cash on delivery/pickup."), 201


@bp.get("")
@role_required("buyer")
def my_orders():
    """List the buyer's orders, newest first. Optional ``status`` filter."""
    flt = {"buyer_id": g.user["_id"]}
    if request.args.get("status"):
        if request.args["status"] not in ORDER_STATUSES:
            raise ApiError("Unknown status")
        flt["status"] = request.args["status"]
    return jsonify(orders=serialize(list(get_db().orders.find(flt).sort("created_at", -1).limit(200))))


@bp.get("/<order_id>")
@login_required
def get_order(order_id):
    """Return an order. Visible to its buyer and its seller only."""
    order = get_db().orders.find_one({"_id": oid(order_id, "order id")})
    if not order or g.user["_id"] not in (order["buyer_id"], order["seller_id"]):
        raise ApiError("Order not found", 404)
    data = present_order(order, g.user)
    if g.user["_id"] == order["seller_id"]:
        _add_seller_details(data, order)
    return jsonify(order=data)


def _add_seller_details(data: dict, order: dict) -> None:
    """Attach buyer contact details and live inventory status to a seller's order view."""
    db = get_db()
    buyer = db.users.find_one({"_id": order["buyer_id"]}) or {}
    data["buyer"] = {"name": order["buyer_name"], "username": buyer.get("username", ""),
                     "email": buyer.get("email", ""), "phone": order["buyer_phone"]}
    stock = {p["_id"]: p["stock"] for p in db.products.find(
        {"_id": {"$in": [i["product_id"] for i in order["items"]]}}, {"stock": 1})}
    threshold = current_app.config["LOW_STOCK_THRESHOLD"]
    for item, raw in zip(data["items"], order["items"]):
        cur = stock.get(raw["product_id"])
        item["current_stock"] = cur
        item["stock_status"] = ("removed" if cur is None else "out_of_stock" if cur == 0
                                else "low_stock" if cur <= threshold else "in_stock")


@bp.post("/<order_id>/cancel")
@role_required("buyer")
def cancel_order(order_id):
    """Buyer cancels an order that has not yet left the seller (placed/confirmed)."""
    order = get_db().orders.find_one({"_id": oid(order_id, "order id"), "buyer_id": g.user["_id"]})
    if not order:
        raise ApiError("Order not found", 404)
    if order["status"] not in ("placed", "confirmed"):
        raise ApiError("Only orders that are not yet shipped/ready can be cancelled", 409)
    updated = apply_status(order, "cancelled", g.user, "Cancelled by buyer")
    return jsonify(order=present_order(updated, g.user))
