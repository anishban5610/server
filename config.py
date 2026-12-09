"""Application configuration, read from environment variables (and ``.env``)."""
import os

from dotenv import load_dotenv

load_dotenv()

_DEV_KEY = "dev-insecure-key-change-me-0123456789abcdef"


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


class Config:
    """Default configuration. Every value can be overridden with an env var."""

    APP_ENV = os.getenv("APP_ENV", "development")
    SECRET_KEY = os.getenv("SECRET_KEY", _DEV_KEY)
    JWT_EXPIRES_HOURS = int(os.getenv("JWT_EXPIRES_HOURS", "168"))  # one week
    SESSION_COOKIE = "session"
    # Cookie is HTTPS-only in production (browsers still accept it on http://localhost in dev).
    COOKIE_SECURE = _bool("COOKIE_SECURE", os.getenv("APP_ENV", "development") == "production")

    # Secret PIN required to create an admin (seller) account. Empty disables admin sign-up.
    ADMIN_PIN = os.getenv("ADMIN_PIN", "").strip()

    # The single store every admin sells for (override via env if needed).
    STORE_NAME = os.getenv("STORE_NAME", "Aternos")
    STORE_PHONE = os.getenv("STORE_PHONE", "9838380993")
    STORE_EMAIL = os.getenv("STORE_EMAIL", "anishbanerjee2003@gmail.com")
    STORE_ADDRESS = os.getenv("STORE_ADDRESS", "PB 5A, Eden Court, Kolkata - 700156, WB, India")
    STORE_CITY = os.getenv("STORE_CITY", "Kolkata")

    MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
    MONGO_DB_NAME = os.getenv("MONGO_DB_NAME", "ecommerce")
    USE_MOCK_DB = _bool("USE_MOCK_DB")
    SEED_ON_START = _bool("SEED_ON_START")

    CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()]

    # Trust X-Forwarded-* from the hosting proxy (needed for per-IP limits on Render).
    TRUST_PROXY = _bool("TRUST_PROXY", os.getenv("APP_ENV", "development") == "production")
    RATE_LIMIT_ENABLED = _bool("RATE_LIMIT_ENABLED", True)

    MAX_CONTENT_LENGTH = 1 * 1024 * 1024  # 1 MB request bodies
    JSON_SORT_KEYS = False

    # Business rules
    SUPPORTED_PAYMENT_METHODS = ("cod",)  # cash on delivery only, for now
    LOW_STOCK_THRESHOLD = 5

    @classmethod
    def validate(cls) -> None:
        """Refuse to boot in production with the insecure default secret."""
        if cls.APP_ENV == "production" and cls.SECRET_KEY == _DEV_KEY:
            raise RuntimeError("SECRET_KEY must be set when APP_ENV=production")
