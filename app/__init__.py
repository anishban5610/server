"""Flask application factory."""
from flask import Flask, jsonify
from flask_cors import CORS
from werkzeug.exceptions import HTTPException

from config import Config

from .db import init_db
from .realtime import bp as realtime_bp, sock
from .security import init_security
from .routes import auth, cart, meta, notifications, orders, products, seller
from .utils import ApiError


def create_app(overrides: dict | None = None) -> Flask:
    """Build and configure the Flask app.

    Args:
        overrides: Optional config values (used by tests), e.g. ``{"USE_MOCK_DB": True}``.
    """
    Config.validate()
    app = Flask(__name__)
    app.config.from_object(Config)
    app.config.update(overrides or {})

    CORS(app, resources={r"/api/*": {"origins": app.config["CORS_ORIGINS"]}})
    init_security(app)
    init_db(app)
    sock.init_app(app)

    for module in (auth, products, cart, orders, seller, notifications, meta):
        app.register_blueprint(module.bp)
    app.register_blueprint(realtime_bp)

    @app.get("/api/health")
    def health():
        return jsonify(status="ok")

    @app.get("/api/store")
    def store():
        """Public store details (used on receipts)."""
        c = app.config
        return jsonify(name=c["STORE_NAME"], phone=c["STORE_PHONE"], email=c["STORE_EMAIL"], address=c["STORE_ADDRESS"])

    @app.errorhandler(ApiError)
    def handle_api_error(err: ApiError):
        body = {"error": err.message}
        if err.details:
            body["details"] = err.details
        return jsonify(body), err.status

    @app.errorhandler(HTTPException)
    def handle_http_error(err: HTTPException):
        return jsonify(error=err.description or err.name), err.code

    @app.errorhandler(Exception)
    def handle_unexpected(err: Exception):
        app.logger.exception("Unhandled error")
        return jsonify(error="Internal server error"), 500

    if app.config["USE_MOCK_DB"] and app.config["SEED_ON_START"]:
        from scripts.seed import seed

        seed(app.extensions["mongo_db"])

    return app
