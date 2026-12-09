"""MongoDB connection management.

Collections: ``users``, ``products``, ``carts``, ``orders``, ``reviews``.
The data layer is deliberately plain (no ODM) and uses normalised references
(ObjectId fields such as ``seller_id``) so it maps cleanly to SQL; see
``migrations/mongo_to_sql.py``.
"""
from flask import Flask, current_app


def init_db(app: Flask) -> None:
    """Create the Mongo client, attach the database to ``app`` and ensure indexes."""
    if app.config["USE_MOCK_DB"]:
        import mongomock

        client = mongomock.MongoClient()
    else:
        from pymongo import MongoClient

        client = MongoClient(app.config["MONGO_URI"], serverSelectionTimeoutMS=5000)
    db = client[app.config["MONGO_DB_NAME"]]
    app.extensions["mongo_db"] = db
    ensure_indexes(db)


def get_db():
    """Return the active ``Database`` (inside an application context)."""
    return current_app.extensions["mongo_db"]


def ensure_indexes(db) -> None:
    """Create indexes (idempotent)."""
    db.users.create_index("email", unique=True)
    db.products.create_index([("seller_id", 1)])
    db.products.create_index([("category", 1)])
    db.products.create_index([("price", 1)])
    db.products.create_index([("created_at", -1)])
    db.carts.create_index("user_id", unique=True)
    db.orders.create_index([("buyer_id", 1), ("created_at", -1)])
    db.orders.create_index([("seller_id", 1), ("created_at", -1)])
    db.reviews.create_index([("product_id", 1), ("user_id", 1)], unique=True)
