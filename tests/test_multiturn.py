"""Persistent multi-turn agent/cart tests using deterministic collaborators."""

from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent.loop import _history_messages, run_agent
from app.agent.mcp_client import MCPToolResult
from app.db import create_database_engine
from app.models import Base, Cart, CartItem, Conversation, Dish, Message, Profile, Restaurant, User
from app.services.cart import change_item, view_cart


pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"),
    reason="TEST_DATABASE_URL is not configured",
)


def _response(content: str | None = None, calls: list[Any] | None = None) -> Any:
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=calls or []))])


def _call(name: str, arguments: dict[str, Any], call_id: str) -> Any:
    return SimpleNamespace(
        id=call_id,
        function=SimpleNamespace(name=name, arguments=json.dumps(arguments)),
    )


class FakeLLM:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = iter(responses)
        self.requests: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    async def create(self, **request: Any) -> Any:
        self.requests.append(request)
        return next(self.responses)


class FakeMCP:
    def __init__(self, session: Session, user: User, dishes: dict[str, Dish]) -> None:
        self.session = session
        self.user = user
        self.dishes = dishes
        self.tools = [
            {"type": "function", "function": {"name": name, "parameters": {"type": "object"}}}
            for name in ("add_to_cart", "view_cart")
        ]
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> MCPToolResult:
        self.calls.append((name, arguments))
        if name == "add_to_cart":
            result = change_item(
                self.session,
                self.user,
                arguments["dish_id"],
                arguments["quantity"],
                mode=arguments.get("mode", "add"),
                replace_cart=arguments.get("replace_cart", False),
            )
        else:
            result = view_cart(self.session, self.user)
        self.session.commit()
        return MCPToolResult(json.dumps(result), structured_content=result)


@pytest.fixture
def multiturn_context():
    engine = create_database_engine(os.environ["TEST_DATABASE_URL"])
    Base.metadata.create_all(engine)
    email = f"multiturn-{uuid.uuid4().hex}@example.com"
    with Session(engine) as session:
        restaurant = Restaurant(
            id=f"T{uuid.uuid4().hex[:7]}",
            name="Test Kitchen",
            city="Bengaluru",
            cuisine="Indian",
            description="test restaurant",
            lat=12.9716,
            lng=77.5946,
            rating=4.5,
            open_hours="00:00-23:59",
            is_open=True,
            price_band=2,
        )
        hot = Dish(
            id=f"D{uuid.uuid4().hex[:7]}", restaurant=restaurant, name="Paneer Chilli",
            veg_type="veg", jain_friendly=False, spice_level=4, allergens=[],
            price=300, prep_minutes=10, rating=4.2,
        )
        mild = Dish(
            id=f"D{uuid.uuid4().hex[:7]}", restaurant=restaurant, name="Paneer Korma",
            veg_type="veg", jain_friendly=False, spice_level=1, allergens=[],
            price=320, prep_minutes=10, rating=4.1,
        )
        user = User(email=email, is_eval=True)
        user.profile = Profile(
            diet="veg", allergens=[], city="Bengaluru", delivery_address="Test address",
            lat=12.9716, lng=77.5946, budget=1000,
        )
        session.add_all([restaurant, hot, mild, user])
        session.commit()
        session.refresh(user)
        yield session, user, hot, mild, engine
        user_id = user.id
        session.execute(delete(Message).where(Message.conversation_id.in_(select(Conversation.id).where(Conversation.user_id == user_id))))
        session.execute(delete(Conversation).where(Conversation.user_id == user_id))
        session.execute(delete(CartItem).where(CartItem.cart_id.in_(select(Cart.id).where(Cart.user_id == user_id))))
        session.execute(delete(Cart).where(Cart.user_id == user_id))
        session.execute(delete(Profile).where(Profile.user_id == user_id))
        session.execute(delete(User).where(User.id == user_id))
        session.execute(delete(Dish).where(Dish.id.in_([hot.id, mild.id])))
        session.execute(delete(Restaurant).where(Restaurant.id == restaurant.id))
        session.commit()
    engine.dispose()


