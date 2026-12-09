"""Built-in API test suite behind ``/api/selftest``.

The suite builds a *second* app on a throw-away database (``<MONGO_DB_NAME>_selftest``,
dropped afterwards) and drives the real HTTP routes with Flask's test client, so it
exercises the real code and the real MongoDB server without touching store data.
"""
import json
import threading
import time
from datetime import datetime, timezone

from flask import current_app

PIN = "selftest-pin"
ADDRESS = {"full_name": "Self Test", "phone": "9000000000", "line1": "1 Test St", "city": "Kolkata", "postal_code": "700001"}
CHECKS: list[tuple[str, str, callable]] = []


def check(group: str, name: str):
    def deco(fn):
        CHECKS.append((group, name, fn))
        return fn
    return deco


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _ok(res, status=200):
    body = res.get_json(silent=True)
    assert res.status_code == status, f"expected HTTP {status}, got {res.status_code}: {body}"
    return body


# --------------------------------------------------------------------------- checks
@check("Status", "Health endpoint responds")
def _health(c, x):
    assert _ok(c.get("/api/health"))["status"] == "ok"


@check("Status", "Store details are public")
def _store(c, x):
    assert _ok(c.get("/api/store"))["name"]


@check("Accounts", "A buyer can register (username is generated)")
def _reg_buyer(c, x):
    body = _ok(c.post("/api/auth/register", json={"name": "Self Test", "email": "buyer@selftest.local", "password": "SelfTest#123"}), 201)
    assert body["user"]["username"], "no username generated"
    x["buyer"] = _auth(body["token"])
    x["buyer_user"] = body["user"]


@check("Accounts", "Duplicate email and weak password are rejected")
def _reg_bad(c, x):
    _ok(c.post("/api/auth/register", json={"name": "Dup", "email": "buyer@selftest.local", "password": "SelfTest#123"}), 409)
    _ok(c.post("/api/auth/register", json={"name": "Weak", "email": "weak@selftest.local", "password": "short"}), 400)


@check("Accounts", "Admin sign-up needs the right PIN")
def _reg_admin(c, x):
    base = {"role": "admin", "name": "Self Admin", "username": "selfadmin", "phone": "9000000099", "password": "SelfTest#123"}
    _ok(c.post("/api/auth/register", json={**base, "admin_pin": "wrong"}), 403)
    body = _ok(c.post("/api/auth/register", json={**base, "admin_pin": PIN}), 201)
    x["admin"] = _auth(body["token"])
    x["admin_id"] = body["user"]["id"]
    from .realtime import hub

    class _Ws:
        sent: list = []

        def send(self, text):
            self.sent.append(text)

    x["ws"] = _Ws()
    x["ws"].sent = []
    x["ws_conn"] = hub.add(x["admin_id"], x["ws"])


@check("Accounts", "Login works with email, username and phone")
def _login(c, x):
    for ident in ("buyer@selftest.local", x["buyer_user"]["username"], "selfadmin", "9000000099"):
        assert "token" in _ok(c.post("/api/auth/login", json={"identifier": ident, "password": "SelfTest#123"}))


@check("Accounts", "Wrong password is refused (401)")
def _login_bad(c, x):
    _ok(c.post("/api/auth/login", json={"identifier": "buyer@selftest.local", "password": "nope-nope-1"}), 401)


@check("Security", "Protected routes require a token (401)")
def _need_token(c, x):
    for path in ("/api/cart", "/api/auth/me", "/api/seller/stats", "/api/notifications"):
        _ok(c.get(path), 401)


@check("Security", "Roles are enforced (403)")
def _roles(c, x):
    _ok(c.get("/api/seller/products", headers=x["buyer"]), 403)
    _ok(c.get("/api/cart", headers=x["admin"]), 403)


@check("Accounts", "Profile can be read")
def _me(c, x):
    assert _ok(c.get("/api/auth/me", headers=x["buyer"]))["user"]["email"] == "buyer@selftest.local"


@check("Inventory", "Admin can create a product; invalid input is rejected")
def _create(c, x):
    body = _ok(c.post("/api/seller/products", headers=x["admin"], json={
        "title": "Selftest Widget", "price": 10, "category": "Selftest", "stock": 5, "delivery_available": True}), 201)
    assert body["product"]["seller_name"] == current_app.config["STORE_NAME"], "product not attached to the store"
    x["product"] = body["product"]["id"]
    _ok(c.post("/api/seller/products", headers=x["admin"], json={"title": "x"}), 400)


@check("Catalogue", "Products can be searched, filtered and opened")
def _catalogue(c, x):
    assert _ok(c.get("/api/products?q=selftest"))["total"] == 1
    assert _ok(c.get("/api/products?category=Selftest&sort=price_asc"))["total"] == 1
    assert _ok(c.get(f"/api/products/{x['product']}"))["product"]["title"] == "Selftest Widget"
    assert any(k["name"] == "Selftest" for k in _ok(c.get("/api/products/categories"))["categories"])


