"""WebSocket push for notifications (``/api/ws``).

Connections live in an in-memory hub, so the API must run as a **single process**
(gunicorn ``--workers 1 --threads N``). To scale beyond one process, replace the hub
with Redis pub/sub or MongoDB change streams.

Protocol: the browser POSTs ``/api/ws-ticket`` (cookie auth), opens the socket and immediately sends
``{"ticket": "<ticket>"}`` (API clients may send ``{"token": "<JWT>"}`` instead).
The server answers ``{"type": "ready"}``, then pushes
``{"type": "notification", "notification": {...}}``. The client sends the text
``ping`` about every 25 s (keeps proxies from closing the idle socket) and gets ``pong``.
"""
import json
import secrets
import threading
import time

from flask import Blueprint, current_app, g, jsonify, request
from flask_sock import Sock
from simple_websocket import ConnectionClosed

from .auth import login_required, user_from_token
from .db import get_db
from .utils import ApiError, oid

sock = Sock()
bp = Blueprint("realtime", __name__)
TICKET_TTL = 30  # seconds a WebSocket ticket stays valid
_tickets: dict[str, tuple[str, float]] = {}  # ticket -> (user_id, expires_at)
_tickets_lock = threading.Lock()


@bp.post("/api/ws-ticket")
@login_required
def ws_ticket():
    """Issue a single-use, 30-second ticket the browser sends as its first WebSocket message."""
    now = time.time()
    ticket = secrets.token_urlsafe(32)
    with _tickets_lock:
        for t in [t for t, (_, exp) in _tickets.items() if exp < now]:
            del _tickets[t]
        _tickets[ticket] = (str(g.user["_id"]), now + TICKET_TTL)
    return jsonify(ticket=ticket, expires_in=TICKET_TTL)


def _user_from_ticket(ticket: str) -> dict:
    with _tickets_lock:
        entry = _tickets.pop(ticket, None)  # single use
    if not entry or entry[1] < time.time():
        raise ApiError("Invalid or expired ticket", 401)
    user = get_db().users.find_one({"_id": oid(entry[0]), "is_active": True})
    if not user:
        raise ApiError("Account not found or disabled", 401)
    return user

AUTH_TIMEOUT = 10  # seconds to send the token after connecting
IDLE_TIMEOUT = 70  # drop sockets that miss ~2 pings


class _Conn:
    def __init__(self, ws):
        self.ws = ws
        self.lock = threading.Lock()  # one writer at a time per socket

    def send(self, text: str) -> None:
        with self.lock:
            self.ws.send(text)


class Hub:
    """user_id (str) -> open connections."""

    def __init__(self):
        self._conns: dict[str, set[_Conn]] = {}
        self._lock = threading.Lock()

    def add(self, user_id, ws) -> _Conn:
        conn = _Conn(ws)
        with self._lock:
            self._conns.setdefault(str(user_id), set()).add(conn)
        return conn

    def remove(self, user_id, conn: _Conn) -> None:
        with self._lock:
            conns = self._conns.get(str(user_id), set())
            conns.discard(conn)
            if not conns:
                self._conns.pop(str(user_id), None)

    def publish(self, user_id, payload: dict) -> None:
        """Send ``payload`` to every open socket of ``user_id``; dead sockets are dropped."""
        with self._lock:
            targets = list(self._conns.get(str(user_id), ()))
        text = json.dumps(payload)
        for conn in targets:
            try:
                conn.send(text)
            except Exception:  # closed / broken pipe
                self.remove(user_id, conn)


hub = Hub()


@sock.route("/api/ws")
def stream(ws):
    """Authenticate, then keep the socket registered until it closes."""
    origin = request.headers.get("Origin")  # browsers always send it; refuse other websites
    if origin and origin not in current_app.config["CORS_ORIGINS"]:
        ws.close(reason=1008, message="origin not allowed")
        return
    try:
        first = ws.receive(timeout=AUTH_TIMEOUT)
        msg = json.loads(first)
        user = _user_from_ticket(msg["ticket"]) if "ticket" in msg else user_from_token(msg["token"])
    except (ApiError, ConnectionClosed):
        return
    except Exception:  # missing/garbled first message
        ws.close(reason=1008, message="unauthorized")
        return
    conn = hub.add(user["_id"], ws)
    try:
        conn.send(json.dumps({"type": "ready"}))
        while True:
            msg = ws.receive(timeout=IDLE_TIMEOUT)
            if msg is None:  # silent for too long: client is gone
                break
            if msg == "ping":
                conn.send("pong")
    except ConnectionClosed:
        pass
    finally:
        hub.remove(user["_id"], conn)
