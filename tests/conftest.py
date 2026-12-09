import pytest

from app import create_app
from app.auth import login_throttle


@pytest.fixture()
def app():
    login_throttle._fails.clear()
    return create_app({"USE_MOCK_DB": True, "SEED_ON_START": False, "TESTING": True, "ADMIN_PIN": "1234test"})


@pytest.fixture()
def client(app):
    c = app.test_client(use_cookies=False)  # bearer-token client; cookies tested separately
    c.environ_base["HTTP_ORIGIN"] = app.config["CORS_ORIGINS"][0]  # browsers always send Origin on writes
    return c


def email_user(email):
    return email.split('@')[0].replace('-', '_').lower()


def register(client, role="buyer", email=None, **extra):
    body = {"name": f"Test {role}", "email": email or f"{role}@t.com", "password": "Passw0rd!X", "role": role, **extra}
    if role == "admin":
        body.setdefault("username", email_user(body["email"]))
        body.setdefault("admin_pin", "1234test")
    res = client.post("/api/auth/register", json=body)
    assert res.status_code == 201, res.get_json()
    return {"Authorization": "Bearer " + res.get_json()["token"]}


@pytest.fixture()
def seller(client):
    return register(client, "admin", city="Boston")


@pytest.fixture()
def buyer(client):
    return register(client, "buyer")


PRODUCT = {"title": "Red Mug", "description": "Nice item", "price": 10, "category": "Kitchen", "stock": 5,
           "tags": [], "delivery_available": True, "pickup_available": True,
           "pickup_address": "1 Main St", "delivery_fee": 2.5}


@pytest.fixture()
def make_product(client, seller):
    def _make(**over):
        res = client.post("/api/seller/products", json={**PRODUCT, **over}, headers=seller)
        assert res.status_code == 201, res.get_json()
        return res.get_json()["product"]
    return _make


ADDRESS = {"full_name": "B Buyer", "phone": "5551112222", "line1": "9 Elm", "city": "Boston", "postal_code": "02110"}
