"""Shared helpers: error type, (de)serialisation and request-validation utilities."""
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from flask import request


class ApiError(Exception):
    """An error that is rendered to the client as ``{"error": message}``.

    Args:
        message: Human readable description.
        status: HTTP status code (default 400).
        details: Optional extra data, e.g. per-field errors.
    """

    def __init__(self, message: str, status: int = 400, details: Any = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.details = details


def utcnow() -> datetime:
    """Return the current UTC time as a naive datetime (what MongoDB stores)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def oid(value: Any, label: str = "id") -> ObjectId:
    """Convert ``value`` to an ObjectId or raise a 400 ApiError."""
    try:
        return ObjectId(str(value))
    except (InvalidId, TypeError):
        raise ApiError(f"Invalid {label}", 400)


_HIDDEN_KEYS = {"password_hash"}


def serialize(obj: Any) -> Any:
    """Recursively make a Mongo document JSON friendly.

    ``_id`` becomes ``id``; ObjectIds become strings; datetimes become ISO-8601
    strings; secret fields such as ``password_hash`` are dropped.
    """
    if isinstance(obj, list):
        return [serialize(o) for o in obj]
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in _HIDDEN_KEYS:
                continue
            out["id" if k == "_id" else k] = serialize(v)
        return out
    if isinstance(obj, ObjectId):
        return str(obj)
    if isinstance(obj, datetime):
        return obj.isoformat() + "Z"
    return obj


def json_body() -> dict:
    """Return the request's JSON object or raise 400."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError("Request body must be a JSON object")
    return data


# ----------------------------------------------------------------- validators
def get_str(data: dict, key: str, *, required: bool = True, min_len: int = 1,
            max_len: int = 200, default: str | None = None) -> str | None:
    """Read a trimmed string field, enforcing presence and length."""
    value = data.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ApiError(f"'{key}' is required")
        return default
    if not isinstance(value, str):
        raise ApiError(f"'{key}' must be a string")
    value = value.strip()
    if len(value) < min_len or len(value) > max_len:
        raise ApiError(f"'{key}' must be between {min_len} and {max_len} characters")
    return value


def get_num(data: dict, key: str, *, required: bool = True, minimum: float | None = None,
            maximum: float | None = None, integer: bool = False, default: Any = None) -> Any:
    """Read a numeric field (``bool`` is rejected), optionally an integer."""
    value = data.get(key)
    if value is None or value == "":
        if required:
            raise ApiError(f"'{key}' is required")
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ApiError(f"'{key}' must be a number")
    if integer and int(value) != value:
        raise ApiError(f"'{key}' must be a whole number")
    if minimum is not None and value < minimum:
        raise ApiError(f"'{key}' must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise ApiError(f"'{key}' must be at most {maximum}")
    return int(value) if integer else round(float(value), 2)


def get_bool(data: dict, key: str, default: bool) -> bool:
    """Read an optional boolean field."""
    if key not in data or data[key] is None:
        return default
    if not isinstance(data[key], bool):
        raise ApiError(f"'{key}' must be true or false")
    return data[key]


def get_str_list(data: dict, key: str, *, max_items: int = 20, max_len: int = 200) -> list[str]:
    """Read an optional list of non-empty strings (duplicates removed, order kept)."""
    value = data.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > max_items:
        raise ApiError(f"'{key}' must be a list of at most {max_items} strings")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or len(item.strip()) > max_len:
            raise ApiError(f"'{key}' contains an invalid entry")
        item = item.strip()
        if item and item not in out:
            out.append(item)
    return out


def query_int(name: str, default: int, minimum: int = 1, maximum: int = 100) -> int:
    """Parse an integer query-string argument, clamped to ``[minimum, maximum]``."""
    raw = request.args.get(name)
    if raw is None or raw == "":
        return default
    try:
        return max(minimum, min(maximum, int(raw)))
    except ValueError:
        raise ApiError(f"'{name}' must be an integer")


def query_float(name: str) -> float | None:
    """Parse an optional float query-string argument."""
    raw = request.args.get(name)
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except ValueError:
        raise ApiError(f"'{name}' must be a number")
