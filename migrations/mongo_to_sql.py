"""Migrate the MongoDB data to a relational database (PostgreSQL, MySQL, SQLite...).

Run when the data model has stabilised::

    pip install -r requirements-migrate.txt   # + a DB driver, e.g. psycopg[binary]
    python -m migrations.mongo_to_sql --sql-url postgresql+psycopg://user:pw@host/shop --dry-run
    python -m migrations.mongo_to_sql --sql-url postgresql+psycopg://user:pw@host/shop

* Reads from ``MONGO_URI`` / ``MONGO_DB_NAME`` (or ``--mongo-uri`` / ``--mongo-db``).
* Creates tables (``Base.metadata.create_all``) and copies every collection,
  translating ObjectId references into integer foreign keys. The original ObjectId
  is kept in ``legacy_mongo_id`` for traceability.
* Embedded arrays (images, tags, order items, cart items) become child tables.
* ``--dry-run`` performs the whole copy inside a transaction and rolls back.
* ``--print-ddl`` prints the CREATE TABLE statements and exits.

The schema below is the proposed SQL model; adjust it before the real migration.
"""
from __future__ import annotations

import argparse
import os
from datetime import datetime

from sqlalchemy import (Boolean, DateTime, Float, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint,
                        create_engine)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship
from sqlalchemy.schema import CreateTable


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    legacy_mongo_id: Mapped[str] = mapped_column(String(24), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str | None] = mapped_column(String(254), unique=True, index=True)
    username: Mapped[str | None] = mapped_column(String(30), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(10), index=True)  # buyer | admin
    phone: Mapped[str] = mapped_column(String(20), default="")
    city: Mapped[str] = mapped_column(String(100), default="")
    shop_name: Mapped[str | None] = mapped_column(String(100))
    shop_description: Mapped[str | None] = mapped_column(Text)
    default_address: Mapped[str | None] = mapped_column(Text)  # JSON text
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)


class Product(Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    legacy_mongo_id: Mapped[str] = mapped_column(String(24), unique=True)
    seller_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(150), index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    price: Mapped[float] = mapped_column(Numeric(12, 2), index=True)
    category: Mapped[str] = mapped_column(String(60), index=True)
    stock: Mapped[int] = mapped_column(Integer, default=0)
    city: Mapped[str] = mapped_column(String(100), default="", index=True)
    delivery_available: Mapped[bool] = mapped_column(Boolean, default=True)
    pickup_available: Mapped[bool] = mapped_column(Boolean, default=False)
    pickup_address: Mapped[str] = mapped_column(String(300), default="")
    delivery_fee: Mapped[float] = mapped_column(Numeric(10, 2), default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    rating_avg: Mapped[float] = mapped_column(Float, default=0)
    rating_count: Mapped[int] = mapped_column(Integer, default=0)
    sold_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime)
    images: Mapped[list["ProductImage"]] = relationship(cascade="all, delete-orphan")
    tags: Mapped[list["ProductTag"]] = relationship(cascade="all, delete-orphan")


class ProductImage(Base):
    __tablename__ = "product_images"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    url: Mapped[str] = mapped_column(String(500))
    position: Mapped[int] = mapped_column(Integer, default=0)


class ProductTag(Base):
    __tablename__ = "product_tags"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    tag: Mapped[str] = mapped_column(String(40), index=True)


class CartItem(Base):
    __tablename__ = "cart_items"
    __table_args__ = (UniqueConstraint("user_id", "product_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    quantity: Mapped[int] = mapped_column(Integer)


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    legacy_mongo_id: Mapped[str] = mapped_column(String(24), unique=True)
    order_number: Mapped[str] = mapped_column(String(30), unique=True)
    buyer_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    seller_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    buyer_phone: Mapped[str] = mapped_column(String(20), default="")
    fulfillment: Mapped[str] = mapped_column(String(10))  # delivery | pickup
    delivery_address: Mapped[str | None] = mapped_column(Text)  # JSON text
    pickup_address: Mapped[str | None] = mapped_column(String(300))
    subtotal: Mapped[float] = mapped_column(Numeric(12, 2))
    delivery_fee: Mapped[float] = mapped_column(Numeric(10, 2))
    total: Mapped[float] = mapped_column(Numeric(12, 2))
    payment_method: Mapped[str] = mapped_column(String(10), default="cod")
    payment_status: Mapped[str] = mapped_column(String(10), default="pending")
    paid_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(20), index=True)
    notes: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime)
    items: Mapped[list["OrderItem"]] = relationship(cascade="all, delete-orphan")
    history: Mapped[list["OrderStatusHistory"]] = relationship(cascade="all, delete-orphan")


class OrderItem(Base):
    __tablename__ = "order_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    title: Mapped[str] = mapped_column(String(150))  # snapshot at purchase time
    price: Mapped[float] = mapped_column(Numeric(12, 2))
    quantity: Mapped[int] = mapped_column(Integer)
    line_total: Mapped[float] = mapped_column(Numeric(12, 2))


class OrderStatusHistory(Base):
    __tablename__ = "order_status_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    status: Mapped[str] = mapped_column(String(20))
    at: Mapped[datetime] = mapped_column(DateTime)
    by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str] = mapped_column(String(300), default="")


