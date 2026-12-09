"""Account routes: register, login, profile. Mounted at ``/api/auth``."""
import hmac
import re
import secrets

from flask import Blueprint, current_app, g, jsonify, make_response, request
from pymongo.errors import DuplicateKeyError

from ..auth import clear_session_cookie, create_token, set_session_cookie, hash_password, login_required, login_throttle, verify_password
from ..db import get_db
from ..utils import ApiError, get_str, json_body, serialize, utcnow

bp = Blueprint("auth", __name__, url_prefix="/api/auth")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ROLES = ("buyer", "admin")
_DUMMY_HASH = hash_password("not-a-real-password")


def _check_password_strength(password) -> str:
    """Require 8-128 chars with an upper-case, lower-case, digit and special character."""
    if not isinstance(password, str):
        raise ApiError("Password is required")
    problems = []
    if not 8 <= len(password) <= 128:
        problems.append("be 8-128 characters long")
    if not re.search(r"[A-Z]", password):
        problems.append("have an upper-case letter")
    if not re.search(r"[a-z]", password):
        problems.append("have a lower-case letter")
    if not re.search(r"\d", password):
        problems.append("have a number")
    if not re.search(r"[^A-Za-z0-9\s]", password):
        problems.append("have a special character (e.g. ! @ # $)")
    if problems:
        raise ApiError("Password must " + ", ".join(problems), details=problems)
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


def check_admin_pin(pin) -> None:
    """Raise unless ``pin`` matches the configured ADMIN_PIN (throttled per IP)."""
    key = f"pin|{request.remote_addr}"
    login_throttle.check(key)
    expected = current_app.config["ADMIN_PIN"]
    if not expected or not isinstance(pin, str) or not hmac.compare_digest(pin.encode(), expected.encode()):
        login_throttle.fail(key)
        raise ApiError("Invalid admin PIN", 403)
    login_throttle.reset(key)


USERNAME_RE = re.compile(r"^[a-z][a-z0-9_.]{2,29}$")
PHONE_RE = re.compile(r"^\+?\d{7,15}$")


def _username(data: dict, required: bool) -> str | None:
    value = get_str(data, "username", required=required, max_len=30)
    if value is None:
        return None
    value = value.lower()
    if not USERNAME_RE.match(value):
        raise ApiError("Username must be 3-30 characters: start with a letter, then letters, digits, '_' or '.'")
    return value


def _phone(data: dict, required: bool = False) -> str | None:
    value = get_str(data, "phone", required=required, max_len=25)
    if value is None:
        return None
    value = re.sub(r"[\s\-()]", "", value)
    if not PHONE_RE.match(value):
        raise ApiError("Enter a valid phone number (7-15 digits, optional leading +)")
    return value


def _ensure_unique(db, field: str, value, exclude_id=None) -> None:
    query: dict = {field: value}
    if exclude_id is not None:
        query["_id"] = {"$ne": exclude_id}
    if db.users.find_one(query):
        raise ApiError(f"An account with this {field} already exists", 409)


def _generate_username(db, name: str) -> str:
    """Build a unique username from a full name, e.g. 'Anish Banerjee' -> 'anish.banerjee4821'."""
    base = re.sub(r"[^a-z0-9]+", ".", name.lower()).strip(".")[:20].strip(".")
    if not base or not base[0].isalpha():
        base = "user." + base if base else "user"
    for _ in range(20):
        candidate = f"{base}{secrets.randbelow(9000) + 1000}"
        if not db.users.find_one({"username": candidate}):
            return candidate
    return f"{base}{secrets.token_hex(4)}"


