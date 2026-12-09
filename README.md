# E-Commerce Server

Flask + MongoDB REST API for a two-sided marketplace: **buyers** browse, search and order; **sellers** manage inventory and fulfil orders.
Payment is **cash on delivery (COD) only** for now; the API is structured so more methods can be added in one place.
Everything is ready to move to SQL later — see [Migrating to SQL](#migrating-to-sql).

> The React front end lives in the sibling `client/` repository. Full endpoint docs: **[APIS.md](APIS.md)**.

## Features
* Buyer and seller accounts (JWT auth, hashed passwords, role-protected routes, login throttling)
* Product search (text), filters (category, price, city, stock, rating, **delivery / pickup**) and 8 sort orders, with pagination
* Server-side cart grouped by seller; checkout creates one order per seller, choosing delivery or pickup per seller
* Atomic stock reservation (no overselling, rollback on failure), restock on cancel
* Order lifecycle with COD payment tracking, seller dashboard stats, verified-purchase reviews
* MongoDB now, SQL migration script included

## Quick start

Requires Python 3.10+ and (optionally) a MongoDB server.

```powershell
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env            # then edit values

# Option A – real MongoDB (mongod running on MONGO_URI)
python -m scripts.seed            # optional demo data
python run.py

# Option B – no MongoDB installed: in-memory fake DB with demo data
#   set USE_MOCK_DB=true and SEED_ON_START=true in .env (needs: pip install -r requirements-dev.txt)
python run.py
```
API runs on <http://localhost:5000>. Demo accounts (password `Password#123`): `buyer@example.com`, `seller1@example.com`, `seller2@example.com`.

### Tests
```powershell
pip install -r requirements-dev.txt
python -m pytest
```

### Configuration (`.env`)
| Variable | Default | Purpose |
|---|---|---|
| `APP_ENV` | `development` | `production` refuses the default `SECRET_KEY` |
| `SECRET_KEY` | dev key | JWT signing key – **set a long random value in production** |
| `JWT_EXPIRES_HOURS` | `24` | Token lifetime |
| `MONGO_URI` / `MONGO_DB_NAME` | `mongodb://localhost:27017` / `ecommerce` | Database |
| `USE_MOCK_DB` / `SEED_ON_START` | `false` | In-memory DB / auto-seed (mock only) |
| `CORS_ORIGINS` | `http://localhost:5173` | Allowed browser origins (comma separated) |

## Directory structure
```
server/
├── run.py                    # entry point (python run.py / flask --app run run)
├── config.py                 # Config class, reads env vars
├── requirements*.txt         # runtime / dev / migration dependencies
├── .env.example
├── APIS.md                   # endpoint reference
├── app/
│   ├── __init__.py           # create_app(): CORS, DB, blueprints, error handlers
│   ├── db.py                 # Mongo connection + indexes
│   ├── auth.py               # password hashing, JWT, @login_required / @role_required, LoginThrottle
│   ├── utils.py              # ApiError, serialize(), request validators
│   └── routes/
│       ├── auth.py           # /api/auth      register, login, profile
│       ├── products.py       # /api/products  search, detail, categories, reviews
│       ├── cart.py           # /api/cart      buyer cart
│       ├── orders.py         # /api/orders    checkout (COD), history, cancel, status engine
│       └── seller.py         # /api/seller    inventory CRUD, orders, stats
├── migrations/
│   └── mongo_to_sql.py       # MongoDB → SQL (SQLAlchemy models + copy routine)
├── scripts/
│   └── seed.py               # demo data
└── tests/                    # pytest (uses mongomock; no DB needed)
```

## Data model (MongoDB collections)
| Collection | Key fields |
|---|---|
| `users` | `name, email (unique), password_hash, role, phone, city, shop_name?, default_address?, is_active` |
| `products` | `seller_id, title, price, category, stock, tags[], images[], city, delivery_available, pickup_available, pickup_address, delivery_fee, is_active, rating_avg, sold_count` |
| `carts` | `user_id (unique), items[{product_id, quantity}]` |
| `orders` | `order_number, buyer_id, seller_id, items[] (price snapshot), subtotal, delivery_fee, total, fulfillment, delivery_address, payment{method,status}, status, status_history[]` |
| `reviews` | `product_id, user_id, rating, comment` (unique per product+user) |

References are ObjectIds and money is a plain number rounded to 2 dp – both map directly to SQL foreign keys and `NUMERIC`.

## Migrating to SQL
`migrations/mongo_to_sql.py` defines the relational schema (SQLAlchemy 2.0) and copies all data, converting ObjectId references into integer foreign keys (original ids are kept in `legacy_mongo_id`) and arrays into child tables (`product_images`, `product_tags`, `order_items`, `order_status_history`, `cart_items`).

```powershell
pip install -r requirements-migrate.txt psycopg[binary]
python -m migrations.mongo_to_sql --print-ddl                                   # review the schema
python -m migrations.mongo_to_sql --sql-url postgresql+psycopg://u:p@host/shop --dry-run
python -m migrations.mongo_to_sql --sql-url postgresql+psycopg://u:p@host/shop
```
After migrating, replace the Mongo calls inside `app/routes/*.py` with SQL queries (all data access is in those files and `db.py`) or put a repository layer in front of them. The migration is covered by a test (`tests/test_api.py::test_mongo_to_sql`).

## Code reference (javadoc-style)

### `config.Config`
Class holding settings. **`Config.validate()`** – raises `RuntimeError` if `APP_ENV=production` and `SECRET_KEY` is the default.

### `app.create_app(overrides=None) -> Flask`
Application factory. `@param overrides` dict of config values (tests pass `{"USE_MOCK_DB": True}`). `@return` configured Flask app with all blueprints, CORS and JSON error handlers.

### `app.db`
* `init_db(app)` – connects (real or `mongomock`) and stores the database in `app.extensions["mongo_db"]`.
* `get_db()` – `@return` the active `Database` inside a request.
* `ensure_indexes(db)` – idempotently creates indexes (unique email, product/seller/order lookups).

### `app.auth`
* `hash_password(password) -> str` / `verify_password(hash, password) -> bool`
* `create_token(user) -> str` – signed HS256 JWT containing `sub` (user id) and `role`.
* `login_required` – decorator; `@throws ApiError(401)` if the token is missing/invalid/expired; sets `flask.g.user`.
* `role_required(role)` – decorator factory; `@throws ApiError(403)` if the role differs.
* `optional_user() -> dict | None`
* `LoginThrottle` – `check(key)`, `fail(key)`, `reset(key)`; 8 failures per 15 min per email+IP (in memory).

### `app.utils`
* `ApiError(message, status=400, details=None)` – rendered as `{"error": message}`.
* `serialize(doc)` – ObjectId→str, `_id`→`id`, datetimes→ISO, strips `password_hash`.
* `oid(value, label)` – parse an ObjectId or `@throws ApiError(400)`.
* `json_body()` – `@return` request JSON object or `@throws ApiError(400)`.
* `get_str / get_num / get_bool / get_str_list` – validators that return the cleaned value or `@throws ApiError(400)`.
* `query_int / query_float` – validated query-string helpers.

### `app.routes.products`
* `build_product_filter(args) -> dict` – `@param args` query args; `@return` MongoDB filter implementing `q`, `category`, `city`, `price`, `fulfillment`, etc.
* `SORTS` – mapping of sort name → Mongo sort spec.

### `app.routes.cart`
* `build_cart_view(user_id) -> dict` – cart grouped by seller with live prices, availability and fulfilment options.

### `app.routes.orders`
* `next_statuses(order) -> list[str]` – statuses an order may move to (honours delivery vs pickup).
* `apply_status(order, new_status, actor, note="") -> dict` – validates transition, records history, marks COD paid on `delivered`, restocks on `cancelled`. `@throws ApiError(409)` for invalid or racing transitions.
* `restock(order)` – returns reserved stock to inventory.
* `checkout()` – see [APIS.md](APIS.md#orders-buyer); reserves stock atomically and rolls back on failure.

### `app.routes.seller`
* `parse_product(data, partial=False) -> dict` – validates a product payload.

### `migrations.mongo_to_sql`
* `migrate(mongo_db, sql_url, dry_run=False, engine=None) -> dict[str, int]` – copies all collections; `@return` row counts per table.

## Security notes
* Passwords hashed with Werkzeug (scrypt/pbkdf2); never returned by the API.
* Ownership is enforced server-side (sellers touch only their products/orders; buyers only their cart/orders).
* All input validated; prices and totals are computed on the server from stored prices.
* Before going live: set `SECRET_KEY`, serve over HTTPS, run behind gunicorn/waitress (not the Flask dev server), and use a shared store (e.g. Redis) for rate limiting if you run multiple processes.
