"""WebSocket push for notifications (``/api/ws``).

Connections live in an in-memory hub, so the API must run as a **single process**
(gunicorn ``--workers 1 --threads N``). To scale beyond one process, replace the hub
with Redis pub/sub or MongoDB change streams.

Protocol: the client opens the socket and immediately sends ``{"token": "<JWT>"}``.
The server answers ``{"type": "ready"}``, then pushes
``{"type": "notification", "notification": {...}}``. The client sends the text
``ping`` about every 25 s (keeps proxies from closing the idle socket) and gets ``pong``.
"""
import json
import threading

from flask_sock import Sock
from simple_websocket import ConnectionClosed

from .auth import user_from_token
from .utils import ApiError

sock = Sock()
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
    try:
        first = ws.receive(timeout=AUTH_TIMEOUT)
        user = user_from_token(json.loads(first)["token"])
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
