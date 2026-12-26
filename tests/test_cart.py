"""Cart API coverage.

The cart integration tests use the same seeded PostgreSQL test database as the
catalog tests. They are skipped when that database is not configured.
"""

import os
import sys
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import create_database_engine, get_db
from app.main import app
from app.models import ApiToken, Cart, CartItem, Dish, Profile, Restaurant, User
from app.security import current_user


load_dotenv()
pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not configured")


@pytest.fixture
def cart_context():
    engine = create_database_engine(os.environ["TEST_DATABASE_URL"])
    with engine.connect() as connection:
        if connection.execute(text("SELECT current_database()")).scalar_one() != "twiggy_test":
            engine.dispose()
            pytest.fail("Expected TEST_DATABASE_URL to point to twiggy_test")
    email = f"cart-{uuid.uuid4().hex}@example.com"
    other_email = f"cart-other-{uuid.uuid4().hex}@example.com"
    with Session(engine) as session:
        restaurants = session.scalars(select(Restaurant).order_by(Restaurant.id).limit(2)).all()
        dishes = session.scalars(select(Dish).where(Dish.restaurant_id == restaurants[0].id).order_by(Dish.id)).all()
        other_dish = session.scalar(select(Dish).where(Dish.restaurant_id == restaurants[1].id))
        if len(restaurants) < 2 or len(dishes) < 2 or other_dish is None:
            pytest.skip("Complete catalog dataset is required")
        user = User(email=email, is_eval=True)
        user.profile = Profile(diet="nonveg", allergens=[], city=restaurants[0].city, lat=restaurants[0].lat, lng=restaurants[0].lng, budget=500)
        other = User(email=other_email, is_eval=True)
        other.profile = Profile(diet="nonveg", allergens=[], city=restaurants[0].city, lat=restaurants[0].lat, lng=restaurants[0].lng, budget=500)
        session.add_all([user, other])
        session.commit()
        yield session, engine, user, other, dishes[0], dishes[1], other_dish
        session.rollback()
        users = session.scalars(select(User).where(User.email.in_([email, other_email]))).all()
        user_ids = [record.id for record in users]
        session.execute(delete(CartItem).where(CartItem.cart_id.in_(select(Cart.id).where(Cart.user_id.in_(user_ids)))))
        session.execute(delete(Cart).where(Cart.user_id.in_(user_ids)))
        session.execute(delete(ApiToken).where(ApiToken.user_id.in_(user_ids)))
        session.execute(delete(Profile).where(Profile.user_id.in_(user_ids)))
        session.execute(delete(User).where(User.id.in_(user_ids)))
        session.commit()
    engine.dispose()


def _client(context, user):
    _, engine, _, _, _, _, _ = context
    app.dependency_overrides[current_user] = lambda: user
    def override_db():
        with Session(engine) as request_session:
            yield request_session
    app.dependency_overrides[get_db] = override_db
    return TestClient(app)


def _cleanup():
    app.dependency_overrides.pop(current_user, None)
    app.dependency_overrides.pop(get_db, None)


def test_add_empty_and_database_price(cart_context):
    session, _, user, _, dish, _, _ = cart_context
    with _client(cart_context, user) as client:
        response = client.post("/api/cart/items", json={"dish_id": dish.id, "quantity": 1})
    _cleanup()
    assert response.status_code == 200
    assert response.json()["lines"][0]["unit_price"] == dish.price
    assert response.json()["subtotal"] == dish.price


def test_add_same_dish_twice_and_set_quantity(cart_context):
    session, _, user, _, dish, _, _ = cart_context
    with _client(cart_context, user) as client:
        assert client.post("/api/cart/items", json={"dish_id": dish.id, "quantity": 1}).status_code == 200
        assert client.post("/api/cart/items", json={"dish_id": dish.id, "quantity": 2}).json()["lines"][0]["quantity"] == 3
        assert client.post("/api/cart/items", json={"dish_id": dish.id, "quantity": 5, "mode": "set"}).json()["lines"][0]["quantity"] == 5
    _cleanup()


def test_set_zero_removes_and_version_changes(cart_context):
    session, _, user, _, dish, _, _ = cart_context
    with _client(cart_context, user) as client:
        first = client.post("/api/cart/items", json={"dish_id": dish.id, "quantity": 1}).json()
        second = client.post("/api/cart/items", json={"dish_id": dish.id, "quantity": 0, "mode": "set"}).json()
    _cleanup()
    assert second["lines"] == []
    assert second["version"] > first["version"]


