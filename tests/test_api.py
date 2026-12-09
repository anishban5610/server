import pytest
from sqlalchemy import create_engine, text

from migrations.mongo_to_sql import migrate

from .conftest import ADDRESS, register


# ------------------------------------------------------------------ accounts
def test_register_login_and_roles(client, buyer, seller):
    assert client.post("/api/auth/register", json={"name": "x", "email": "buyer@t.com", "password": "Passw0rd!X"}).status_code == 409
    assert client.post("/api/auth/register", json={"name": "x", "email": "a@b.co", "password": "short"}).status_code == 400
    assert client.post("/api/auth/register", json={"name": "x", "email": "s@b.co", "password": "Passw0rd!X", "role": "admin", "admin_pin": "1234test"}).status_code == 400  # no username
    assert client.post("/api/auth/login", json={"email": "buyer@t.com", "password": "nope"}).status_code == 401
    res = client.post("/api/auth/login", json={"email": "BUYER@t.com", "password": "Passw0rd!X"})
    assert res.status_code == 200 and "password_hash" not in res.get_data(as_text=True)
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/seller/products", headers=buyer).status_code == 403
    assert client.get("/api/cart", headers=seller).status_code == 403


def test_login_throttle(client, buyer):
    for _ in range(8):
        client.post("/api/auth/login", json={"email": "buyer@t.com", "password": "bad"})
    assert client.post("/api/auth/login", json={"email": "buyer@t.com", "password": "Passw0rd!X"}).status_code == 429


# ------------------------------------------------------------- catalogue
def test_search_sort_filter(client, seller, make_product):
    make_product(title="Red Mug", price=10, category="Kitchen", tags=["mug"])
    make_product(title="Blue Lamp", price=50, category="Home", pickup_available=False, pickup_address="", stock=0)
    make_product(title="Green Kettle", price=30, category="Kitchen", delivery_available=False)

    def titles(qs):
        res = client.get("/api/products?" + qs)
        assert res.status_code == 200, res.get_json()
        return [p["title"] for p in res.get_json()["items"]]

    assert titles("q=mug") == ["Red Mug"]
    assert titles("q=kitchen&sort=price_desc") == ["Green Kettle", "Red Mug"]
    assert titles("sort=name_asc") == ["Blue Lamp", "Green Kettle", "Red Mug"]
    assert titles("min_price=20&max_price=40") == ["Green Kettle"]
    assert titles("fulfillment=pickup&sort=name_asc") == ["Green Kettle", "Red Mug"]
    assert titles("fulfillment=delivery&sort=name_asc") == ["Blue Lamp", "Red Mug"]
    assert titles("in_stock=true&sort=name_asc") == ["Green Kettle", "Red Mug"]
    assert titles("category=home") == ["Blue Lamp"]
    assert client.get("/api/products?sort=bogus").status_code == 400
    page = client.get("/api/products?limit=2&page=2&sort=name_asc").get_json()
    assert page["total"] == 3 and page["pages"] == 2 and len(page["items"]) == 1
    cats = client.get("/api/products/categories").get_json()
    assert {c["name"] for c in cats["categories"]} == {"Kitchen", "Home"}


def test_seller_owns_inventory(client, seller, make_product):
    p = make_product()
    other = register(client, "admin", email="other@t.com")
    assert client.patch(f"/api/seller/products/{p['id']}", json={"price": 1}, headers=other).status_code == 404
    res = client.patch(f"/api/seller/products/{p['id']}", json={"price": 12.5, "stock": 9}, headers=seller)
    assert res.get_json()["product"]["price"] == 12.5
    assert client.post("/api/seller/products", json={"title": "x"}, headers=seller).status_code == 400
    assert client.post("/api/seller/products", json={"title": "No fulfilment", "price": 1, "category": "c", "stock": 1,
                                                     "delivery_available": False, "pickup_available": False}, headers=seller).status_code == 400
    client.delete(f"/api/seller/products/{p['id']}", headers=seller)
    assert client.get(f"/api/products/{p['id']}").status_code == 404