class Review(Base):
    __tablename__ = "reviews"
    __table_args__ = (UniqueConstraint("product_id", "user_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    rating: Mapped[int] = mapped_column(Integer)
    comment: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime)


def _json(value) -> str | None:
    import json

    return None if value is None else json.dumps(value)


def migrate(mongo_db, sql_url: str, dry_run: bool = False, engine=None) -> dict[str, int]:
    """Copy all collections from ``mongo_db`` into the SQL database at ``sql_url``.

    Args:
        mongo_db: A pymongo (or mongomock) ``Database``.
        sql_url: SQLAlchemy URL, e.g. ``postgresql+psycopg://...`` or ``sqlite:///shop.sqlite3``.
        dry_run: Roll back instead of committing.
        engine: Optional pre-built SQLAlchemy engine (used by tests); overrides ``sql_url``.

    Returns:
        Row counts per table.
    """
    engine = engine or create_engine(sql_url)
    Base.metadata.create_all(engine)
    ids: dict[str, dict] = {"users": {}, "products": {}, "orders": {}}
    counts: dict[str, int] = {}

    with Session(engine) as s:
        for u in mongo_db.users.find():
            row = User(legacy_mongo_id=str(u["_id"]), name=u["name"], email=u.get("email"), username=u.get("username"),
                       password_hash=u["password_hash"], role=u["role"], phone=u.get("phone", ""),
                       city=u.get("city", ""), shop_name=u.get("shop_name"),
                       shop_description=u.get("shop_description"), default_address=_json(u.get("default_address")),
                       is_active=u.get("is_active", True), created_at=u["created_at"])
            s.add(row)
            s.flush()
            ids["users"][u["_id"]] = row.id

        for p in mongo_db.products.find():
            row = Product(
                legacy_mongo_id=str(p["_id"]), seller_id=ids["users"][p["seller_id"]], title=p["title"],
                description=p.get("description", ""), price=p["price"], category=p["category"], stock=p["stock"],
                city=p.get("city", ""), delivery_available=p["delivery_available"],
                pickup_available=p["pickup_available"], pickup_address=p.get("pickup_address", ""),
                delivery_fee=p.get("delivery_fee", 0), is_active=p["is_active"], rating_avg=p.get("rating_avg", 0),
                rating_count=p.get("rating_count", 0), sold_count=p.get("sold_count", 0),
                created_at=p["created_at"], updated_at=p.get("updated_at", p["created_at"]),
                images=[ProductImage(url=u, position=i) for i, u in enumerate(p.get("images", []))],
                tags=[ProductTag(tag=t) for t in p.get("tags", [])])
            s.add(row)
            s.flush()
            ids["products"][p["_id"]] = row.id

        for c in mongo_db.carts.find():
            for it in c["items"]:
                if it["product_id"] in ids["products"] and c["user_id"] in ids["users"]:
                    s.add(CartItem(user_id=ids["users"][c["user_id"]], product_id=ids["products"][it["product_id"]],
                                   quantity=it["quantity"]))

        for o in mongo_db.orders.find():
            pay = o.get("payment", {})
            row = Order(
                legacy_mongo_id=str(o["_id"]), order_number=o["order_number"], buyer_id=ids["users"][o["buyer_id"]],
                seller_id=ids["users"][o["seller_id"]], buyer_phone=o.get("buyer_phone", ""),
                fulfillment=o["fulfillment"], delivery_address=_json(o.get("delivery_address")),
                pickup_address=o.get("pickup_address"), subtotal=o["subtotal"], delivery_fee=o["delivery_fee"],
                total=o["total"], payment_method=pay.get("method", "cod"), payment_status=pay.get("status", "pending"),
                paid_at=pay.get("paid_at"), status=o["status"], notes=o.get("notes", ""),
                created_at=o["created_at"], updated_at=o["updated_at"],
                items=[OrderItem(product_id=ids["products"].get(i["product_id"]), title=i["title"], price=i["price"],
                                 quantity=i["quantity"], line_total=i["line_total"]) for i in o["items"]],
                history=[OrderStatusHistory(status=h["status"], at=h["at"], by_user_id=ids["users"].get(h.get("by")),
                                            note=h.get("note", "")) for h in o.get("status_history", [])])
            s.add(row)
            s.flush()
            ids["orders"][o["_id"]] = row.id

        for r in mongo_db.reviews.find():
            if r["product_id"] in ids["products"] and r["user_id"] in ids["users"]:
                s.add(Review(product_id=ids["products"][r["product_id"]], user_id=ids["users"][r["user_id"]],
                             rating=r["rating"], comment=r.get("comment", ""), created_at=r["created_at"],
                             updated_at=r.get("updated_at")))
        s.flush()
        for model in (User, Product, ProductImage, ProductTag, CartItem, Order, OrderItem, OrderStatusHistory, Review):
            counts[model.__tablename__] = s.query(model).count()
        if dry_run:
            s.rollback()
        else:
            s.commit()
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--sql-url", required=False, help="SQLAlchemy URL of the target database")
    parser.add_argument("--mongo-uri", default=os.getenv("MONGO_URI", "mongodb://localhost:27017"))
    parser.add_argument("--mongo-db", default=os.getenv("MONGO_DB_NAME", "ecommerce"))
    parser.add_argument("--dry-run", action="store_true", help="copy then roll back")
    parser.add_argument("--print-ddl", action="store_true", help="print CREATE TABLE statements and exit")
    args = parser.parse_args()

    if args.print_ddl:
        from sqlalchemy.dialects import postgresql

        for table in Base.metadata.sorted_tables:
            print(str(CreateTable(table).compile(dialect=postgresql.dialect())).strip() + ";\n")
        return
    if not args.sql_url:
        parser.error("--sql-url is required")

    from pymongo import MongoClient

    counts = migrate(MongoClient(args.mongo_uri)[args.mongo_db], args.sql_url, dry_run=args.dry_run)
    print(("DRY RUN (rolled back). " if args.dry_run else "Migrated. ") + "Rows:")
    for table, n in counts.items():
        print(f"  {table:22s}{n}")


if __name__ == "__main__":
    main()
