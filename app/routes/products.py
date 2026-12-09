"""Public catalogue routes: search/sort/filter, detail, categories, reviews.

Mounted at ``/api/products``.
"""
import math
import re

from flask import Blueprint, g, jsonify, request

from ..auth import role_required
from ..db import get_db
from ..utils import ApiError, get_num, get_str, json_body, oid, query_float, query_int, serialize, utcnow

bp = Blueprint("products", __name__, url_prefix="/api/products")

# sort key -> list of (field, direction)
SORTS = {
    "newest": [("created_at", -1)],
    "oldest": [("created_at", 1)],
    "price_asc": [("price", 1)],
    "price_desc": [("price", -1)],
    "name_asc": [("title_lower", 1)],
    "name_desc": [("title_lower", -1)],
    "rating": [("rating_avg", -1), ("rating_count", -1)],
    "popularity": [("sold_count", -1)],
}
FULFILLMENT_FIELDS = {"delivery": "delivery_available", "pickup": "pickup_available"}


def _ci_exact(value: str) -> dict:
    return {"$regex": f"^{re.escape(value.strip())}$", "$options": "i"}


def build_product_filter(args) -> dict:
    """Translate query-string arguments into a MongoDB filter. See APIS.md."""
    conditions: list[dict] = [{"is_active": True}]

    q = (args.get("q") or "").strip()
    if q:
        for token in q.split()[:8]:  # every word must match somewhere
            rx = {"$regex": re.escape(token), "$options": "i"}
            conditions.append({"$or": [{"title": rx}, {"description": rx}, {"tags": rx},
                                       {"category": rx}, {"seller_name": rx}]})
    if args.get("category"):
        conditions.append({"category": _ci_exact(args["category"])})
    if args.get("city"):
        conditions.append({"city": _ci_exact(args["city"])})
    if args.get("seller_id"):
        conditions.append({"seller_id": oid(args["seller_id"], "seller_id")})
    if args.get("tag"):
        conditions.append({"tags": _ci_exact(args["tag"])})

    price: dict = {}
    if (lo := query_float("min_price")) is not None:
        price["$gte"] = lo
    if (hi := query_float("max_price")) is not None:
        price["$lte"] = hi
    if price:
        conditions.append({"price": price})

    if (args.get("in_stock") or "").lower() in ("1", "true", "yes"):
        conditions.append({"stock": {"$gt": 0}})
    if (rating := query_float("min_rating")) is not None:
        conditions.append({"rating_avg": {"$gte": rating}})

    fulfillment = (args.get("fulfillment") or "any").lower()
    if fulfillment in FULFILLMENT_FIELDS:
        conditions.append({FULFILLMENT_FIELDS[fulfillment]: True})
    elif fulfillment != "any":
        raise ApiError("'fulfillment' must be 'delivery', 'pickup' or 'any'")

    return {"$and": conditions}


@bp.get("")
def list_products():
    """Search products. Returns ``{items, page, limit, total, pages}``."""
    sort = request.args.get("sort", "newest")
    if sort not in SORTS:
        raise ApiError(f"'sort' must be one of: {', '.join(SORTS)}")
    page = query_int("page", 1, 1, 100000)
    limit = query_int("limit", 12, 1, 100)

    coll = get_db().products
    flt = build_product_filter(request.args)
    total = coll.count_documents(flt)
    cursor = coll.find(flt).sort(SORTS[sort] + [("_id", 1)]).skip((page - 1) * limit).limit(limit)
    return jsonify(items=serialize(list(cursor)), page=page, limit=limit, total=total,
                   pages=max(1, math.ceil(total / limit)), sort=sort)


@bp.get("/categories")
def categories():
    """List active categories with product counts, plus cities and price range."""
    products = list(get_db().products.find({"is_active": True},
                                           {"category": 1, "city": 1, "price": 1}))
    counts: dict[str, int] = {}
    cities: set[str] = set()
    for p in products:
        counts[p["category"]] = counts.get(p["category"], 0) + 1
        if p.get("city"):
            cities.add(p["city"])
    prices = [p["price"] for p in products]
    return jsonify(categories=[{"name": k, "count": v} for k, v in sorted(counts.items())],
                   cities=sorted(cities),
                   price_range={"min": min(prices, default=0), "max": max(prices, default=0)})


@bp.get("/<product_id>")
def get_product(product_id):
    """Return one product (inactive products are hidden)."""
    product = get_db().products.find_one({"_id": oid(product_id, "product id"), "is_active": True})
    if not product:
        raise ApiError("Product not found", 404)
    return jsonify(product=serialize(product))


@bp.get("/<product_id>/reviews")
def list_reviews(product_id):
    """Return reviews for a product, newest first."""
    pid = oid(product_id, "product id")
    reviews = get_db().reviews.find({"product_id": pid}).sort("created_at", -1).limit(100)
    return jsonify(reviews=serialize(list(reviews)))


@bp.get("/my-reviews")
@role_required("buyer")
def my_reviews():
    """The caller's own reviews (one per product), so the UI can show/edit them."""
    return jsonify(reviews=serialize(list(get_db().reviews.find({"user_id": g.user["_id"]}))))


@bp.post("/<product_id>/reviews")
@role_required("buyer")
def add_review(product_id):
    """Create the caller's review, or edit it if one exists (one review per buyer per product).

    Requires a delivered order containing the product. Returns the saved review.
    """
    pid = oid(product_id, "product id")
    data = json_body()
    rating = get_num(data, "rating", minimum=1, maximum=5, integer=True)
    comment = get_str(data, "comment", required=False, max_len=2000, default="")
    db = get_db()
    if not db.products.find_one({"_id": pid}):
        raise ApiError("Product not found", 404)
    bought = db.orders.find_one({"buyer_id": g.user["_id"], "status": "delivered", "items.product_id": pid})
    if not bought:
        raise ApiError("You can only review products from delivered orders", 403)
    now = utcnow()
    existing = db.reviews.find_one({"product_id": pid, "user_id": g.user["_id"]}, {"_id": 1})
    db.reviews.update_one({"product_id": pid, "user_id": g.user["_id"]},
                          {"$set": {"rating": rating, "comment": comment, "user_name": g.user["name"],
                                    "updated_at": now, **({"edited": True} if existing else {})},
                           "$setOnInsert": {"created_at": now, **({} if existing else {"edited": False})}}, upsert=True)
    review = db.reviews.find_one({"product_id": pid, "user_id": g.user["_id"]})
    all_ratings = [r["rating"] for r in db.reviews.find({"product_id": pid}, {"rating": 1})]
    db.products.update_one({"_id": pid}, {"$set": {
        "rating_avg": round(sum(all_ratings) / len(all_ratings), 2), "rating_count": len(all_ratings)}})
    return jsonify(message="Review saved", review=serialize(review)), 201
