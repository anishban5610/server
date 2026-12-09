"""Request hardening: proxy-aware client IP, rate limiting and security headers."""
import threading
import time
from collections import deque

from flask import request
from werkzeug.middleware.proxy_fix import ProxyFix

from .utils import ApiError

# (name, max requests, window seconds). A request must pass every rule that applies to it.
RULES = (
    ("any", 300, 60),        # all /api calls per IP per minute
    ("write", 90, 60),       # POST / PUT / PATCH / DELETE per IP per minute
    ("signup", 10, 3600),    # account creation per IP per hour
)


class RateLimiter:
    """In-memory sliding window per (rule, ip). Fine for a single process."""

    def __init__(self):
        self._hits: dict[tuple, deque] = {}
        self._lock = threading.Lock()
        self._last_sweep = time.time()

    def hit(self, rule: str, ip: str, limit: int, window: int) -> bool:
        """Record a request; return False when ``ip`` is over the limit."""
        now = time.time()
        with self._lock:
            if now - self._last_sweep > 300:  # drop stale keys so memory stays bounded
                self._hits = {k: v for k, v in self._hits.items() if v and v[-1] > now - 3600}
                self._last_sweep = now
            q = self._hits.setdefault((rule, ip), deque())
            while q and q[0] <= now - window:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True


def init_security(app) -> None:
    if app.config.get("TRUST_PROXY"):  # Render / Vercel put the real client IP in X-Forwarded-For
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    limiter = RateLimiter()
    app.extensions["rate_limiter"] = limiter

    @app.before_request
    def rate_limit():
        if not app.config["RATE_LIMIT_ENABLED"] or not request.path.startswith("/api/") or request.method == "OPTIONS":
            return
        ip = request.remote_addr or "?"
        applicable = [RULES[0]]
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            applicable.append(RULES[1])
        if request.method == "POST" and request.path == "/api/auth/register":
            applicable.append(RULES[2])
        for name, limit, window in applicable:
            if not limiter.hit(name, ip, limit, window):
                raise ApiError("Too many requests. Please slow down and try again shortly.", 429)

    @app.before_request
    def csrf_origin_check():
        """Cookie-authenticated writes must come from our own website (defence in depth on top of SameSite)."""
        if request.method in ("GET", "HEAD", "OPTIONS") or not request.path.startswith("/api/"):
            return
        if request.headers.get("Authorization") or not request.cookies.get(app.config["SESSION_COOKIE"]):
            return  # not cookie-authenticated, nothing for a forged request to ride on
        origin = request.headers.get("Origin") or request.headers.get("Referer", "")
        origin = "/".join(origin.split("/")[:3])  # scheme://host from a full Referer URL
        if origin not in app.config["CORS_ORIGINS"]:
            raise ApiError("Request origin not allowed", 403)

    @app.after_request
    def security_headers(resp):
        h = resp.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "no-referrer")
        h.setdefault("Permissions-Policy", "geolocation=(), camera=(), microphone=()")
        if request.is_secure:
            h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if request.path.startswith("/api/"):
            h.setdefault("Cache-Control", "no-store")
            h.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        else:  # the docs page uses one inline script and stylesheet and calls its own API
            h.setdefault("Content-Security-Policy",
                         "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                         "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        return resp
