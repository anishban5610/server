"""Seller console: inventory CRUD, incoming orders, stats. Mounted at ``/api/seller``."""
from flask import Blueprint, current_app, g, jsonify, request

from ..auth import role_required
from ..db import get_db
from ..utils import ApiError, get_bool, get_num, get_str, get_str_list, json_body, oid, serialize, utcnow
from .orders import ORDER_STATUSES, apply_status, present_order

bp = Blueprint("seller", __name__, url_prefix="/api/seller")


def parse_product(data: dict, partial: bool = False) -> dict:
    """Validate a product payload; with ``partial=True`` only supplied keys are returned."""
    out: dict = {}

    def want(key):
        return not partial or key in data

    if want("title"):
        out["title"] = get_str(data, "title", min_len=2, max_len=150)
        out["title_lower"] = out["title"].lower()
    if want("description"):
        out["description"] = get_str(data, "description", required=False, max_len=5000, default="")
    if want("price"):
        out["price"] = get_num(data, "price", minimum=0.01, maximum=10_000_000)
    if want("category"):
        out["category"] = get_str(data, "category", max_len=60)
    if want("stock"):
        out["stock"] = get_num(data, "stock", minimum=0, maximum=1_000_000, integer=True)
    if want("tags"):
        out["tags"] = [t.lower() for t in get_str_list(data, "tags", max_items=15, max_len=40)]
    if want("images"):
        out["images"] = get_str_list(data, "images", max_items=8, max_len=500)
    if want("delivery_available"):
        out["delivery_available"] = get_bool(data, "delivery_available", True)
    if want("pickup_available"):
        out["pickup_available"] = get_bool(data, "pickup_available", False)
    if want("pickup_address"):
        out["pickup_address"] = get_str(data, "pickup_address", required=False, max_len=300, default="")
    if want("delivery_fee"):
        out["delivery_fee"] = get_num(data, "delivery_fee", required=False, minimum=0, maximum=100000, default=0.0)
    if want("is_active"):
        out["is_active"] = get_bool(data, "is_active", True)
    return out


def _default_pickup(product: dict) -> None:
    """Pickup happens at the store unless an address is given."""
    if product.get("pickup_available") and not product.get("pickup_address"):
        product["pickup_address"] = current_app.config["STORE_ADDRESS"]


def _check_fulfillment(product: dict) -> None:
    if not product["delivery_available"] and not product["pickup_available"]:
        raise ApiError("Enable at least one of delivery or pickup")
    if product["pickup_available"] and not product.get("pickup_address"):
        raise ApiError("'pickup_address' is required when pickup is available")


@bp.get("/products")
@role_required("admin")
def my_products():
    """List the seller's products, including inactive ones."""
    items = get_db().products.find({"seller_id": g.user["_id"]}).sort("created_at", -1)
    return jsonify(items=serialize(list(items)))


@bp.post("/products")
@role_required("admin")
def create_product():
    """Create a product listing."""
    product = parse_product(json_body())
    product.setdefault("is_active", True)
    _default_pickup(product)
    _check_fulfillment(product)
    now = utcnow()
    # Every admin sells for the one configured store.
    product.update(seller_id=g.user["_id"], seller_name=current_app.config["STORE_NAME"],
                   city=current_app.config["STORE_CITY"],
                   rating_avg=0.0, rating_count=0, sold_count=0, created_at=now, updated_at=now)
    product["_id"] = get_db().products.insert_one(product).inserted_id
    return jsonify(product=serialize(product)), 201


def _own_product(product_id) -> dict:
    product = get_db().products.find_one({"_id": oid(product_id, "product id"), "seller_id": g.user["_id"]})
    if not product:
        raise ApiError("Product not found", 404)
    return product


@bp.get("/products/<product_id>")
@role_required("admin")
def get_my_product(product_id):
    """Return one of the seller's own products."""
    return jsonify(product=serialize(_own_product(product_id)))


@bp.patch("/products/<product_id>")
@role_required("admin")
def update_product(product_id):
    """Partially update a product (any field accepted by creation)."""
    product = _own_product(product_id)
    updates = parse_product(json_body(), partial=True)
    if not updates:
        raise ApiError("Nothing to update")
    merged = {**product, **updates}
    _default_pickup(merged)
    if merged.get("pickup_address") != product.get("pickup_address"):
        updates["pickup_address"] = merged["pickup_address"]
    _check_fulfillment(merged)
    updates["updated_at"] = utcnow()
    db = get_db()
    db.products.update_one({"_id": product["_id"]}, {"$set": updates})
    return jsonify(product=serialize(db.products.find_one({"_id": product["_id"]})))


@bp.delete("/products/<product_id>")
@role_required("admin")
def delete_product(product_id):
    """Remove a listing. It is deactivated (kept for order history), not erased."""
    product = _own_product(product_id)
    get_db().products.update_one({"_id": product["_id"]}, {"$set": {"is_active": False, "updated_at": utcnow()}})
    return jsonify(message="Product removed from the store")


@bp.get("/orders")
@role_required("admin")
def seller_orders():
    """List orders containing this seller's products. Optional ``status`` filter."""
    flt = {"seller_id": g.user["_id"]}
    if request.args.get("status"):
        if request.args["status"] not in ORDER_STATUSES:
            raise ApiError("Unknown status")
        flt["status"] = request.args["status"]
    orders = get_db().orders.find(flt).sort("created_at", -1).limit(300)
    return jsonify(orders=[present_order(o, g.user) for o in orders])


@bp.patch("/orders/<order_id>/status")
@role_required("admin")
def update_order_status(order_id):
    """Advance an order. Body: ``{"status", "note"?, "tracking"?}`` (tracking is required for ``shipped``)."""
    data = json_body()
    status = get_str(data, "status")
    note = get_str(data, "note", required=False, max_len=300, default="")
    order = get_db().orders.find_one({"_id": oid(order_id, "order id"), "seller_id": g.user["_id"]})
    if not order:
        raise ApiError("Order not found", 404)
    tracking = get_str(data, "tracking", required=False, max_len=300, default="")
    if status == "shipped" and not tracking:
        raise ApiError("A tracking number or tracking link is required to mark an order as shipped")
    if status == "cancelled" and order["status"] != "placed" and len(note) < 3:
        raise ApiError("A reason is required when cancelling an order you already confirmed")
    return jsonify(order=present_order(apply_status(order, status, g.user, note, tracking), g.user))


@bp.get("/stats")
@role_required("admin")
def stats():
    """Dashboard numbers: product counts, low stock, orders by status, revenue."""
    db = get_db()
    sid = g.user["_id"]
    threshold = current_app.config["LOW_STOCK_THRESHOLD"]
    products = list(db.products.find({"seller_id": sid, "is_active": True}, {"stock": 1, "title": 1}))
    orders = list(db.orders.find({"seller_id": sid}, {"status": 1, "total": 1}))
    by_status = {s: 0 for s in ORDER_STATUSES}
    for o in orders:
        by_status[o["status"]] += 1
    return jsonify(
        active_products=len(products),
        out_of_stock=sum(1 for p in products if p["stock"] == 0),
        low_stock=[{"id": str(p["_id"]), "title": p["title"], "stock": p["stock"]}
                   for p in products if 0 < p["stock"] <= threshold],
        orders_by_status=by_status,
        revenue_collected=round(sum(o["total"] for o in orders if o["status"] == "delivered"), 2),
        cash_pending=round(sum(o["total"] for o in orders if o["status"] not in ("delivered", "cancelled")), 2),
    )
