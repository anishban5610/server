"""Seed demo data. Usage: ``python -m scripts.seed`` (uses MONGO_URI / MONGO_DB_NAME).

Demo logins (password ``Password#123``): ``buyer@example.com``,
``seller1@example.com`` and ``seller2@example.com`` (admins of Aternos).
"""
from werkzeug.security import generate_password_hash

from app.db import ensure_indexes
from app.utils import utcnow

PASSWORD = "Password#123"


def _img(slug: str) -> list[str]:
    return [f"https://picsum.photos/seed/{slug}/600/450"]


def seed(db) -> None:
    """Insert demo users and products if the users collection is empty."""
    ensure_indexes(db)
    if db.users.count_documents({}):
        return
    now = utcnow()
    pw = generate_password_hash(PASSWORD)
    base = {"password_hash": pw, "is_active": True, "created_at": now}
    s1 = db.users.insert_one({**base, "name": "Sam Seller", "username": "admin1", "email": "seller1@example.com", "role": "admin",
                              "shop_name": "Aternos", "city": "Kolkata"}).inserted_id
    s2 = db.users.insert_one({**base, "name": "Hana Seller", "username": "admin2", "email": "seller2@example.com", "role": "admin",
                              "shop_name": "Aternos", "city": "Kolkata"}).inserted_id
    db.users.insert_one({**base, "name": "Bea Buyer", "username": "buyer", "email": "buyer@example.com", "role": "buyer", "city": "Kolkata"})

    # (seller, seller_name, city, title, desc, price, category, stock, tags, delivery, pickup, fee)
    rows = [
        (s1, "Aternos", "Kolkata", "Wireless Earbuds", "Bluetooth 5.3 earbuds with 24h battery.", 49.99, "Electronics", 40, ["audio", "bluetooth"], True, True, 4.0),
        (s1, "Aternos", "Kolkata", "Mechanical Keyboard", "Hot-swappable 75% keyboard with tactile switches.", 89.0, "Electronics", 15, ["keyboard", "desk"], True, False, 6.0),
        (s1, "Aternos", "Kolkata", "USB-C Fast Charger 65W", "GaN charger for laptop and phone.", 29.5, "Electronics", 100, ["charger", "usb-c"], True, True, 3.0),
        (s1, "Aternos", "Kolkata", "27in 4K Monitor", "IPS panel, 60Hz, USB-C input.", 329.0, "Electronics", 6, ["monitor", "display"], False, True, 0.0),
        (s1, "Aternos", "Kolkata", "Laptop Sleeve 14in", "Water resistant neoprene sleeve.", 18.0, "Accessories", 60, ["laptop", "bag"], True, True, 3.0),
        (s1, "Aternos", "Kolkata", "Webcam 1080p", "Plug-and-play webcam with privacy shutter.", 39.0, "Electronics", 0, ["camera", "video"], True, False, 4.0),
        (s2, "Aternos", "Kolkata", "Ceramic Coffee Mug Set", "Set of 4 handmade 350ml mugs.", 32.0, "Kitchen", 25, ["mug", "coffee"], True, True, 5.0),
        (s2, "Aternos", "Kolkata", "Cast Iron Skillet 10in", "Pre-seasoned, oven safe.", 44.0, "Kitchen", 18, ["cookware", "iron"], True, True, 7.0),
        (s2, "Aternos", "Kolkata", "Linen Throw Blanket", "Soft stonewashed linen, 130x170cm.", 58.0, "Home", 12, ["blanket", "decor"], True, False, 6.0),
        (s2, "Aternos", "Kolkata", "Scented Soy Candle", "Cedar & amber, 40h burn time.", 16.0, "Home", 80, ["candle", "gift"], True, True, 3.0),
        (s2, "Aternos", "Kolkata", "Bamboo Cutting Board", "Large reversible board with juice groove.", 24.5, "Kitchen", 30, ["board", "bamboo"], True, True, 4.0),
        (s2, "Aternos", "Kolkata", "Floor Lamp", "Brass finish arc lamp, warm light.", 119.0, "Home", 4, ["lamp", "lighting"], False, True, 0.0),
    ]
    docs = []
    for i, (sid, sname, city, title, desc, price, cat, stock, tags, dl, pk, fee) in enumerate(rows):
        docs.append({
            "title": title, "title_lower": title.lower(), "description": desc, "price": price, "category": cat,
            "stock": stock, "tags": tags, "images": _img(title.lower().replace(" ", "-")), "city": city,
            "delivery_available": dl, "pickup_available": pk,
            "pickup_address": f"{10 + i} Market St, {city}" if pk else "", "delivery_fee": fee,
            "seller_id": sid, "seller_name": sname, "is_active": True, "rating_avg": 0.0, "rating_count": 0,
            "sold_count": 0, "created_at": now.replace(microsecond=0) - __import__("datetime").timedelta(hours=i),
            "updated_at": now,
        })
    db.products.insert_many(docs)


if __name__ == "__main__":
    from pymongo import MongoClient

    from config import Config

    seed(MongoClient(Config.MONGO_URI)[Config.MONGO_DB_NAME])
    print("Seeded. Demo password:", PASSWORD)
