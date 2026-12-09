"""Password hashing, JWT handling and route-protection decorators."""
import time
from datetime import timedelta
from functools import wraps

import jwt
from flask import current_app, g, request
from werkzeug.security import check_password_hash, generate_password_hash

from .db import get_db
from .utils import ApiError, oid, utcnow


def hash_password(password: str) -> str:
    """Return a salted hash of ``password``."""
    return generate_password_hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Check ``password`` against a stored hash."""
    return check_password_hash(password_hash, password)


def create_token(user: dict) -> str:
    """Issue a signed JWT for ``user`` (a users-collection document)."""
    now = utcnow()
    payload = {
        "sub": str(user["_id"]),
        "role": user["role"],
        "iat": now,
        "exp": now + timedelta(hours=current_app.config["JWT_EXPIRES_HOURS"]),
    }
    return jwt.encode(payload, current_app.config["SECRET_KEY"], algorithm="HS256")


def set_session_cookie(resp, token: str):
    """Attach the login token as an httpOnly cookie (JavaScript can never read it)."""
    cfg = current_app.config
    resp.set_cookie(cfg["SESSION_COOKIE"], token, max_age=cfg["JWT_EXPIRES_HOURS"] * 3600, httponly=True,
                    secure=cfg["COOKIE_SECURE"], samesite="Lax", path="/")
    return resp


def clear_session_cookie(resp):
    cfg = current_app.config
    resp.delete_cookie(cfg["SESSION_COOKIE"], path="/", secure=cfg["COOKIE_SECURE"], httponly=True, samesite="Lax")
    return resp


def user_from_token(token: str) -> dict:
    """Return the active user a JWT belongs to, or raise a 401 ApiError."""
    try:
        payload = jwt.decode(token, current_app.config["SECRET_KEY"], algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        raise ApiError("Session expired, please log in again", 401)
    except jwt.InvalidTokenError:
        raise ApiError("Invalid token", 401)
    user = get_db().users.find_one({"_id": oid(payload["sub"]), "is_active": True})
    if not user:
        raise ApiError("Account not found or disabled", 401)
    return user


def _user_from_request() -> dict | None:
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):  # API clients / scripts
        return user_from_token(header[7:])
    cookie = request.cookies.get(current_app.config["SESSION_COOKIE"])  # the website (httpOnly cookie)
    return user_from_token(cookie) if cookie else None


def optional_user() -> dict | None:
    """Return the authenticated user if a valid token is sent, else ``None``."""
    return _user_from_request()


def login_required(fn):
    """Route decorator: require a valid Bearer token; sets ``g.user``."""

    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = _user_from_request()
        if not user:
            raise ApiError("Authentication required", 401)
        g.user = user
        return fn(*args, **kwargs)

    return wrapper


def role_required(role: str):
    """Route decorator: require a logged-in user with the given role."""

    def decorator(fn):
        @wraps(fn)
        @login_required
        def wrapper(*args, **kwargs):
            if g.user["role"] != role:
                raise ApiError(f"This action requires a {role} account", 403)
            return fn(*args, **kwargs)

        return wrapper

    return decorator


class LoginThrottle:
    """Tiny in-memory brute-force guard: 8 failures / 15 min per (email, ip).

    For multi-process deployments replace with Redis or a reverse-proxy limit.
    """

    WINDOW = 15 * 60
    LIMIT = 8

    def __init__(self):
        self._fails: dict[str, list[float]] = {}

    def _recent(self, key: str) -> list[float]:
        cutoff = time.time() - self.WINDOW
        self._fails[key] = [t for t in self._fails.get(key, []) if t > cutoff]
        return self._fails[key]

    def check(self, key: str) -> None:
        if len(self._recent(key)) >= self.LIMIT:
            raise ApiError("Too many failed attempts. Try again in a few minutes.", 429)

    def fail(self, key: str) -> None:
        self._recent(key).append(time.time())

    def reset(self, key: str) -> None:
        self._fails.pop(key, None)


login_throttle = LoginThrottle()
