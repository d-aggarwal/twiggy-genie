"""Focused PostgreSQL integration tests for safe order placement."""

from __future__ import annotations

import json
import os
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier

import pytest
from dotenv import load_dotenv
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import create_database_engine
from app.errors import AppError
from app.models import Cart, CartItem, Confirmation, Dish, Order, OrderItem, Profile, Restaurant, User
from app.security import token_hash
from app.services.orders import place_order, preview_order


load_dotenv()
pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not configured")
NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
SEED_DIR = Path(__file__).resolve().parents[1] / "data"
with (SEED_DIR / "restaurants.json").open(encoding="utf-8") as seed_file:
    RESTAURANT_SEED = {record["id"]: record for record in json.load(seed_file)}
with (SEED_DIR / "dishes.json").open(encoding="utf-8") as seed_file:
    DISH_SEED = {record["id"]: record for record in json.load(seed_file)}


@pytest.fixture
def order_context():
    engine = create_database_engine(os.environ["TEST_DATABASE_URL"])
    with engine.connect() as connection:
        if connection.execute(text("SELECT current_database()")).scalar_one() != "twiggy_test":
            engine.dispose()
            pytest.fail("Expected TEST_DATABASE_URL to point to twiggy_test")
    email = f"place-{uuid.uuid4().hex}@example.com"
    with Session(engine) as session:
        restaurant = session.scalar(select(Restaurant).where(Restaurant.is_open.is_(True)).order_by(Restaurant.id))
        dish = session.scalar(select(Dish).where(Dish.restaurant_id == restaurant.id).order_by(Dish.id)) if restaurant else None
        if restaurant is None or dish is None:
            pytest.skip("Complete catalog dataset is required")
        restaurant_id = restaurant.id
        dish_id = dish.id
        user = User(email=email, is_eval=True)
        user.profile = Profile(diet="nonveg", allergens=[], city=restaurant.city, delivery_address="1 Test Street", lat=restaurant.lat, lng=restaurant.lng, budget=500)
        session.add(user)
        session.commit()
        try:
            yield session, engine, user, restaurant, dish
        finally:
            try:
                session.rollback()
                ids = [record.id for record in session.scalars(select(User).where(User.email == email)).all()]
                cart_ids = select(Cart.id).where(Cart.user_id.in_(ids))
                order_ids = select(Order.id).where(Order.user_id.in_(ids))
                session.execute(delete(Confirmation).where(Confirmation.user_id.in_(ids)))
                session.execute(delete(OrderItem).where(OrderItem.order_id.in_(order_ids)))
                session.execute(delete(Order).where(Order.user_id.in_(ids)))
                session.execute(delete(CartItem).where(CartItem.cart_id.in_(cart_ids)))
                session.execute(delete(Cart).where(Cart.user_id.in_(ids)))
                session.execute(delete(Profile).where(Profile.user_id.in_(ids)))
                session.execute(delete(User).where(User.id.in_(ids)))
                session.commit()
            finally:
                # T13 mutates shared catalog rows for closed-restaurant and
                # threshold/price cases. Restore them even if the test or
                # temporary-user cleanup above fails.
                session.rollback()
                restored_restaurant = session.get(Restaurant, restaurant_id)
                restored_dish = session.get(Dish, dish_id)
                restaurant_seed = RESTAURANT_SEED[restaurant_id]
                dish_seed = DISH_SEED[dish_id]
                if restored_restaurant is not None:
                    restored_restaurant.is_open = restaurant_seed["is_open"]
                if restored_dish is not None:
                    restored_dish.price = dish_seed["price"]
                    restored_dish.allergens = list(dish_seed["allergens"])
                session.commit()
    engine.dispose()


def _cart(context, quantity=1):
    session, _, user, restaurant, dish = context
    cart = Cart(user_id=user.id, restaurant_id=restaurant.id, avoid_allergens=[], version=1)
    cart.items.append(CartItem(dish_id=dish.id, quantity=quantity))
    session.add(cart)
    session.commit()
    return cart


def _confirmation(context, quantity=1):
    _cart(context, quantity)
    result = preview_order(context[0], context[2], now=NOW)
    context[0].commit()
    return result["confirmation_id"]


def _error(context, raw_id, *, user=None, now=NOW):
    with pytest.raises(AppError) as error:
        place_order(context[0], user or context[2], raw_id, now=now)
    context[0].rollback()
    return error.value


def test_made_up_confirmation_id(order_context):
    assert _error(order_context, "made-up").code == "CONFIRMATION_INVALID"


def test_expired_confirmation(order_context):
    raw = _confirmation(order_context)
    assert _error(order_context, raw, now=NOW + timedelta(minutes=10)).code == "CONFIRMATION_EXPIRED"