@check("Cart", "Items can be added, changed and removed")
def _cart(c, x):
    _ok(c.post("/api/cart/items", headers=x["buyer"], json={"product_id": x["product"], "quantity": 1}), 201)
    assert _ok(c.put(f"/api/cart/items/{x['product']}", headers=x["buyer"], json={"quantity": 2}))["cart"]["item_count"] == 2
    _ok(c.put(f"/api/cart/items/{x['product']}", headers=x["buyer"], json={"quantity": 99}), 409)  # over stock
    assert _ok(c.delete(f"/api/cart/items/{x['product']}", headers=x["buyer"]))["cart"]["item_count"] == 0
    _ok(c.post("/api/cart/items", headers=x["buyer"], json={"product_id": x["product"], "quantity": 2}), 201)


@check("Orders", "Checkout creates an order and reserves stock")
def _checkout(c, x):
    body = _ok(c.post("/api/orders/checkout", headers=x["buyer"], json={"fulfillment": "delivery", "delivery_address": ADDRESS}), 201)
    x["order"] = body["orders"][0]["id"]
    assert _ok(c.get(f"/api/products/{x['product']}"))["product"]["stock"] == 3, "stock not reserved"
    assert _ok(c.get("/api/cart", headers=x["buyer"]))["cart"]["item_count"] == 0, "cart not emptied"


@check("Notifications", "Admin is notified of the new order")
def _notif(c, x):
    body = _ok(c.get("/api/notifications", headers=x["admin"]))
    assert body["unread_count"] >= 1 and "New order" in body["items"][0]["message"]


@check("Realtime", "The notification is pushed to a connected WebSocket")
def _push(c, x):
    assert x["ws"].sent, "nothing was pushed"
    assert json.loads(x["ws"].sent[0])["type"] == "notification"
    assert any(r.rule == "/api/ws" for r in current_app.url_map.iter_rules()), "/api/ws not registered"


@check("Orders", "Admin sees buyer details and live inventory for the order")
def _detail(c, x):
    o = _ok(c.get(f"/api/orders/{x['order']}", headers=x["admin"]))["order"]
    assert o["buyer"]["phone"] and o["items"][0]["current_stock"] == 3
    assert "buyer" not in _ok(c.get(f"/api/orders/{x['order']}", headers=x["buyer"]))["order"]


@check("Orders", "Order moves placed → confirmed → shipped (tracking required) → delivered")
def _flow(c, x):
    url = f"/api/seller/orders/{x['order']}/status"
    _ok(c.patch(url, headers=x["admin"], json={"status": "confirmed"}))
    _ok(c.patch(url, headers=x["admin"], json={"status": "shipped"}), 400)  # tracking is mandatory
    _ok(c.patch(url, headers=x["admin"], json={"status": "shipped", "tracking": "javascript://x"}), 400)
    shipped = _ok(c.patch(url, headers=x["admin"], json={"status": "shipped", "tracking": "https://track.example.com/AB123"}))["order"]
    assert shipped["tracking_url"] == "https://track.example.com/AB123"
    assert "Tracking" in _ok(c.get(f"/api/orders/{x['order']}", headers=x["buyer"]))["order"]["status_history"][-1]["note"]
    assert "shipped" in _ok(c.get("/api/notifications", headers=x["buyer"]))["items"][0]["message"]
    assert _ok(c.patch(url, headers=x["admin"], json={"status": "delivered"}))["order"]["status"] == "delivered"
    _ok(c.patch(f"/api/seller/orders/{x['order']}/status", headers=x["admin"], json={"status": "confirmed"}), 409)
    assert "delivered" in _ok(c.get("/api/notifications", headers=x["buyer"]))["items"][0]["message"]


@check("Reviews", "One review per product; posting again edits it")
def _review(c, x):
    url = f"/api/products/{x['product']}/reviews"
    _ok(c.post(url, headers=x["buyer"], json={"rating": 5, "comment": "great"}), 201)
    again = _ok(c.post(url, headers=x["buyer"], json={"rating": 3, "comment": "ok"}), 201)["review"]
    assert again["rating"] == 3 and again["edited"] is True
    assert len(_ok(c.get("/api/products/my-reviews", headers=x["buyer"]))["reviews"]) == 1
    assert len(_ok(c.get(url))["reviews"]) == 1


@check("Orders", "Cancelling a confirmed order needs a reason and restores stock")
def _cancel(c, x):
    _ok(c.post("/api/cart/items", headers=x["buyer"], json={"product_id": x["product"], "quantity": 1}), 201)
    oid = _ok(c.post("/api/orders/checkout", headers=x["buyer"], json={"fulfillment": "delivery", "delivery_address": ADDRESS}), 201)["orders"][0]["id"]
    url = f"/api/seller/orders/{oid}/status"
    _ok(c.patch(url, headers=x["admin"], json={"status": "confirmed"}))
    _ok(c.patch(url, headers=x["admin"], json={"status": "cancelled"}), 400)
    _ok(c.patch(url, headers=x["admin"], json={"status": "cancelled", "note": "Out of stock"}))
    order = _ok(c.get(f"/api/orders/{oid}", headers=x["buyer"]))["order"]
    assert order["cancel_reason"] == "Out of stock"
    assert _ok(c.get(f"/api/products/{x['product']}"))["product"]["stock"] == 3
    assert "Out of stock" in _ok(c.get("/api/notifications", headers=x["buyer"]))["items"][0]["message"]


