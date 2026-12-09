"""Notification routes. Mounted at ``/api/notifications``."""
from flask import Blueprint, g, jsonify

from ..auth import login_required
from ..db import get_db
from ..utils import ApiError, oid, serialize

bp = Blueprint("notifications", __name__, url_prefix="/api/notifications")


@bp.get("")
@login_required
def list_notifications():
    """Latest 30 notifications (newest first) plus the unread count."""
    db = get_db()
    items = db.notifications.find({"user_id": g.user["_id"]}).sort("created_at", -1).limit(30)
    unread = db.notifications.count_documents({"user_id": g.user["_id"], "read": False})
    return jsonify(items=serialize(list(items)), unread_count=unread)


@bp.post("/<notification_id>/read")
@login_required
def mark_read(notification_id):
    """Mark one notification as read."""
    res = get_db().notifications.update_one(
        {"_id": oid(notification_id, "notification id"), "user_id": g.user["_id"]}, {"$set": {"read": True}})
    if res.matched_count == 0:
        raise ApiError("Notification not found", 404)
    return jsonify(message="ok")


@bp.post("/read-all")
@login_required
def mark_all_read():
    """Mark every notification as read."""
    get_db().notifications.update_many({"user_id": g.user["_id"], "read": False}, {"$set": {"read": True}})
    return jsonify(message="ok")
