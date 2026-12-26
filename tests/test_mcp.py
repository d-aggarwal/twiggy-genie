"""Focused MCP authentication and cart-tool integration tests."""

from __future__ import annotations

import os
import sys
import uuid
import asyncio
from pathlib import Path
from urllib.parse import urlparse

import httpx
import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session, sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app.db as app_db
from app.db import create_database_engine
from app.main import app
from app.models import (
    ApiToken,
    Cart,
    CartItem,
    Confirmation,
    Dish,
    Order,
    OrderEvent,
    OrderItem,
    Profile,
    Restaurant,
    User,
)
from app.security import create_session_token, token_hash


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
        assert [tool["name"] for tool in listed.json()["result"]["tools"]] == [
            "view_cart",
            "search_restaurants",
            "get_menu",
            "add_to_cart",
            "preview_order",
            "place_order",
            "track_order",
            "cancel_order",
        ]

        called = _rpc(client, token, "tools/call", index + 10, {"name": "view_cart", "arguments": {}})
        assert called.status_code == 200
        output = called.json()["result"]["structuredContent"]
        assert output["lines"][0]["quantity"] == index + 1
        assert output["cart_id"] is not None


def test_existing_rest_api_still_works_after_mcp_mount(mcp_context):
    response = mcp_context[0].get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"ok": True}


def _structured_tool_result(result):
    if result.is_error:
        pytest.fail(f"MCP tool returned an error: {result.content}")
    assert result.structured_content is not None
    return result.structured_content


async def _run_mcp_order_flow(base_url: str, token: str, budget: int) -> str:
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(headers=headers, timeout=30.0) as http_client:
        async with streamable_http_client(f"{base_url}/mcp", http_client=http_client) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                tools = await session.list_tools()
                tool_names = {tool.name for tool in tools.tools}
                assert {
                    "search_restaurants",
                    "add_to_cart",
                    "preview_order",
                    "place_order",
                    "track_order",
                }.issubset(tool_names)

                search = _structured_tool_result(
                    await session.call_tool(
                        "search_restaurants",
                        {"veg_only": True},
                    )
                )
                candidates = [
                    restaurant
                    for restaurant in search["restaurants"]
                    if restaurant["is_open"]
                    and any(dish["price"] <= budget for dish in restaurant["dishes"])
                ]
                if not candidates:
                    pytest.skip(
                        "No open restaurant with a vegetarian dish within the eval budget; "
                        "run this test while the development catalog is open."
                    )
                restaurant = candidates[0]
                dish = next(
                    dish for dish in restaurant["dishes"] if dish["price"] <= budget
                )

                cart = _structured_tool_result(
                    await session.call_tool(
                        "add_to_cart",
                        {"dish_id": dish["id"], "quantity": 1},
                    )
                )
                assert cart["restaurant_id"] == restaurant["id"]
                assert cart["lines"][0]["dish_id"] == dish["id"]

                preview = _structured_tool_result(
                    await session.call_tool("preview_order", {})
                )
                assert preview["total"] <= budget
                confirmation_id = preview["confirmation_id"]
                assert confirmation_id

                placed = _structured_tool_result(
                    await session.call_tool(
                        "place_order",
                        {"confirmation_id": confirmation_id},
                    )
                )
                assert placed["status"] == "placed"
                order_id = placed["order"]["order_id"]
                assert order_id

                tracked = _structured_tool_result(
                    await session.call_tool(
                        "track_order",
                        {"order_id": order_id},
                    )
                )
                assert tracked["order_id"] == order_id
                return order_id


def test_eval_user_can_complete_an_mcp_order_flow_against_localhost():
    """Exercise the actual Streamable HTTP MCP endpoint with a fresh eval user."""

    base_url = os.environ.get("MCP_TEST_BASE_URL", "http://localhost:8000").rstrip("/")
    hostname = urlparse(base_url).hostname
    is_local = hostname in {"localhost", "127.0.0.1", "::1"}
    target = "local" if is_local else "remote"
    print(f"Running MCP order flow against {target} deployment: {base_url}")

    engine = create_database_engine(os.environ["TEST_DATABASE_URL"]) if is_local else None
    eval_body = {
        "diet": "veg",
        "allergens": ["peanut"],
        "city": "Bengaluru",
        "budget": 500,
    }
    user_id = None

    try:
        async def create_eval_token() -> str:
            async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
                response = await client.post("/api/eval/token", json=eval_body)
            if response.status_code != 200:
                pytest.fail(
                    f"{target.capitalize()} eval-token endpoint returned "
                    f"{response.status_code}: {response.text}"
                )
            assert set(response.json()) == {"token"}
            return response.json()["token"]

        token = asyncio.run(create_eval_token())
        if is_local:
            with Session(engine) as session:
                token_record = session.scalar(
                    select(ApiToken).where(ApiToken.token_hash == token_hash(token))
                )
                if token_record is None:
                    pytest.fail(
                        "The local server did not use TEST_DATABASE_URL. Start it with "
                        "DATABASE_URL set to TEST_DATABASE_URL."
                    )
                user_id = token_record.user_id

        asyncio.run(
            _run_mcp_order_flow(
                base_url,
                token,
                eval_body["budget"],
            )
        )
    finally:
        if is_local and user_id is not None:
            with Session(engine) as session:
                order_ids = select(Order.id).where(Order.user_id == user_id)
                session.execute(
                    delete(OrderEvent).where(OrderEvent.order_id.in_(order_ids))
                )
                session.execute(
                    delete(OrderItem).where(OrderItem.order_id.in_(order_ids))
                )
                session.execute(delete(Order).where(Order.user_id == user_id))
                session.execute(delete(Confirmation).where(Confirmation.user_id == user_id))
                cart_ids = select(Cart.id).where(Cart.user_id == user_id)
                session.execute(delete(CartItem).where(CartItem.cart_id.in_(cart_ids)))
                session.execute(delete(Cart).where(Cart.user_id == user_id))
                session.execute(delete(ApiToken).where(ApiToken.user_id == user_id))
                session.execute(delete(Profile).where(Profile.user_id == user_id))
                session.execute(delete(User).where(User.id == user_id))
                session.commit()
        if engine is not None:
            engine.dispose()