# ------------------------------------------------------------ cart + orders
def test_checkout_cod_flow(client, seller, buyer, make_product):
    p = make_product(stock=5)
    assert client.post("/api/cart/items", json={"product_id": p["id"], "quantity": 9}, headers=buyer).status_code == 409
    res = client.post("/api/cart/items", json={"product_id": p["id"], "quantity": 2}, headers=buyer)
    assert res.get_json()["cart"]["subtotal"] == 20

    base = {"fulfillment": "delivery", "delivery_address": ADDRESS}
    assert client.post("/api/orders/checkout", json={**base, "payment_method": "card"}, headers=buyer).status_code == 400
    assert client.post("/api/orders/checkout", json={"fulfillment": "delivery"}, headers=buyer).status_code == 400  # no address

    res = client.post("/api/orders/checkout", json={**base, "payment_method": "cod"}, headers=buyer)
    assert res.status_code == 201, res.get_json()
    order = res.get_json()["orders"][0]
    assert order["total"] == 22.5 and order["payment"]["status"] == "pending" and order["status"] == "placed"
    assert client.get(f"/api/products/{p['id']}").get_json()["product"]["stock"] == 3
    assert client.get("/api/cart", headers=buyer).get_json()["cart"]["item_count"] == 0

    oid = order["id"]
    st = lambda s, **kw: client.patch(f"/api/seller/orders/{oid}/status", json={"status": s, **kw}, headers=seller)
    assert st("delivered").status_code == 409                # can't skip steps
    assert st("ready_for_pickup").status_code == 409         # delivery order
    assert st("confirmed").status_code == 200
    assert st("shipped").status_code == 400  # tracking required
    assert st("shipped", tracking="ftp://x").status_code == 400
    assert st("shipped", tracking="TRK123456").status_code == 200
    done = st("delivered").get_json()["order"]
    assert done["payment"]["status"] == "paid"
    assert client.patch(f"/api/seller/orders/{oid}/status", json={"status": "delivered"}, headers=buyer).status_code == 403
    assert client.get("/api/seller/stats", headers=seller).get_json()["revenue_collected"] == 22.5

    # review only after delivery
    assert client.post(f"/api/products/{p['id']}/reviews", json={"rating": 5, "comment": "great"}, headers=buyer).status_code == 201
    assert client.get(f"/api/products/{p['id']}").get_json()["product"]["rating_avg"] == 5


def test_pickup_cancel_restocks_and_isolation(client, seller, buyer, make_product):
    p = make_product(stock=4, delivery_available=False)
    client.post("/api/cart/items", json={"product_id": p["id"], "quantity": 4}, headers=buyer)
    assert client.post("/api/orders/checkout", json={"fulfillment": "delivery", "delivery_address": ADDRESS}, headers=buyer).status_code == 409
    res = client.post("/api/orders/checkout", json={"fulfillment": "pickup", "phone": "5550001111"}, headers=buyer)
    order = res.get_json()["orders"][0]
    assert order["delivery_fee"] == 0 and order["pickup_address"] == "1 Main St"
    assert client.get(f"/api/products/{p['id']}").get_json()["product"]["stock"] == 0

    stranger = register(client, "buyer", email="x@t.com")
    assert client.get(f"/api/orders/{order['id']}", headers=stranger).status_code == 404
    assert client.post(f"/api/orders/{order['id']}/cancel", headers=stranger).status_code == 404
    assert client.post(f"/api/orders/{order['id']}/cancel", headers=buyer).status_code == 200
    assert client.get(f"/api/products/{p['id']}").get_json()["product"]["stock"] == 4