async def _run(session: Session, user: User, conversation_id: str | None, prompt: str, responses: list[Any], hot: Dish, mild: Dish):
    llm = FakeLLM(responses)
    mcp = FakeMCP(session, user, {hot.id: hot, mild.id: mild})
    events = [event async for event in run_agent(
        prompt,
        [],
        "test-token",
        conversation_id=conversation_id,
        session=session,
        user=user,
        llm_client=llm,
        mcp_client=mcp,
    )]
    return events, llm, mcp


@pytest.mark.anyio
async def test_cart_edits_and_conversation_survive_turns_and_sessions(multiturn_context):
    session, user, hot, mild, engine = multiturn_context
    first, _, _ = await _run(
        session, user, None, "Add paneer chilli",
        [_response(calls=[_call("add_to_cart", {"dish_id": hot.id, "quantity": 1}, "a1")]), _response("Added.")],
        hot, mild,
    )
    conversation_id = next(event["conversation_id"] for event in first if event["type"] == "conversation")
    assert view_cart(session, user)["lines"][0]["dish_name"] == "Paneer Chilli"
    assert view_cart(session, user)["lines"][0]["quantity"] == 1

    second, _, _ = await _run(
        session, user, conversation_id, "Make it two",
        [_response(calls=[_call("add_to_cart", {"dish_id": hot.id, "quantity": 2, "mode": "set"}, "a2")]), _response("Updated.")],
        hot, mild,
    )
    assert view_cart(session, user)["lines"][0]["quantity"] == 2

    await _run(
        session, user, conversation_id, "Swap it for something less spicy",
        [_response(calls=[_call("add_to_cart", {"dish_id": mild.id, "quantity": 1, "replace_cart": True}, "a3")]), _response("Swapped.")],
        hot, mild,
    )
    cart = view_cart(session, user)
    assert [line["dish_name"] for line in cart["lines"]] == ["Paneer Korma"]

    with Session(engine) as fresh_session:
        fresh_user = fresh_session.get(User, user.id)
        rows = fresh_session.scalars(
            select(Message).where(Message.conversation_id == uuid.UUID(conversation_id)).order_by(Message.sequence)
        ).all()
        assert [row.role for row in rows] == [
            "user", "assistant", "tool", "assistant",
            "user", "assistant", "tool", "assistant",
            "user", "assistant", "tool", "assistant",
        ]
        assert all(row.tool_call_id is not None for row in rows if row.role == "tool")
        loaded = _history_messages(rows, max_history_turns=2)
        assert loaded[0]["role"] == "user"
        assert loaded[1]["role"] == "assistant" and loaded[1]["tool_calls"]
        assert loaded[2]["role"] == "tool"
        assert fresh_user is not None


@pytest.mark.anyio
async def test_conversation_is_owned_by_authenticated_user(multiturn_context):
    session, user, hot, mild, _ = multiturn_context
    first, _, _ = await _run(
        session, user, None, "Add paneer chilli",
        [_response(calls=[_call("add_to_cart", {"dish_id": hot.id, "quantity": 1}, "a1")]), _response("Added.")],
        hot, mild,
    )
    conversation_id = next(event["conversation_id"] for event in first if event["type"] == "conversation")
    other = User(email=f"other-{uuid.uuid4().hex}@example.com", is_eval=True)
    other.profile = Profile(diet="veg", allergens=[], city="Bengaluru", delivery_address="Other", lat=12.9, lng=77.5, budget=1000)
    session.add(other)
    session.commit()
    try:
        events, _, mcp = await _run(session, other, conversation_id, "Make it two", [_response("No access.")], hot, mild)
        assert mcp.calls == []
        assert events[-2]["type"] == "error"
        assert "Conversation is not available" in events[-2]["error"]
    finally:
        session.delete(other)
        session.commit()