@bp.post("/register")
def register():
    """Create a buyer or admin account and return ``{token, user}``.

    * buyer: name, email, password; username optional (generated from the name if omitted).
    * admin: name, username, password, ``admin_pin`` and at least one of email / phone.
      Admins always belong to the single configured store.
    """
    data = json_body()
    role = data.get("role", "buyer")
    if role not in ROLES:
        raise ApiError("'role' must be 'buyer' or 'admin'")
    if role == "admin":
        check_admin_pin(data.get("admin_pin"))

    name = get_str(data, "name", max_len=100)
    email = get_str(data, "email", required=role == "buyer", max_len=254)
    if email is not None:
        email = email.lower()
        if not EMAIL_RE.match(email):
            raise ApiError("Invalid email address")
    phone = _phone(data)
    if role == "admin" and not (email or phone):
        raise ApiError("Enter an email or a phone number")
    username = _username(data, required=role == "admin")

    db = get_db()
    if username is None:
        username = _generate_username(db, name)
    user = {
        "name": name,
        "username": username,
        "password_hash": hash_password(_check_password_strength(data.get("password"))),
        "role": role,
        "is_active": True,
        "created_at": utcnow(),
    }
    if email:
        user["email"] = email
    if phone:
        user["phone"] = phone
    if role == "buyer":
        user["city"] = get_str(data, "city", required=False, max_len=100, default="")
    else:
        user["shop_name"] = current_app.config["STORE_NAME"]
    for field, value in (("username", username), ("email", email), ("phone", phone)):
        if value:
            _ensure_unique(db, field, value)
    try:
        user["_id"] = db.users.insert_one(user).inserted_id
    except DuplicateKeyError:
        raise ApiError("An account with this email or username already exists", 409)
    token = create_token(user)
    resp = make_response(jsonify(token=token, user=serialize(user)), 201)
    return set_session_cookie(resp, token)


@bp.post("/login")
def login():
    """Exchange email / username / phone + password for ``{token, user}``."""
    data = json_body()
    ident = get_str(data, "identifier", required=False, max_len=254) or get_str(data, "email", max_len=254)
    ident = ident.lower()
    key = f"{ident}|{request.remote_addr}"
    login_throttle.check(key)
    phone = re.sub(r"[\s\-()]", "", ident)
    conditions = [{"email": ident}, {"username": ident}]
    if PHONE_RE.match(phone):
        conditions.append({"phone": phone})
    user = get_db().users.find_one({"$or": conditions, "is_active": True})
    # Always run one hash check so response time doesn't reveal whether an account exists.
    stored = user["password_hash"] if user else _DUMMY_HASH
    ok = verify_password(stored, str(data.get("password", ""))[:128])
    if not user or not ok:
        login_throttle.fail(key)
        raise ApiError("Invalid credentials", 401)
    login_throttle.reset(key)
    token = create_token(user)
    return set_session_cookie(make_response(jsonify(token=token, user=serialize(user))), token)


@bp.post("/logout")
def logout():
    """Clear the session cookie."""
    return clear_session_cookie(make_response(jsonify(message="Logged out")))


@bp.get("/me")
@login_required
def me():
    """Return the current user's profile."""
    return jsonify(user=serialize(g.user))


@bp.patch("/me")
@login_required
def update_me():
    """Update profile fields: name, phone, city (buyers), default_address."""
    data = json_body()
    updates: dict = {}
    db = get_db()
    if "name" in data:
        updates["name"] = get_str(data, "name", max_len=100)
    if "phone" in data:
        phone = _phone(data)
        if phone:
            _ensure_unique(db, "phone", phone, g.user["_id"])
            updates["phone"] = phone
        elif g.user.get("email"):  # an account must keep at least one contact
            updates["phone"] = ""
    if "city" in data and g.user["role"] == "buyer":
        updates["city"] = get_str(data, "city", required=False, max_len=100, default="")
    if "default_address" in data:
        addr = data["default_address"]
        updates["default_address"] = None if addr is None else _address(addr if isinstance(addr, dict) else {})
    if not updates:
        raise ApiError("Nothing to update")
    db.users.update_one({"_id": g.user["_id"]}, {"$set": updates})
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