@check("Orders", "A buyer can cancel an order that has not shipped")
def _buyer_cancel(c, x):
    _ok(c.post("/api/cart/items", headers=x["buyer"], json={"product_id": x["product"], "quantity": 1}), 201)
    oid = _ok(c.post("/api/orders/checkout", headers=x["buyer"], json={"fulfillment": "delivery", "delivery_address": ADDRESS}), 201)["orders"][0]["id"]
    assert _ok(c.post(f"/api/orders/{oid}/cancel", headers=x["buyer"]))["order"]["status"] == "cancelled"
    assert _ok(c.get(f"/api/products/{x['product']}"))["product"]["stock"] == 3


@check("Notifications", "Notifications can be marked read")
def _read(c, x):
    _ok(c.post("/api/notifications/read-all", headers=x["admin"]))
    assert _ok(c.get("/api/notifications", headers=x["admin"]))["unread_count"] == 0


@check("Inventory", "Dashboard stats add up")
def _stats(c, x):
    s = _ok(c.get("/api/seller/stats", headers=x["admin"]))
    assert s["revenue_collected"] == 20.0 and s["orders_by_status"]["delivered"] == 1 and s["orders_by_status"]["cancelled"] == 2


@check("Inventory", "Admin can edit and remove a product")
def _edit(c, x):
    assert _ok(c.patch(f"/api/seller/products/{x['product']}", headers=x["admin"], json={"price": 12}))["product"]["price"] == 12
    _ok(c.delete(f"/api/seller/products/{x['product']}", headers=x["admin"]))
    assert _ok(c.get("/api/products?q=selftest"))["total"] == 0, "removed product still listed"


# --------------------------------------------------------------------------- runner
def run_suite(main_app) -> dict:
    """Run every check and return a JSON-friendly report."""
    from . import create_app  # late import: avoids a circular import at start-up
    from .auth import login_throttle
    from .realtime import hub

    started = time.perf_counter()
    results = []

    def record(group, name, fn):
        t = time.perf_counter()
        try:
            fn()
            err = None
        except Exception as exc:  # noqa: BLE001 - report every failure, keep going
            err = f"{type(exc).__name__}: {exc}"[:400]
        results.append({"group": group, "name": name, "ok": err is None, "ms": round((time.perf_counter() - t) * 1000), "error": err})

    record("Status", "Database connection (live)", lambda: main_app.extensions["mongo_db"].command("ping"))

    cfg = main_app.config
    test_db = f"{cfg['MONGO_DB_NAME']}_selftest"
    app = None
    ctx: dict = {}
    try:
        app = create_app({"MONGO_DB_NAME": test_db, "ADMIN_PIN": PIN, "SEED_ON_START": False, "RATE_LIMIT_ENABLED": False})
        app.extensions["mongo_db"].client.drop_database(test_db)
        with app.app_context(), app.test_client(use_cookies=False) as client:
            client.environ_base["HTTP_ORIGIN"] = app.config["CORS_ORIGINS"][0]  # as a browser would
            for group, name, fn in CHECKS:
                record(group, name, lambda fn=fn: fn(client, ctx))
    except Exception as exc:  # noqa: BLE001 - e.g. the test database could not be created
        results.append({"group": "Status", "name": "Test environment could be prepared", "ok": False, "ms": 0,
                        "error": f"{type(exc).__name__}: {exc}"[:400]})
    finally:
        if ctx.get("ws_conn"):
            hub.remove(ctx["admin_id"], ctx["ws_conn"])
        if app is not None:
            try:
                db = app.extensions["mongo_db"]
                db.client.drop_database(test_db)
                db.client.close()
            except Exception:  # noqa: BLE001
                pass
        # Forget only the test client's own throttle entries (never real visitors').
        for key in [k for k in login_throttle._fails if "selftest" in k] + ["pin|127.0.0.1"]:
            login_throttle.reset(key)

    failed = sum(1 for r in results if not r["ok"])
    return {"status": "degraded" if failed else "active", "passed": len(results) - failed, "failed": failed,
            "total": len(results), "duration_ms": round((time.perf_counter() - started) * 1000),
            "ran_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "checks": results}


class SelfTestRunner:
    """Runs the suite at most one at a time and caches the last report."""

    FRESH_FOR = 600     # GET reuses a report this young (seconds)
    COOLDOWN = 30       # POST will not re-run more often than this

    def __init__(self):
        self._lock = threading.Lock()
        self.last: dict | None = None
        self._at = 0.0

    def get(self, app, force: bool = False):
        age = time.time() - self._at
        if self.last and age < (self.COOLDOWN if force else self.FRESH_FOR):
            return {**self.last, "cached": True}
        if not self._lock.acquire(blocking=False):  # someone else is running it
            return {**self.last, "cached": True} if self.last else {"status": "running", "checks": []}
        try:
            self.last = run_suite(app)
            self._at = time.time()
            return {**self.last, "cached": False}
        finally:
            self._lock.release()


runner = SelfTestRunner()