def test_oversell_rolls_back(client, seller, buyer, make_product):
    a, b = make_product(title="Item A", stock=5), make_product(title="Item B", stock=5)
    for p in (a, b):
        client.post("/api/cart/items", json={"product_id": p["id"], "quantity": 3}, headers=buyer)
    other = register(client, "buyer", email="o@t.com")
    client.post("/api/cart/items", json={"product_id": b["id"], "quantity": 4}, headers=other)
    assert client.post("/api/orders/checkout", json={"fulfillment": "pickup", "phone": "5550001111"}, headers=other).status_code == 201
    res = client.post("/api/orders/checkout", json={"fulfillment": "pickup", "phone": "5550001111"}, headers=buyer)
    assert res.status_code == 409
    assert client.get(f"/api/products/{a['id']}").get_json()["product"]["stock"] == 5  # A restored


# ---------------------------------------------------------------- migration
def test_mongo_to_sql(app, client, seller, buyer, make_product):
    p = make_product()
    client.post("/api/cart/items", json={"product_id": p["id"], "quantity": 1}, headers=buyer)
    client.post("/api/orders/checkout", json={"fulfillment": "pickup", "phone": "5550001111"}, headers=buyer)
    client.post("/api/cart/items", json={"product_id": p["id"], "quantity": 1}, headers=buyer)
    engine = create_engine("sqlite://")
    counts = migrate(app.extensions["mongo_db"], "", engine=engine)
    assert counts["users"] == 2 and counts["products"] == 1 and counts["orders"] == 1
    assert counts["order_items"] == 1 and counts["cart_items"] == 1
    with engine.connect() as conn:
        assert conn.execute(text("select total from orders")).scalar() == 10


def test_admin_signup_requires_pin(client):
    base = {"name": "x", "email": "a@b.co", "password": "Passw0rd!X", "role": "admin", "username": "boss"}
    assert client.post("/api/auth/register", json=base).status_code == 403
    assert client.post("/api/auth/register", json={**base, "admin_pin": "wrong"}).status_code == 403
    assert client.post("/api/auth/register", json={**base, "admin_pin": "1234test"}).status_code == 201


def test_usernames_and_login_identifiers(client):
    r = client.post("/api/auth/register", json={"name": "Anish Banerjee", "email": "a@b.co", "password": "Passw0rd!X"})
    buyer = r.get_json()["user"]
    assert buyer["username"].startswith("anish.banerjee")
    pin = {"role": "admin", "admin_pin": "1234test", "password": "Passw0rd!X", "name": "Boss"}
    assert client.post("/api/auth/register", json={**pin, "username": "boss"}).status_code == 400  # no email/phone
    ok = client.post("/api/auth/register", json={**pin, "username": "boss", "phone": "+91 98383-80993"})
    assert ok.status_code == 201 and "email" not in ok.get_json()["user"]
    assert client.post("/api/auth/register", json={**pin, "username": "boss", "email": "x@y.co"}).status_code == 409
    for ident in ("boss", "BOSS", "+919838380993"):
        assert client.post("/api/auth/login", json={"identifier": ident, "password": "Passw0rd!X"}).status_code == 200
    assert client.post("/api/auth/login", json={"identifier": buyer["username"], "password": "Passw0rd!X"}).status_code == 200
    # second email-less admin must not collide with the first
    assert client.post("/api/auth/register", json={**pin, "username": "boss2", "phone": "9000000001"}).status_code == 201


def test_products_belong_to_store(client, seller, make_product):
    p = make_product()
    assert p["seller_name"] == "Aternos" and p["city"] == "Kolkata"


