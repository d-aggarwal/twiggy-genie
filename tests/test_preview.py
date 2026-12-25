"""Order preview and confirmation integration tests."""

from __future__ import annotations

import hashlib
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import create_database_engine, get_db
from app.errors import AppError
from app.main import app
from app.models import Cart, CartItem, Confirmation, Dish, Profile, Restaurant, User
from app.security import current_user
from app.services.orders import preview_order


load_dotenv()
pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not configured")
NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def preview_context():
    engine = create_database_engine(os.environ["TEST_DATABASE_URL"])
    with engine.connect() as connection:
        if connection.execute(text("SELECT current_database()")).scalar_one() != "twiggy_test":
            engine.dispose()
            pytest.fail("Expected TEST_DATABASE_URL to point to twiggy_test")
    email = f"preview-{uuid.uuid4().hex}@example.com"
    with Session(engine) as session:
        restaurant = session.scalar(select(Restaurant).where(Restaurant.is_open.is_(True)).order_by(Restaurant.id))
        dish = session.scalar(select(Dish).where(Dish.restaurant_id == restaurant.id).order_by(Dish.id)) if restaurant else None
        if restaurant is None or dish is None:
            pytest.skip("Complete catalog dataset is required")
        user = User(email=email, is_eval=True)
        user.profile = Profile(
            diet="nonveg",
            allergens=[],
            city=restaurant.city,
            delivery_address="1 Test Street",
            lat=restaurant.lat,
            lng=restaurant.lng,
            budget=500,
        )
        session.add(user)
        session.commit()
        yield session, engine, user, restaurant, dish
        session.rollback()
        user_ids = [record.id for record in session.scalars(select(User).where(User.email == email)).all()]
        cart_ids = select(Cart.id).where(Cart.user_id.in_(user_ids))
        session.execute(delete(Confirmation).where(Confirmation.user_id.in_(user_ids)))
        session.execute(delete(CartItem).where(CartItem.cart_id.in_(cart_ids)))
        session.execute(delete(Cart).where(Cart.user_id.in_(user_ids)))
        session.execute(delete(Profile).where(Profile.user_id.in_(user_ids)))
        session.execute(delete(User).where(User.id.in_(user_ids)))
        session.commit()
    engine.dispose()


def _put_cart(context, quantity=1):
    session, _, user, restaurant, dish = context
    cart = Cart(user_id=user.id, restaurant_id=restaurant.id, avoid_allergens=[], version=1)
    cart.items.append(CartItem(dish_id=dish.id, quantity=quantity))
    session.add(cart)
    session.commit()
    return cart


def _api(context):
    session, _, user, _, _ = context
    app.dependency_overrides[current_user] = lambda: user

    def override_db():
        yield session

    app.dependency_overrides[get_db] = override_db
    return TestClient(app)


def _cleanup():
    app.dependency_overrides.pop(current_user, None)
    app.dependency_overrides.pop(get_db, None)


def test_empty_cart_is_rejected(preview_context):
    with pytest.raises(AppError) as error:
        preview_order(preview_context[0], preview_context[2], now=NOW)
    assert error.value.code == "cart_empty"


def test_valid_preview_returns_confirmation_and_snapshot(preview_context):
    cart = _put_cart(preview_context, quantity=2)
    result = preview_order(preview_context[0], preview_context[2], now=NOW)
    confirmation = preview_context[0].scalar(select(Confirmation).where(Confirmation.cart_id == cart.id))
    assert result["items"][0]["quantity"] == 2
    assert result["total"] == preview_context[4].price * 2
    assert result["confirmation_id"]
    assert confirmation.token_hash == hashlib.sha256(result["confirmation_id"].encode()).hexdigest()
    assert result["confirmation_id"] not in confirmation.token_hash
    assert confirmation.snapshot["items"][0]["quantity"] == 2
    assert confirmation.cart_version == cart.version


def test_confirmation_expiry_is_exactly_ten_minutes(preview_context):
    _put_cart(preview_context)
    preview_order(preview_context[0], preview_context[2], now=NOW)
    confirmation = preview_context[0].scalar(select(Confirmation).order_by(Confirmation.created_at.desc()))
    assert confirmation.expiry == confirmation.created_at + timedelta(minutes=10)


@pytest.mark.parametrize(("price", "requires_second"), [(2_000, False), (2_001, True)])
def test_second_confirmation_threshold(preview_context, price, requires_second):
    _put_cart(preview_context)
    preview_context[4].price = price
    result = preview_order(preview_context[0], preview_context[2], now=NOW)
    assert result["requires_second_confirmation"] is requires_second


def test_budget_warning_uses_personal_budget(preview_context):
    _put_cart(preview_context)
    preview_context[2].profile.budget = 1
    result = preview_order(preview_context[0], preview_context[2], now=NOW)
    assert result["over_budget"] is True
    assert result["requires_second_confirmation"] is False


def test_preview_endpoint_requires_authentication(preview_context):
    with TestClient(app) as client:
        response = client.post("/api/orders/preview")
    assert response.status_code == 401


def test_preview_endpoint_returns_contract(preview_context):
    _put_cart(preview_context)
    with _api(preview_context) as client:
        response = client.post("/api/orders/preview")
    _cleanup()
    assert response.status_code == 200
    assert {"items", "total", "eta", "address", "warnings", "confirmation_id", "expires_at", "over_budget", "requires_second_confirmation"} <= response.json().keys()
