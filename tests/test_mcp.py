"""Focused MCP authentication and cart-tool integration tests."""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session, sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.db as app_db
from app.db import create_database_engine
from app.main import app
from app.models import ApiToken, Cart, CartItem, Dish, Profile, Restaurant, User
from app.security import create_session_token


load_dotenv()
pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not configured")


def _rpc(client: TestClient, token: str | None, method: str, request_id: int, params: dict | None = None):
    headers = {"Host": "localhost:8000", "Accept": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return client.post(
        "/mcp/",
        headers=headers,
        json={"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}},
    )


@pytest.fixture(scope="module")
def mcp_context():
    engine = create_database_engine(os.environ["TEST_DATABASE_URL"])
    with engine.connect() as connection:
        if connection.execute(text("SELECT current_database()")).scalar_one() != "twiggy_test":
            engine.dispose()
            pytest.fail("Expected TEST_DATABASE_URL to point to twiggy_test")

    original_session_local = app_db.SessionLocal
    app_db.SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    suffix = uuid.uuid4().hex
    emails = [f"mcp-a-{suffix}@example.com", f"mcp-b-{suffix}@example.com"]
    with Session(engine) as session:
        restaurant = session.scalar(select(Restaurant).where(Restaurant.is_open.is_(True)).order_by(Restaurant.id))
        dishes = session.scalars(select(Dish).where(Dish.restaurant_id == restaurant.id).order_by(Dish.id).limit(2)).all() if restaurant else []
        if restaurant is None or len(dishes) < 2:
            pytest.skip("Complete open catalog dataset is required")
        user_ids = []
        tokens = []
        for index, email in enumerate(emails):
            user = User(email=email, is_eval=True)
            user.profile = Profile(
                diet="nonveg",
                allergens=[],
                city=restaurant.city,
                delivery_address=f"{index + 1} Test Street",
                lat=restaurant.lat,
                lng=restaurant.lng,
                budget=500,
            )
            session.add(user)
            session.flush()
            cart = Cart(user_id=user.id, restaurant_id=restaurant.id, avoid_allergens=[], version=1)
            cart.items.append(CartItem(dish_id=dishes[index].id, quantity=index + 1))
            session.add(cart)
            tokens.append(create_session_token(session, user))
            user_ids.append(user.id)
        session.commit()

    try:
        with TestClient(app) as client:
            yield client, tokens, user_ids, engine
    finally:
        with Session(engine) as session:
            cart_ids = select(Cart.id).where(Cart.user_id.in_(user_ids))
            session.execute(delete(CartItem).where(CartItem.cart_id.in_(cart_ids)))
            session.execute(delete(Cart).where(Cart.user_id.in_(user_ids)))
            session.execute(delete(ApiToken).where(ApiToken.user_id.in_(user_ids)))
            session.execute(delete(Profile).where(Profile.user_id.in_(user_ids)))
            session.execute(delete(User).where(User.id.in_(user_ids)))
            session.commit()
        app_db.SessionLocal = original_session_local
        engine.dispose()


def test_mcp_requires_a_bearer_token(mcp_context):
    response = _rpc(mcp_context[0], None, "initialize", 1)
    assert response.status_code == 401


def test_mcp_rejects_an_invalid_token(mcp_context):
    response = _rpc(mcp_context[0], "invalid-token", "initialize", 1)
    assert response.status_code == 401


def test_each_user_can_discover_and_view_only_their_own_cart(mcp_context):
    client, tokens, _, _ = mcp_context
    for index, token in enumerate(tokens):
        listed = _rpc(client, token, "tools/list", index + 1)
        assert listed.status_code == 200
        assert [tool["name"] for tool in listed.json()["result"]["tools"]] == ["view_cart"]

        called = _rpc(client, token, "tools/call", index + 10, {"name": "view_cart", "arguments": {}})
        assert called.status_code == 200
        output = called.json()["result"]["structuredContent"]
        assert output["lines"][0]["quantity"] == index + 1
        assert output["cart_id"] is not None


def test_existing_rest_api_still_works_after_mcp_mount(mcp_context):
    response = mcp_context[0].get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"ok": True}