def test_notifications_and_cancel_reason(client, seller, buyer, make_product):
    p = make_product(stock=5)
    client.post("/api/cart/items", json={"product_id": p["id"], "quantity": 1}, headers=buyer)
    addr = {"full_name": "B", "phone": "5551234567", "line1": "1 St", "city": "C", "postal_code": "1"}
    oid_ = client.post("/api/orders/checkout", json={"fulfillment": "delivery", "delivery_address": addr},
                       headers=buyer).get_json()["orders"][0]["id"]
    sn = client.get("/api/notifications", headers=seller).get_json()
    assert sn["unread_count"] == 1 and "New order" in sn["items"][0]["message"]
    st = lambda s, **kw: client.patch(f"/api/seller/orders/{oid_}/status", json={"status": s, **kw}, headers=seller)
    assert st("confirmed").status_code == 200
    assert "confirmed" in client.get("/api/notifications", headers=buyer).get_json()["items"][0]["message"]
    assert st("cancelled").status_code == 400  # confirmed -> cancelled needs a reason
    assert st("cancelled", note="Out of stock").status_code == 200
    msg = client.get("/api/notifications", headers=buyer).get_json()["items"][0]["message"]
    assert "Out of stock" in msg
    order = client.get("/api/orders", headers=buyer).get_json()["orders"][0]
    assert order["cancel_reason"] == "Out of stock" and order["cancelled_by"] == "store"
    nid = sn["items"][0]["id"]
    assert client.post(f"/api/notifications/{nid}/read", headers=seller).status_code == 200
    assert client.post(f"/api/notifications/{nid}/read", headers=buyer).status_code == 404  # not theirs
    client.post("/api/notifications/read-all", headers=buyer)
    assert client.get("/api/notifications", headers=buyer).get_json()["unread_count"] == 0


def test_notification_is_pushed_over_websocket_hub(app, client, seller, buyer, make_product):
    from app.realtime import hub

    class FakeWs:
        sent = []
        def send(self, text): self.sent.append(text)

    sid = client.get("/api/auth/me", headers=seller).get_json()["user"]["id"]
    ws = FakeWs()
    conn = hub.add(sid, ws)
    try:
        p = make_product(stock=3)
        client.post("/api/cart/items", json={"product_id": p["id"], "quantity": 1}, headers=buyer)
        client.post("/api/orders/checkout", json={"fulfillment": "delivery", "delivery_address": ADDRESS}, headers=buyer)
        import json
        msg = json.loads(ws.sent[0])
        assert msg["type"] == "notification" and "New order" in msg["notification"]["message"]
    finally:
        hub.remove(sid, conn)


def test_one_review_per_product_and_seller_order_detail(client, seller, buyer, make_product):
    p = make_product(stock=5)
    client.post("/api/cart/items", json={"product_id": p["id"], "quantity": 2}, headers=buyer)
    o = client.post("/api/orders/checkout", json={"fulfillment": "delivery", "delivery_address": ADDRESS},
                    headers=buyer).get_json()["orders"][0]
    st = lambda s, **kw: client.patch(f"/api/seller/orders/{o['id']}/status", json={"status": s, **kw}, headers=seller)
    for s, kw in (("confirmed", {}), ("shipped", {"tracking": "TRK1"}), ("delivered", {})):
        assert st(s, **kw).status_code == 200
    d = client.get(f"/api/orders/{o['id']}", headers=seller).get_json()["order"]
    assert d["buyer"]["phone"] and d["items"][0]["current_stock"] == 3 and d["items"][0]["stock_status"] == "low_stock"
    assert "buyer" not in client.get(f"/api/orders/{o['id']}", headers=buyer).get_json()["order"]
    url = f"/api/products/{p['id']}/reviews"
    assert client.post(url, json={"rating": 5, "comment": "great"}, headers=buyer).status_code == 201
    r = client.post(url, json={"rating": 3, "comment": "ok"}, headers=buyer).get_json()["review"]
    assert r["rating"] == 3 and r["edited"] is True
    mine = client.get("/api/products/my-reviews", headers=buyer).get_json()["reviews"]
    assert len(mine) == 1 and mine[0]["comment"] == "ok"
    assert client.get("/api/products", ).get_json()["items"][0]["rating_count"] == 1
    assert client.get("/api/store").get_json()["name"] == "Aternos"


def test_every_route_is_documented(app):
    from app.apidocs import documented_routes

    docs = documented_routes()
    for rule in app.url_map.iter_rules():
        if rule.endpoint == "static" or rule.rule == "/":
            continue
        methods = {"WS"} if rule.rule == "/api/ws" else rule.methods - {"HEAD", "OPTIONS"}
        for m in methods:
            assert (m, rule.rule) in docs, f"{m} {rule.rule} is missing from app/apidocs.py"
    live = {(m, r.rule) for r in app.url_map.iter_rules() for m in (r.methods or ())} | {("WS", "/api/ws")}
    for m, path in docs:
        assert (m, path) in live, f"apidocs lists {m} {path} but no such route exists"


