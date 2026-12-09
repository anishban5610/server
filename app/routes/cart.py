"""Buyer shopping cart (stored server-side). Mounted at ``/api/cart``."""
from flask import Blueprint, g, jsonify

from ..auth import role_required
from ..db import get_db
from ..utils import ApiError, get_num, json_body, oid, serialize, utcnow

bp = Blueprint("cart", __name__, url_prefix="/api/cart")

MAX_QTY_PER_ITEM = 99


def build_cart_view(user_id) -> dict:
    """Return the cart grouped by seller, with live prices/stock and fulfilment options.

    Each group (one future order) has ``delivery_available`` / ``pickup_available``
    flags that are true only when *every* item of that seller supports the option.
    """
    db = get_db()
    cart = db.carts.find_one({"user_id": user_id}) or {"items": []}
    products = {p["_id"]: p for p in db.products.find({"_id": {"$in": [i["product_id"] for i in cart["items"]]}})}
    groups: dict = {}
    for item in cart["items"]:
        p = products.get(item["product_id"])
        if not p:
            continue
        available = p["is_active"] and p["stock"] >= item["quantity"]
        g_ = groups.setdefault(p["seller_id"], {
            "seller_id": p["seller_id"], "seller_name": p.get("seller_name", ""), "items": [],
            "subtotal": 0.0, "delivery_available": True, "pickup_available": True,
            "delivery_fee": 0.0, "pickup_address": p.get("pickup_address", "")})
        g_["items"].append({"product": p, "quantity": item["quantity"], "line_total": round(p["price"] * item["quantity"], 2),
                            "available": available})
        g_["subtotal"] = round(g_["subtotal"] + p["price"] * item["quantity"], 2)
        g_["delivery_available"] &= p["delivery_available"]
        g_["pickup_available"] &= p["pickup_available"]
        g_["delivery_fee"] = max(g_["delivery_fee"], p.get("delivery_fee", 0.0))
    group_list = list(groups.values())
    return serialize({
        "groups": group_list,
        "item_count": sum(i["quantity"] for gr in group_list for i in gr["items"]),
        "subtotal": round(sum(gr["subtotal"] for gr in group_list), 2),
        "has_unavailable": any(not i["available"] for gr in group_list for i in gr["items"]),
    })


@bp.get("")
@role_required("buyer")
def get_cart():
    """Return the buyer's cart (see :func:`build_cart_view`)."""
    return jsonify(cart=build_cart_view(g.user["_id"]))


@bp.post("/items")
@role_required("buyer")
def add_item():
    """Add ``quantity`` (default 1) of ``product_id`` to the cart (increments if present)."""
    data = json_body()
    pid = oid(data.get("product_id"), "product_id")
    qty = get_num(data, "quantity", required=False, minimum=1, maximum=MAX_QTY_PER_ITEM, integer=True, default=1)
    db = get_db()
    product = db.products.find_one({"_id": pid, "is_active": True})
    if not product:
        raise ApiError("Product not found", 404)
    if product["seller_id"] == g.user["_id"]:
        raise ApiError("You cannot buy your own product")
    cart = db.carts.find_one({"user_id": g.user["_id"]}) or {"items": []}
    existing = next((i for i in cart["items"] if i["product_id"] == pid), None)
    new_qty = (existing["quantity"] if existing else 0) + qty
    if new_qty > product["stock"]:
        raise ApiError(f"Only {product['stock']} in stock", 409)
    _set_quantity(g.user["_id"], pid, min(new_qty, MAX_QTY_PER_ITEM))
    return jsonify(cart=build_cart_view(g.user["_id"])), 201


@bp.put("/items/<product_id>")
@role_required("buyer")
def set_item(product_id):
    """Set the quantity of a cart line (``quantity`` 0 removes it)."""
    pid = oid(product_id, "product id")
    qty = get_num(json_body(), "quantity", minimum=0, maximum=MAX_QTY_PER_ITEM, integer=True)
    if qty:
        product = get_db().products.find_one({"_id": pid, "is_active": True})
        if not product:
            raise ApiError("Product not found", 404)
        if qty > product["stock"]:
            raise ApiError(f"Only {product['stock']} in stock", 409)
    _set_quantity(g.user["_id"], pid, qty)
    return jsonify(cart=build_cart_view(g.user["_id"]))


@bp.delete("/items/<product_id>")
@role_required("buyer")
def remove_item(product_id):
    """Remove a product from the cart."""
    _set_quantity(g.user["_id"], oid(product_id, "product id"), 0)
    return jsonify(cart=build_cart_view(g.user["_id"]))


@bp.delete("")
@role_required("buyer")
def clear_cart():
    """Empty the cart."""
    get_db().carts.delete_one({"user_id": g.user["_id"]})
    return jsonify(cart=build_cart_view(g.user["_id"]))


def _set_quantity(user_id, pid, qty: int) -> None:
    db = get_db()
    cart = db.carts.find_one({"user_id": user_id}) or {"user_id": user_id, "items": []}
    items = [i for i in cart["items"] if i["product_id"] != pid]
    if qty > 0:
        items.append({"product_id": pid, "quantity": qty})
    db.carts.update_one({"user_id": user_id}, {"$set": {"items": items, "updated_at": utcnow()}}, upsert=True)
