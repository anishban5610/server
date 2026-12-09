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
    db.orders.update_many({"status": "out_for_delivery"}, {"$set": {"status": "shipped"}})  # renamed status


def get_db():
    """Return the active ``Database`` (inside an application context)."""
    return current_app.extensions["mongo_db"]


def _ensure_index(collection, key, **options) -> None:
    """Create an index, replacing an older one that has different options."""
    from pymongo.errors import OperationFailure

    try:
        collection.create_index(key, **options)
    except OperationFailure as err:
        if err.code not in (85, 86):  # IndexOptionsConflict / IndexKeySpecsConflict
            raise
        collection.drop_index(f"{key}_1")
        collection.create_index(key, **options)


def ensure_indexes(db) -> None:
    """Create indexes (idempotent)."""
    _ensure_index(db.users, "email", unique=True, sparse=True)
    _ensure_index(db.users, "username", unique=True, sparse=True)
    db.products.create_index([("seller_id", 1)])
    db.products.create_index([("category", 1)])
    db.products.create_index([("price", 1)])
    db.products.create_index([("created_at", -1)])
    db.carts.create_index("user_id", unique=True)
    db.orders.create_index([("buyer_id", 1), ("created_at", -1)])
    db.orders.create_index([("seller_id", 1), ("created_at", -1)])
    db.reviews.create_index([("product_id", 1), ("user_id", 1)], unique=True)
    db.notifications.create_index([("user_id", 1), ("created_at", -1)])
    db.notifications.create_index([("user_id", 1), ("read", 1)])
