# API Reference

Base URL (dev): `http://localhost:5000` — every endpoint lives under `/api`.
All request/response bodies are JSON. Timestamps are ISO-8601 UTC strings; ids are 24-char hex strings.

**Auth:** protected endpoints need `Authorization: Bearer <token>` (token comes from register/login, valid `JWT_EXPIRES_HOURS`, default 24h).
Roles: `buyer`, `seller`. A wrong role returns `403`.

**Errors** always look like `{"error": "message"}`.

| Status | Meaning |
|---|---|
| 400 | Validation failed / bad input |
| 401 | Missing, expired or invalid token / bad credentials |
| 403 | Wrong role or not allowed |
| 404 | Not found (also used for resources you don't own) |
| 409 | Conflict (duplicate email, out of stock, invalid status transition) |
| 429 | Too many failed logins |

Contents: [Health](#health) · [Auth](#auth) · [Catalogue](#catalogue-public) · [Reviews](#reviews) · [Cart](#cart-buyer) · [Orders](#orders-buyer) · [Seller](#seller-console) · [Order lifecycle](#order-lifecycle)

---

## Health
### `GET /api/health`
→ `200 {"status":"ok"}`

---

## Auth

### `POST /api/auth/register`
Create a buyer or seller account.

| Field | Type | Notes |
|---|---|---|
| `name` | string | required, ≤100 |
| `email` | string | required, unique (case-insensitive) |
| `password` | string | required, 8–128 chars, ≥1 letter and ≥1 digit |
| `role` | `"buyer"` \| `"seller"` | default `buyer` |
| `shop_name` | string | **required for sellers**, 2–100 |
| `shop_description`, `phone`, `city` | string | optional |

```bash
curl -X POST localhost:5000/api/auth/register -H "Content-Type: application/json" \
  -d '{"name":"Sam","email":"sam@shop.com","password":"Secret123","role":"seller","shop_name":"Sam Store"}'
```
→ `201 {"token":"...","user":{...}}` · `409` email already used.

### `POST /api/auth/login`
Body `{"email","password"}` → `200 {"token","user"}` · `401` invalid · `429` after 8 failures in 15 min.

### `GET /api/auth/me` 🔒
→ `200 {"user":{...}}`

### `PATCH /api/auth/me` 🔒
Any of `name`, `phone`, `city`, `default_address` (object or `null`), and for sellers `shop_name`, `shop_description`.
`default_address` fields: `full_name, phone, line1, line2?, city, state?, postal_code`.
→ `200 {"user"}`. Changing `shop_name` updates the name shown on the seller's products.

### `POST /api/auth/change-password` 🔒
Body `{"current_password","new_password"}` → `200 {"message"}` · `403` wrong current password.

---

## Catalogue (public)

### `GET /api/products` — search, filter, sort, paginate
Only active products are returned. All parameters are optional and combine with AND.

| Param | Example | Description |
|---|---|---|
| `q` | `q=cast iron` | Every word must appear in title, description, tags, category or shop name (case-insensitive) |
| `category` | `Kitchen` | Exact (case-insensitive) |
| `city` | `Boston` | Exact (case-insensitive) |
| `seller_id` | `65f...` | Products of one seller |
| `tag` | `bluetooth` | Exact tag |
| `min_price`, `max_price` | `10`, `50` | Inclusive |
| `in_stock` | `true` | Only `stock > 0` |
| `min_rating` | `4` | Average rating ≥ value |
| `fulfillment` | `delivery` \| `pickup` \| `any` | Products that can be delivered / collected in person |
| `sort` | see below | default `newest` |
| `page`, `limit` | `1`, `12` | `limit` max 100 |

`sort` values: `newest`, `oldest`, `price_asc`, `price_desc`, `name_asc`, `name_desc`, `rating`, `popularity` (units sold).

```bash
curl "localhost:5000/api/products?q=mug&fulfillment=pickup&max_price=40&sort=price_asc&page=1&limit=12"
```
→ `200`
```json
{"items":[{"id":"…","title":"…","price":32.0,"category":"Kitchen","stock":25,"tags":[],"images":[],
           "city":"Chicago","delivery_available":true,"pickup_available":true,"pickup_address":"…",
           "delivery_fee":5.0,"seller_id":"…","seller_name":"…","rating_avg":0,"rating_count":0,"sold_count":0,
           "created_at":"…"}],
 "page":1,"limit":12,"total":1,"pages":1,"sort":"price_asc"}
```

### `GET /api/products/categories`
Filter-menu data → `{"categories":[{"name","count"}],"cities":[...],"price_range":{"min","max"}}`

### `GET /api/products/<id>`
→ `200 {"product":{...}}` · `404` if missing or deactivated.

---

## Reviews

### `GET /api/products/<id>/reviews`
→ `200 {"reviews":[{"rating","comment","user_name","created_at"}]}`

### `POST /api/products/<id>/reviews` 🔒 buyer
Body `{"rating":1-5,"comment":"…"}`. Creates or updates your review and recalculates the product rating.
`403` unless you have a **delivered** order containing the product.

---

## Cart (buyer) 🔒
The cart is stored on the server. Every cart endpoint returns the full cart:

```json
{"cart":{"groups":[{"seller_id":"…","seller_name":"…","subtotal":20.0,
          "delivery_available":true,"pickup_available":true,"delivery_fee":2.5,"pickup_address":"…",
          "items":[{"product":{…},"quantity":2,"line_total":20.0,"available":true}]}],
         "item_count":2,"subtotal":20.0,"has_unavailable":false}}
```
Items are grouped by seller (each group becomes one order). `delivery_available`/`pickup_available` are true only if *all* items in the group support it.

| Endpoint | Body | Notes |
|---|---|---|
| `GET /api/cart` | – | |
| `POST /api/cart/items` | `{"product_id","quantity?"=1}` | Adds (increments). `409` if above stock; `400` for your own product. → `201` |
| `PUT /api/cart/items/<product_id>` | `{"quantity"}` | Sets quantity; `0` removes |
| `DELETE /api/cart/items/<product_id>` | – | Remove line |
| `DELETE /api/cart` | – | Empty cart |

---

## Orders (buyer)

### `POST /api/orders/checkout` 🔒 buyer
Converts the cart into **one order per seller**. Stock is reserved atomically; if any line can't be satisfied nothing is ordered (`409`).

| Field | Type | Notes |
|---|---|---|
| `payment_method` | `"cod"` | Only cash on delivery is supported (default `cod`); anything else → `400` |
| `fulfillment` | `"delivery"` \| `"pickup"` \| `{"<seller_id>":"delivery"\|"pickup"}` | One value for all, or choose per seller |
| `delivery_address` | object | Required if any order is delivery: `full_name, phone, line1, line2?, city, state?, postal_code` |
| `phone` | string | Required for pickup-only checkouts |
| `notes` | string | optional ≤500 |

```bash
curl -X POST localhost:5000/api/orders/checkout -H "Authorization: Bearer $T" -H "Content-Type: application/json" \
  -d '{"payment_method":"cod","fulfillment":"delivery","delivery_address":{"full_name":"Bea","phone":"5551112222","line1":"9 Elm St","city":"Boston","postal_code":"02110"}}'
```
→ `201 {"orders":[Order,…],"message":"…"}`

**Order object**
```json
{"id":"…","order_number":"ORD-250101-A1B2C3","buyer_id":"…","buyer_name":"…","buyer_phone":"…",
 "seller_id":"…","seller_name":"…",
 "items":[{"product_id":"…","title":"…","price":10.0,"quantity":2,"image":"…","line_total":20.0}],
 "subtotal":20.0,"delivery_fee":2.5,"total":22.5,
 "fulfillment":"delivery","delivery_address":{…}|null,"pickup_address":"…"|null,
 "payment":{"method":"cod","status":"pending|paid","paid_at":null},
 "status":"placed","notes":"","status_history":[{"status","at","by","note"}],
 "created_at":"…","updated_at":"…"}
```
Delivery fee = the highest `delivery_fee` among that seller's items (0 for pickup).

### `GET /api/orders` 🔒 buyer
Your orders, newest first. Optional `?status=placed|confirmed|out_for_delivery|ready_for_pickup|delivered|cancelled`. → `{"orders":[…]}`

### `GET /api/orders/<id>` 🔒
Visible to the buyer and the seller of the order only (`404` otherwise). Sellers also receive `next_statuses`.

### `POST /api/orders/<id>/cancel` 🔒 buyer
Allowed while `placed` or `confirmed`. Stock is returned. → `200 {"order"}` · `409` otherwise.

---

## Seller console 🔒 seller

### Products
Product fields:

| Field | Type | Notes |
|---|---|---|
| `title` | string | required 2–150 |
| `price` | number | required, > 0 |
| `category` | string | required |
| `stock` | integer | required, ≥ 0 |
| `description` | string | ≤5000 |
| `tags` | string[] | ≤15, stored lowercase |
| `images` | string[] | image URLs, ≤8 |
| `city` | string | defaults to the seller's city |
| `delivery_available` | bool | default `true` |
| `pickup_available` | bool | default `false`; needs `pickup_address` |
| `pickup_address` | string | required when pickup is available |
| `delivery_fee` | number | default 0 |
| `is_active` | bool | hide/show listing |

At least one of delivery/pickup must be enabled.

| Endpoint | Description |
|---|---|
| `GET /api/seller/products` | Your products (including inactive) → `{"items":[…]}` |
| `POST /api/seller/products` | Create → `201 {"product"}` |
| `GET /api/seller/products/<id>` | One of yours |
| `PATCH /api/seller/products/<id>` | Partial update (any field above) |
| `DELETE /api/seller/products/<id>` | Removes the listing from the store (soft delete: `is_active=false`, order history stays intact) |

### Orders
| Endpoint | Description |
|---|---|
| `GET /api/seller/orders?status=` | Orders for your products → `{"orders":[…]}` each with `next_statuses` |
| `PATCH /api/seller/orders/<id>/status` | Body `{"status","note?"}` – advance the order (see lifecycle) |

### `GET /api/seller/stats`
```json
{"active_products":12,"out_of_stock":1,"low_stock":[{"id","title","stock"}],
 "orders_by_status":{"placed":2,"confirmed":0,"out_for_delivery":0,"ready_for_pickup":0,"delivered":5,"cancelled":1},
 "revenue_collected":340.5,"cash_pending":120.0}
```
`revenue_collected` = cash already received (delivered orders); `cash_pending` = value of open orders.

---

## Order lifecycle

```
Delivery:  placed → confirmed → out_for_delivery → delivered
Pickup:    placed → confirmed → ready_for_pickup → delivered
Any open state (before delivered) → cancelled   (sellers anytime; buyers while placed/confirmed)
```
* `delivered` = cash collected: `payment.status` becomes `paid`, `sold_count` is incremented.
* `cancelled` returns the stock to inventory.
* Invalid jumps return `409`.
