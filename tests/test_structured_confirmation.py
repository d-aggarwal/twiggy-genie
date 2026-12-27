from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from app.agent.loop import run_agent
from app.agent.mcp_client import MCPToolResult


def _response(content: str | None = None) -> Any:
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=[]))])


class FakeLLM:
    def __init__(self) -> None:
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    async def create(self, **_: Any) -> Any:
        return _response("The order was confirmed.")


class FakeMCP:
    tools = [
        {"type": "function", "function": {"name": "place_order", "parameters": {"type": "object"}}},
        {"type": "function", "function": {"name": "view_cart", "parameters": {"type": "object"}}},
    ]

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> MCPToolResult:
        self.calls.append((name, arguments))
        if name == "place_order":
            return MCPToolResult(
                json.dumps({"status": "placed", "order_id": "order-1", "total": 300}),
                {"status": "placed", "order_id": "order-1", "total": 300},
            )
        return MCPToolResult(
            json.dumps({"lines": [], "items": [], "subtotal": 0}),
            {"lines": [], "items": [], "subtotal": 0},
        )


@pytest.mark.anyio
async def test_structured_confirmation_reaches_gate_and_preserves_confirmation_id(monkeypatch):
    monkeypatch.setattr("app.agent.loop._open_conversation", lambda *_args, **_kwargs: None)
    mcp = FakeMCP()
    events = [
        event
        async for event in run_agent(
            "[confirm_order action]",
            [{"type": "preview", "preview": {"confirmation_id": "confirmation-1"}}],
            "test-token",
            llm_client=FakeLLM(),
            mcp_client=mcp,
            structured_confirmation_id="confirmation-1",
        )
    ]

    assert mcp.calls[:1] == [("place_order", {"confirmation_id": "confirmation-1"})]
    assert any(event["type"] == "text" and "confirmed" in event["content"] for event in events)
    assert any(event["type"] == "cart" and event["cart"]["lines"] == [] for event in events)