def test_docs_page_and_selftest(client):
    page = client.get("/")
    assert page.status_code == 200 and b"/api/auth/register" in page.data and b"API active" in page.data
    assert client.post("/api/selftest").status_code == 403  # PIN required
    assert client.post("/api/selftest", headers={"X-Admin-Pin": "wrong"}).status_code == 403
    report = client.post("/api/selftest", headers={"X-Admin-Pin": "1234test"}).get_json()
    failed = [c for c in report["checks"] if not c["ok"]]
    assert not failed, failed
    assert report["status"] == "active" and report["total"] >= 25
    assert client.get("/api/selftest").get_json()["cached"] is True


def test_password_policy(client):
    base = {"name": "x", "email": "p@t.com"}
    bad = ["Sh0rt!a", "alllower1!", "ALLUPPER1!", "NoDigits!!a", "NoSpecial1a", "has space only 1"]
    for pw in bad:
        r = client.post("/api/auth/register", json={**base, "password": pw})
        assert r.status_code == 400 and r.get_json()["error"].startswith("Password must"), pw
    assert client.post("/api/auth/register", json={**base, "password": "Good#Pass1"}).status_code == 201
    h = client.post("/api/auth/login", json={"identifier": "p@t.com", "password": "Good#Pass1"}).get_json()["token"]
    r = client.post("/api/auth/change-password", json={"current_password": "Good#Pass1", "new_password": "weakpass1"},
                    headers={"Authorization": "Bearer " + h})
    assert r.status_code == 400


def test_security_headers(client):
    r = client.get("/api/health")
    assert r.headers["X-Content-Type-Options"] == "nosniff" and r.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'none'" in r.headers["Content-Security-Policy"] and r.headers["Cache-Control"] == "no-store"
    assert "frame-ancestors 'none'" in client.get("/").headers["Content-Security-Policy"]


def test_rate_limit_and_signup_limit(app):
    app.config["RATE_LIMIT_ENABLED"] = True
    c = app.test_client(use_cookies=False)
    codes = [c.post("/api/auth/register", json={"name": "x", "email": f"u{i}@t.com", "password": "Good#Pass1"}).status_code
             for i in range(12)]
    assert codes[:10] == [201] * 10 and codes[10:] == [429, 429]
    assert c.get("/api/health").status_code == 200  # other routes unaffected by the signup limit



def test_cookie_session_ticket_and_csrf(app):
    c = app.test_client()
    origin = {"Origin": app.config["CORS_ORIGINS"][0]}
    body = {"name": "x", "email": "c@t.com", "password": "Good#Pass1"}
    r = c.post("/api/auth/register", json=body)
    cookie = r.headers["Set-Cookie"]
    assert "session=" in cookie and "HttpOnly" in cookie and "SameSite=Lax" in cookie and f"Max-Age={app.config['JWT_EXPIRES_HOURS'] * 3600}" in cookie
    assert c.get("/api/auth/me").status_code == 200  # cookie alone authenticates
    assert c.patch("/api/auth/me", json={"name": "y"}).status_code == 403  # cookie write without Origin
    assert c.patch("/api/auth/me", json={"name": "y"}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert c.patch("/api/auth/me", json={"name": "y"}, headers=origin).status_code == 200
    t = c.post("/api/ws-ticket", headers=origin).get_json()["ticket"]
    from app.realtime import _user_from_ticket
    with app.app_context():
        assert _user_from_ticket(t)["email"] == "c@t.com"
        with pytest.raises(Exception):
            _user_from_ticket(t)  # single use
    assert c.post("/api/auth/logout", headers=origin).status_code == 200
    assert c.get("/api/auth/me").status_code == 401