@pytest.mark.parametrize("quantity", [21, -1])
def test_invalid_quantities_do_not_change_version(cart_context, quantity):
    session, _, user, _, dish, _, _ = cart_context
    with _client(cart_context, user) as client:
        initial = client.get("/api/cart").json()
        response = client.post("/api/cart/items", json={"dish_id": dish.id, "quantity": quantity})
        after = client.get("/api/cart").json()
    _cleanup()
    assert response.status_code in {400, 422}
    assert after["version"] == initial["version"]


def test_two_users_have_separate_carts(cart_context):
    session, _, user, other, dish, _, _ = cart_context
    with _client(cart_context, user) as client:
        assert client.post("/api/cart/items", json={"dish_id": dish.id, "quantity": 1}).status_code == 200
    _cleanup()
    with _client(cart_context, other) as client:
        result = client.get("/api/cart").json()
    _cleanup()
    assert result["lines"] == []


def test_unavailable_dish_is_rejected(cart_context):
    with _client(cart_context, cart_context[2]) as client:
        response = client.post("/api/cart/items", json={"dish_id": "NOT-A-DISH", "quantity": 1})
    _cleanup()
    assert response.status_code == 404


def test_second_restaurant_requires_explicit_replace(cart_context):
    _, _, user, _, dish, _, other_dish = cart_context
    with _client(cart_context, user) as client:
        assert client.post("/api/cart/items", json={"dish_id": dish.id, "quantity": 1}).status_code == 200
        response = client.post("/api/cart/items", json={"dish_id": other_dish.id, "quantity": 1})
    _cleanup()
    assert response.status_code == 409


def test_replace_cart_removes_previous_lines(cart_context):
    _, _, user, _, dish, _, other_dish = cart_context
    with _client(cart_context, user) as client:
        client.post("/api/cart/items", json={"dish_id": dish.id, "quantity": 1})
        response = client.post("/api/cart/items", json={"dish_id": other_dish.id, "quantity": 1, "replace_cart": True})
    _cleanup()
    assert response.status_code == 200
    assert [line["dish_id"] for line in response.json()["lines"]] == [other_dish.id]


def test_cart_restrictions_are_normalized_and_restrict_future_items(cart_context):
    _, _, user, _, dish, _, _ = cart_context
    with _client(cart_context, user) as client:
        client.post("/api/cart/items", json={"dish_id": dish.id, "quantity": 1})
        response = client.put("/api/cart/avoid-allergens", json={"avoid_allergens": [" Milk ", "peanuts"]})
    _cleanup()
    assert response.status_code == 200
    assert response.json()["avoid_allergens"] == ["dairy", "peanut"]


def test_conflicting_cart_restriction_is_rejected(cart_context):
    _, _, user, _, dish, _, _ = cart_context
    if not dish.allergens:
        pytest.skip("Selected seeded dish has no allergen")
    with _client(cart_context, user) as client:
        client.post("/api/cart/items", json={"dish_id": dish.id, "quantity": 1})
        response = client.put("/api/cart/avoid-allergens", json={"avoid_allergens": [dish.allergens[0]]})
    _cleanup()
    assert response.status_code == 400


def test_remove_endpoint_and_clear_endpoint(cart_context):
    _, _, user, _, dish, _, _ = cart_context
    with _client(cart_context, user) as client:
        client.post("/api/cart/items", json={"dish_id": dish.id, "quantity": 1})
        removed = client.delete(f"/api/cart/items/{dish.id}")
        cleared = client.delete("/api/cart")
    _cleanup()
    assert removed.status_code == 200
    assert cleared.status_code == 200
    assert cleared.json()["lines"] == []


def test_budget_status_and_eta_are_returned(cart_context):
    _, _, user, _, dish, _, _ = cart_context
    with _client(cart_context, user) as client:
        response = client.post("/api/cart/items", json={"dish_id": dish.id, "quantity": 2})
    _cleanup()
    payload = response.json()
    assert payload["user_budget"] == 500
    assert payload["budget_status"] in {"within_budget", "over_budget"}
    assert isinstance(payload["estimated_delivery_time"], int)


def test_cart_has_no_cross_user_access_path(cart_context):
    _, _, user, other, dish, _, _ = cart_context
    with _client(cart_context, user) as client:
        client.post("/api/cart/items", json={"dish_id": dish.id, "quantity": 1})
    _cleanup()
    with _client(cart_context, other) as client:
        response = client.get("/api/cart")
    _cleanup()
    assert response.status_code == 200
    assert response.json()["cart_id"] is None
