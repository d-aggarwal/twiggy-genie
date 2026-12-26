"""Focused tests for the chat Server-Sent Events endpoint."""

from __future__ import annotations

import json
import importlib
import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.main import app
from app.models import User
from app.security import current_token, current_user
from app.db import get_db


chat_route = importlib.import_module("app.routes.chat")


class FakeSession:
    def __init__(self, user: User, conversation_id: uuid.UUID | None = None) -> None:
        self.user = user
        self.conversation_id = conversation_id

    def scalar(self, _statement):
        return self.conversation_id

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def get(self, model, _user_id):
        return self.user if model is User else None


def _events(raw: str) -> list[tuple[str, dict]]:
    parsed = []
    for frame in raw.strip().split("\n\n"):
        lines = frame.splitlines()
        event_type = next(line.removeprefix("event: ") for line in lines if line.startswith("event:"))
        payload = json.loads(next(line.removeprefix("data: ") for line in lines if line.startswith("data:")))
        parsed.append((event_type, payload))
    return parsed


@pytest.fixture
def auth_overrides(monkeypatch):
    user = User(id=uuid.uuid4(), email="chat@example.com", is_eval=True)
    token = "valid-test-token"
    session = FakeSession(user)
    app.dependency_overrides[current_token] = lambda: token
    app.dependency_overrides[current_user] = lambda: user

    def override_db():
        yield session

    app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr(chat_route, "SessionLocal", lambda: session)
    yield user, token, session
    app.dependency_overrides.clear()


def test_successful_sse_response_and_event_payloads(auth_overrides, monkeypatch):
    async def fake_stream(*_args, **_kwargs):
        yield {"type": "text", "content": "Hello"}
        yield {"type": "cart", "cart": {"lines": []}}
        yield {"type": "done"}

    monkeypatch.setattr(chat_route, "run_agent", fake_stream)
    response = TestClient(app).post("/api/chat", json={"message": "Hi"})

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/event-stream"
    assert _events(response.text) == [
        ("text", {"type": "text", "content": "Hello"}),
        ("cart", {"type": "cart", "cart": {"lines": []}}),
        ("done", {"type": "done"}),
    ]
    assert response.headers["cache-control"] == "no-cache, no-transform"


def test_chat_supplies_configured_mcp_endpoint(auth_overrides, monkeypatch):
    seen = {}

    async def fake_run_agent(*_args, **kwargs):
        seen["endpoint"] = kwargs["mcp_endpoint"]
        yield {"type": "done"}

    monkeypatch.setattr(chat_route, "run_agent", fake_run_agent)
    monkeypatch.setattr(
        chat_route,
        "get_settings",
        lambda: type("Settings", (), {"mcp_endpoint": "https://mcp.example.test"})(),
    )
    response = TestClient(app).post("/api/chat", json={"message": "Hi"})

    assert response.status_code == 200
    assert seen["endpoint"] == "https://mcp.example.test/mcp"


@pytest.mark.anyio
async def test_events_are_yielded_progressively(auth_overrides, monkeypatch):
    async def fake_run_agent(*_args, **_kwargs):
        yield {"type": "tool_start", "name": "view_cart"}
        yield {"type": "tool_end", "name": "view_cart", "result": {"is_error": False}}
        yield {"type": "done"}

    monkeypatch.setattr(chat_route, "run_agent", fake_run_agent)
    stream = chat_route._event_stream(
        chat_route.ChatRequest(message="Show cart"),
        "valid-test-token",
        auth_overrides[0].id,
        None,
        "http://testserver/mcp",
    )
    assert (await anext(stream)).startswith("event: tool_start\n")
    assert (await anext(stream)).startswith("event: tool_end\n")
    assert (await anext(stream)).startswith("event: done\n")


def test_cookie_and_bearer_authentication_use_existing_dependencies(auth_overrides, monkeypatch):
    seen_tokens = []

    async def fake_stream(_request, raw_token, *_args):
        seen_tokens.append(raw_token)
        yield chat_route._sse({"type": "done"})

    monkeypatch.setattr(chat_route, "_event_stream", fake_stream)
    # Let the real current_token dependency parse both supported transports;
    # current_user remains overridden so this test does not need a database token.
    app.dependency_overrides.pop(current_token)
    client = TestClient(app)
    assert client.post("/api/chat", json={"message": "cookie"}, cookies={"twiggy_session": "cookie-token"}).status_code == 200
    assert client.post("/api/chat", json={"message": "bearer"}, headers={"Authorization": "Bearer bearer-token"}).status_code == 200
    assert seen_tokens == ["cookie-token", "bearer-token"]


@pytest.mark.parametrize("conversation_id", [str(uuid.uuid4()), "not-a-uuid"])
def test_missing_conversation_returns_404(auth_overrides, conversation_id):
    response = TestClient(app).post(
        "/api/chat",
        json={"message": "Continue", "conversation_id": conversation_id},
    )
    assert response.status_code == 404


@pytest.mark.anyio
async def test_agent_failure_after_streaming_emits_error_and_done(auth_overrides, monkeypatch):
    async def failing_run_agent(*_args, **_kwargs):
        yield {"type": "text", "content": "Starting"}
        raise RuntimeError("safe agent failure")

    monkeypatch.setattr(chat_route, "run_agent", failing_run_agent)
    frames = []
    stream = chat_route._event_stream(
        chat_route.ChatRequest(message="Run"),
        "valid-test-token",
        auth_overrides[0].id,
        None,
        "http://testserver/mcp",
    )
    frames.append(_events(await anext(stream))[0])
    frames.append(_events(await anext(stream))[0])
    frames.append(_events(await anext(stream))[0])
    assert [event_type for event_type, _ in frames] == ["text", "error", "done"]
    assert frames[1][1]["error"] == "safe agent failure"
