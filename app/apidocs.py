"""Hand-written API reference rendered at ``/``.

``tests/test_api.py`` fails if a route is added without an entry here, so the page cannot go stale.
Each endpoint: (method, path, auth, summary, body/query fields, example request body, success response, errors).
Auth: ``public`` | ``any`` (any logged-in user) | ``buyer`` | ``admin``.
"""

F = lambda name, typ, note="": (name, typ, note)  # noqa: E731  (field spec)

ADDR = [F("full_name", "string"), F("phone", "string", "7-20 chars"), F("line1", "string"), F("line2", "string", "optional"),
        F("city", "string"), F("state", "string", "optional"), F("postal_code", "string")]

GROUPS = [
    ("Status", "Health, store details and self-tests.", [
        dict(m="GET", p="/api/health", auth="public", s="Liveness probe.", ok='200 {"status": "ok"}'),
        dict(m="GET", p="/api/store", auth="public", s="Public store details (name, phone, email, address).",
             ok='200 {"name": "Aternos", "phone": "...", "email": "...", "address": "..."}'),
        dict(m="GET", p="/api/selftest", auth="public",
             s="Result of the built-in API test suite. Runs the suite if there is no recent result (cached 10 min). "
               "Tests run against a throw-away database, never your real data.",
             ok='200 {"status": "active" | "degraded", "passed": 30, "failed": 0, "total": 30, "checks": [...]}'),
        dict(m="POST", p="/api/selftest", auth="public", s="Re-run the suite now. Needs the admin PIN in an <code>X-Admin-Pin</code> header (403 otherwise); at most once every 30 s, otherwise the cached result is returned.",
             ok="200 same shape as GET"),
    ]),
    ("Accounts", "Sign up, log in, profile. Login sets an httpOnly <code>session</code> cookie (the website uses this) and also returns the JWT, valid 7 days, which scripts can send as <code>Authorization: Bearer &lt;token&gt;</code>.", [
        dict(m="POST", p="/api/auth/register", auth="public",
             s="Create an account. <b>buyer</b>: needs name, email, password (username optional; generated from the name if omitted). "
               "<b>admin</b>: needs name, username, password, admin_pin and an email and/or phone. Admins always belong to the one store.",
             fields=[F("role", "buyer | admin", "default buyer"), F("name", "string", "required"), F("password", "string", "8-128 chars with upper, lower, digit and special character"),
                     F("email", "string", "required for buyers; admin: email or phone"), F("phone", "string", "7-15 digits, optional +"),
                     F("username", "string", "3-30, starts with a letter; a-z 0-9 _ . ; required for admins"),
                     F("city", "string", "buyers, optional"), F("admin_pin", "string", "required when role=admin")],
             ex={"role": "buyer", "name": "Ada Lovelace", "email": "ada@example.com", "password": "Secret#123"},
             ok='201 {"token": "...", "user": {...}}', err="400 validation · 403 wrong admin PIN · 409 email/username/phone already used · 429 too many PIN attempts"),
        dict(m="POST", p="/api/auth/login", auth="public", s="Log in with email, username <i>or</i> phone.",
             fields=[F("identifier", "string", "email, username or phone"), F("password", "string")],
             ex={"identifier": "ada@example.com", "password": "Secret#123"},
             ok='200 {"token": "...", "user": {...}}', err="401 invalid credentials · 429 after 8 failures in 15 min"),
        dict(m="GET", p="/api/auth/me", auth="any", s="The logged-in user's profile.", ok='200 {"user": {...}}'),
        dict(m="PATCH", p="/api/auth/me", auth="any", s="Update profile. Any of the fields below.",
             fields=[F("name", "string"), F("phone", "string", "must stay unique"), F("city", "string", "buyers only"),
                     F("default_address", "object | null", "full_name, phone, line1, line2?, city, state?, postal_code")],
             ex={"name": "Ada L.", "phone": "+919876543210"}, ok='200 {"user": {...}}', err="400 nothing to update · 409 phone in use"),
        dict(m="POST", p="/api/auth/logout", auth="public", s="Clear the session cookie.", ok='200 {"message": "Logged out"}'),
        dict(m="POST", p="/api/auth/change-password", auth="any", s="Change password.",
             fields=[F("current_password", "string"), F("new_password", "string", "same rules as register")],
             ex={"current_password": "Secret#123", "new_password": "Better#456"}, ok='200 {"message": "Password updated"}', err="403 current password wrong"),
    ]),
    ("Catalogue", "Public: no login needed.", [
        dict(m="GET", p="/api/products", auth="public", s="Search, filter and sort active products (paginated).",
             fields=[F("q", "string", "every word must match title/description/tags/category"), F("category", "string"), F("city", "string"),
                     F("tag", "string"), F("min_price / max_price", "number"), F("min_rating", "number"), F("in_stock", "true"),
                     F("fulfillment", "delivery | pickup | any"), F("sort", "string", "newest, oldest, price_asc, price_desc, name_asc, name_desc, rating, popularity"),
                     F("page / limit", "int", "limit 1-100, default 12")],
             ok='200 {"items": [...], "page": 1, "limit": 12, "total": 40, "pages": 4, "sort": "newest"}', err="400 bad sort/fulfillment"),
        dict(m="GET", p="/api/products/categories", auth="public", s="Categories with counts, cities and the price range.",
             ok='200 {"categories": [{"name","count"}], "cities": [...], "price_range": {"min","max"}}'),
        dict(m="GET", p="/api/products/<product_id>", auth="public", s="One active product.", ok='200 {"product": {...}}', err="404"),
        dict(m="GET", p="/api/products/<product_id>/reviews", auth="public", s="Reviews of a product, newest first.", ok='200 {"reviews": [...]}'),
        dict(m="GET", p="/api/products/my-reviews", auth="buyer", s="Your own reviews (one per product).", ok='200 {"reviews": [...]}'),
        dict(m="POST", p="/api/products/<product_id>/reviews", auth="buyer",
             s="Write your review of a product from a <b>delivered</b> order. You get one review per product: posting again <b>edits</b> it.",
             fields=[F("rating", "int", "1-5"), F("comment", "string", "optional, ≤2000")],
             ex={"rating": 5, "comment": "Loved it"}, ok='201 {"message": "Review saved", "review": {..., "edited": false}}',
             err="403 not bought/delivered · 404"),
    ]),
    ("Cart", "Server-side cart for buyers.", [
        dict(m="GET", p="/api/cart", auth="buyer", s="The cart, grouped by seller, with live prices/stock.", ok='200 {"cart": {"groups": [...], "item_count", "subtotal", "has_unavailable"}}'),
        dict(m="POST", p="/api/cart/items", auth="buyer", s="Add a product (adds to the quantity already in the cart).",
             fields=[F("product_id", "string"), F("quantity", "int", "default 1, max 99")], ex={"product_id": "<id>", "quantity": 1},
             ok='201 {"cart": {...}}', err="404 · 409 not enough stock"),
        dict(m="PUT", p="/api/cart/items/<product_id>", auth="buyer", s="Set the quantity of an item in the cart.",
             fields=[F("quantity", "int", "1-99")], ex={"quantity": 3}, ok='200 {"cart": {...}}', err="409 not enough stock"),
        dict(m="DELETE", p="/api/cart/items/<product_id>", auth="buyer", s="Remove an item.", ok='200 {"cart": {...}}'),
        dict(m="DELETE", p="/api/cart", auth="buyer", s="Empty the cart.", ok='200 {"cart": {...}}'),
    ]),
    ("Orders (buyer)", "Cash on delivery only. One checkout creates one order per seller.", [
        dict(m="POST", p="/api/orders/checkout", auth="buyer", s="Turn the cart into orders. Stock is reserved atomically.",
             fields=[F("fulfillment", "delivery | pickup", "or {seller_id: method}"), F("payment_method", "cod", "default cod"),
                     F("delivery_address", "object", "required for delivery: " + ", ".join(a[0] for a in ADDR)),
                     F("phone", "string", "pickup orders"), F("notes", "string", "optional")],
             ex={"fulfillment": "delivery", "delivery_address": {"full_name": "Ada", "phone": "9876543210", "line1": "1 Main St", "city": "Kolkata", "postal_code": "700001"}},
             ok='201 {"orders": [...], "message": "..."}', err="400 empty cart/validation · 409 out of stock or option unavailable"),
        dict(m="GET", p="/api/orders", auth="buyer", s="Your orders, newest first. Optional <code>?status=</code>.", ok='200 {"orders": [...]}'),
        dict(m="GET", p="/api/orders/<order_id>", auth="any",
             s="One order. Visible to its buyer and its seller only. For the seller the response also has <code>buyer</code> details, per-item <code>current_stock</code>/<code>stock_status</code> and <code>next_statuses</code>.",
             ok='200 {"order": {...}}', err="404"),
        dict(m="POST", p="/api/orders/<order_id>/cancel", auth="buyer", s="Cancel your order while it is placed or confirmed. Stock is returned.", ok='200 {"order": {...}}', err="409 too late to cancel"),
    ]),
    ("Admin console", "Everything an admin needs to run the store. Products are always sold by the store.", [
        dict(m="GET", p="/api/seller/products", auth="admin", s="Your inventory, including hidden products.", ok='200 {"items": [...]}'),
        dict(m="POST", p="/api/seller/products", auth="admin", s="Create a product. Seller name and city are set from the store.",
             fields=[F("title", "string", "2-150"), F("price", "number", "> 0"), F("category", "string"), F("stock", "int", "≥ 0"),
                     F("description", "string"), F("tags", "string[]"), F("images", "string[] (URLs)", "max 8"),
                     F("delivery_available", "bool", "default true"), F("pickup_available", "bool"), F("pickup_address", "string", "blank = store address"),
                     F("delivery_fee", "number"), F("is_active", "bool")],
             ex={"title": "Mug", "price": 9.5, "category": "Kitchen", "stock": 20}, ok='201 {"product": {...}}', err="400 validation (enable delivery or pickup)"),
        dict(m="GET", p="/api/seller/products/<product_id>", auth="admin", s="One of your products.", ok='200 {"product": {...}}', err="404"),
        dict(m="PATCH", p="/api/seller/products/<product_id>", auth="admin", s="Update any product field.", ex={"price": 8, "stock": 25}, ok='200 {"product": {...}}'),
        dict(m="DELETE", p="/api/seller/products/<product_id>", auth="admin", s="Remove from the store (hidden, kept for order history).", ok='200 {"message": "..."}'),
        dict(m="GET", p="/api/seller/orders", auth="admin", s="Orders received. Optional <code>?status=</code>.", ok='200 {"orders": [...]}'),
        dict(m="PATCH", p="/api/seller/orders/<order_id>/status", auth="admin",
             s="Move an order along: placed → confirmed → shipped / ready_for_pickup → delivered. "
               "<b>Marking an order shipped requires a tracking number or link</b>, which the buyer then sees. "
               "Cancelling is allowed until delivered; <b>cancelling after confirming needs a reason</b> (the buyer is notified with it).",
             fields=[F("status", "string"), F("tracking", "string", "tracking number or http(s) link; required for shipped, ≤300"),
                     F("note", "string", "cancellation reason, ≤300")], ex={"status": "shipped", "tracking": "https://track.example.com/AB123"},
             ok='200 {"order": {...}}', err="400 tracking/reason required · 409 invalid transition"),
        dict(m="GET", p="/api/seller/stats", auth="admin", s="Dashboard numbers: product counts, low stock, orders by status, revenue.", ok='200 {...}'),
    ]),
    ("Notifications", "Also pushed live over the WebSocket below.", [
        dict(m="GET", p="/api/notifications", auth="any", s="Your latest 30 notifications and the unread count.", ok='200 {"items": [...], "unread_count": 2}'),
        dict(m="POST", p="/api/notifications/<notification_id>/read", auth="any", s="Mark one as read.", ok='200 {"message": "ok"}', err="404"),
        dict(m="POST", p="/api/notifications/read-all", auth="any", s="Mark all as read.", ok='200 {"message": "ok"}'),
    ]),
    ("Realtime", "WebSocket push for notifications.", [
        dict(m="POST", p="/api/ws-ticket", auth="any",
             s="Get a single-use ticket (valid 30 s) for the WebSocket. Browsers need this because the session cookie is httpOnly.",
             ok='200 {"ticket": "...", "expires_in": 30}'),
        dict(m="WS", p="/api/ws", auth="any",
             s="Open a WebSocket, then <b>immediately</b> send <code>{\"ticket\": \"&lt;ticket&gt;\"}</code> (or <code>{\"token\": \"&lt;JWT&gt;\"}</code> for scripts). The server replies <code>{\"type\": \"ready\"}</code> and then pushes "
               "<code>{\"type\": \"notification\", \"notification\": {...}}</code>. Send the text <code>ping</code> about every 25 s (reply: <code>pong</code>). Invalid token: the socket is closed.",
             ok="const ws = new WebSocket('wss://HOST/api/ws'); ws.onopen = () => ws.send(JSON.stringify({ticket}));"),
    ]),
]

ERRORS = [("400", "Validation failed"), ("401", "Missing/expired/invalid token or bad credentials"), ("403", "Wrong role or not allowed"),
          ("404", "Not found (also for things you don't own)"), ("409", "Conflict: duplicates, out of stock, invalid status change"),
          ("429", "Too many failed attempts")]


def documented_routes() -> set[tuple[str, str]]:
    """(METHOD, path) pairs covered by this page, for the completeness test."""
    return {(e["m"], e["p"]) for _, _, eps in GROUPS for e in eps}
