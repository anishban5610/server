"""Account routes: register, login, profile. Mounted at ``/api/auth``."""
import hmac
import re

from flask import Blueprint, current_app, g, jsonify, request

from ..auth import create_token, hash_password, login_required, login_throttle, verify_password
from ..db import get_db
from ..utils import ApiError, get_str, json_body, serialize, utcnow

bp = Blueprint("auth", __name__, url_prefix="/api/auth")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ROLES = ("buyer", "admin")


def _check_password_strength(password) -> str:
    if not isinstance(password, str) or len(password) < 8 or len(password) > 128:
        raise ApiError("Password must be 8-128 characters")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise ApiError("Password must contain at least one letter and one digit")
    return password


def _address(data: dict) -> dict:
    """Validate a delivery-address object."""
    return {
        "full_name": get_str(data, "full_name", max_len=100),
        "phone": get_str(data, "phone", min_len=7, max_len=20),
        "line1": get_str(data, "line1", max_len=200),
        "line2": get_str(data, "line2", required=False, max_len=200, default=""),
        "city": get_str(data, "city", max_len=100),
        "state": get_str(data, "state", required=False, max_len=100, default=""),
        "postal_code": get_str(data, "postal_code", max_len=20),
    }


def _check_admin_pin(pin) -> None:
    """Raise unless ``pin`` matches the configured ADMIN_PIN (throttled per IP)."""
    key = f"pin|{request.remote_addr}"
    login_throttle.check(key)
    expected = current_app.config["ADMIN_PIN"]
    if not expected or not isinstance(pin, str) or not hmac.compare_digest(pin.encode(), expected.encode()):
        login_throttle.fail(key)
        raise ApiError("Invalid admin PIN", 403)
    login_throttle.reset(key)


@bp.post("/register")
def register():
    """Create a buyer or admin account and return ``{token, user}``.

    Admin accounts additionally require the secret ``admin_pin`` (config ``ADMIN_PIN``).
    """
    data = json_body()
    email = get_str(data, "email", max_len=254).lower()
    if not EMAIL_RE.match(email):
        raise ApiError("Invalid email address")
    role = data.get("role", "buyer")
    if role not in ROLES:
        raise ApiError("'role' must be 'buyer' or 'admin'")
    if role == "admin":
        _check_admin_pin(data.get("admin_pin"))
    user = {
        "name": get_str(data, "name", max_len=100),
        "email": email,
        "password_hash": hash_password(_check_password_strength(data.get("password"))),
        "role": role,
        "phone": get_str(data, "phone", required=False, min_len=7, max_len=20, default=""),
        "city": get_str(data, "city", required=False, max_len=100, default=""),
        "is_active": True,
        "created_at": utcnow(),
    }
    if role == "admin":
        user["shop_name"] = get_str(data, "shop_name", min_len=2, max_len=100)
        user["shop_description"] = get_str(data, "shop_description", required=False, max_len=1000, default="")
    db = get_db()
    if db.users.find_one({"email": email}):
        raise ApiError("An account with this email already exists", 409)
    user["_id"] = db.users.insert_one(user).inserted_id
    return jsonify(token=create_token(user), user=serialize(user)), 201


@bp.post("/login")
def login():
    """Exchange email + password for ``{token, user}``."""
    data = json_body()
    email = get_str(data, "email").lower()
    key = f"{email}|{request.remote_addr}"
    login_throttle.check(key)
    user = get_db().users.find_one({"email": email, "is_active": True})
    if not user or not verify_password(user["password_hash"], str(data.get("password", ""))):
        login_throttle.fail(key)
        raise ApiError("Invalid email or password", 401)
    login_throttle.reset(key)
    return jsonify(token=create_token(user), user=serialize(user))


@bp.get("/me")
@login_required
def me():
    """Return the current user's profile."""
    return jsonify(user=serialize(g.user))


@bp.patch("/me")
@login_required
def update_me():
    """Update profile fields: name, phone, city, default_address, shop_* (sellers)."""
    data = json_body()
    updates: dict = {}
    if "name" in data:
        updates["name"] = get_str(data, "name", max_len=100)
    for field in ("phone", "city"):
        if field in data:
            updates[field] = get_str(data, field, required=False, max_len=100, default="")
    if "default_address" in data:
        addr = data["default_address"]
        updates["default_address"] = None if addr is None else _address(addr if isinstance(addr, dict) else {})
    if g.user["role"] == "admin":
        if "shop_name" in data:
            updates["shop_name"] = get_str(data, "shop_name", min_len=2, max_len=100)
        if "shop_description" in data:
            updates["shop_description"] = get_str(data, "shop_description", required=False, max_len=1000, default="")
    if not updates:
        raise ApiError("Nothing to update")
    db = get_db()
    db.users.update_one({"_id": g.user["_id"]}, {"$set": updates})
    if "shop_name" in updates:  # keep denormalised copy on products fresh
        db.products.update_many({"seller_id": g.user["_id"]}, {"$set": {"seller_name": updates["shop_name"]}})
    return jsonify(user=serialize(db.users.find_one({"_id": g.user["_id"]})))


@bp.post("/change-password")
@login_required
def change_password():
    """Change password; requires ``current_password`` and ``new_password``."""
    data = json_body()
    if not verify_password(g.user["password_hash"], str(data.get("current_password", ""))):
        raise ApiError("Current password is incorrect", 403)
    new_hash = hash_password(_check_password_strength(data.get("new_password")))
    get_db().users.update_one({"_id": g.user["_id"]}, {"$set": {"password_hash": new_hash}})
    return jsonify(message="Password updated")