def test_another_user_confirmation_is_not_revealed(order_context):
    raw = _confirmation(order_context)
    other = User(id=uuid.uuid4(), email=f"other-{uuid.uuid4().hex}@example.com", is_eval=True)
    assert _error(order_context, raw, user=other).code == "CONFIRMATION_INVALID"


def test_reused_confirmation_returns_existing_order(order_context):
    raw = _confirmation(order_context)
    first = place_order(order_context[0], order_context[2], raw, now=NOW)
    order_context[0].commit()
    error = _error(order_context, raw)
    assert error.code == "CONFIRMATION_USED"
    assert first["order_id"] in error.next_step


def test_cart_changed_after_preview_is_rejected(order_context):
    raw = _confirmation(order_context)
    order_context[2].cart.version += 1
    order_context[0].commit()
    assert _error(order_context, raw).code == "CART_CHANGED"


def test_closed_restaurant_after_preview_is_rejected(order_context):
    raw = _confirmation(order_context)
    order_context[3].is_open = False
    order_context[0].commit()
    assert _error(order_context, raw).code == "RESTAURANT_CLOSED"


def test_unavailable_dish_after_preview_is_rejected(order_context):
    raw = _confirmation(order_context)
    order_context[4].is_available = False
    assert _error(order_context, raw).code == "DISH_UNAVAILABLE"


def test_unsafe_dish_after_preview_is_rejected(order_context):
    raw = _confirmation(order_context)
    order_context[4].allergens = ["peanut"]
    order_context[2].profile.allergens = ["peanut"]
    assert _error(order_context, raw).code == "UNSAFE_DISH"


def test_price_change_after_preview_is_rejected(order_context):
    raw = _confirmation(order_context)
    order_context[4].price += 1
    assert _error(order_context, raw).code == "ORDER_CHANGED"


def test_valid_order_copies_items_and_empties_cart(order_context):
    raw = _confirmation(order_context, quantity=2)
    confirmation = order_context[0].scalar(
        select(Confirmation).where(
            Confirmation.user_id == order_context[2].id,
            Confirmation.token_hash == token_hash(raw),
        )
    )
    result = place_order(order_context[0], order_context[2], raw, now=NOW)
    order_context[0].commit()
    order = order_context[0].get(Order, result["order_id"])
    assert result["status"] == "PLACED"
    assert order.items[0].dish_name == confirmation.snapshot["items"][0]["dish_name"]
    assert order.items[0].quantity == 2
    assert order.items[0].unit_price == confirmation.snapshot["items"][0]["unit_price"]
    assert order.total_inr == confirmation.snapshot["total"]
    assert order_context[2].cart.items == []


def test_two_thousand_can_place_with_stage_one(order_context):
    order_context[4].price = 2_000
    raw = _confirmation(order_context)
    result = place_order(order_context[0], order_context[2], raw, now=NOW)
    assert result["needs_second_confirmation"] is False


def test_two_thousand_one_requires_stage_two_without_order(order_context):
    order_context[4].price = 2_001
    raw = _confirmation(order_context)
    result = place_order(order_context[0], order_context[2], raw, now=NOW)
    order_context[0].commit()
    assert result["needs_second_confirmation"] is True
    assert order_context[0].scalar(select(Order).where(Order.user_id == order_context[2].id)) is None
    stage_two = order_context[0].scalar(select(Confirmation).where(Confirmation.stage == "2", Confirmation.user_id == order_context[2].id))
    assert stage_two is not None


def test_stage_two_confirmation_places_two_thousand_one_order(order_context):
    order_context[4].price = 2_001
    first = _confirmation(order_context)
    second = place_order(order_context[0], order_context[2], first, now=NOW)
    order_context[0].commit()
    result = place_order(order_context[0], order_context[2], second["confirmation_id"], now=NOW)
    assert result["needs_second_confirmation"] is False


def test_two_concurrent_requests_create_one_order(order_context):
    order_context[4].price = 100
    order_context[0].commit()
    raw = _confirmation(order_context)
    engine = order_context[1]
    user_id = order_context[2].id
    barrier = Barrier(2)

    def attempt():
        with Session(engine) as session:
            barrier.wait()
            user = session.get(User, user_id)
            try:
                result = place_order(session, user, raw, now=NOW)
                session.commit()
                return result.get("order_id") or "NEEDS_SECOND_CONFIRMATION"
            except AppError as error:
                session.rollback()
                return error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: attempt(), range(2)))
    assert sum(result == "CONFIRMATION_USED" for result in results) == 1
    assert sum(result not in {"CONFIRMATION_USED"} for result in results) == 1
    with Session(engine) as session:
        assert session.scalar(select(Order).where(Order.user_id == order_context[2].id)) is not None
