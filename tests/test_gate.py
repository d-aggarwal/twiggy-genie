"""Focused tests for the agent confirmation gate."""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace
from typing import Any
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent.gate import confirmation_gate, is_plain_yes
from app.agent.loop import run_agent
from app.agent.mcp_client import MCPToolResult


def _call(name: str, arguments: dict[str, Any], call_id: str = "call-1") -> Any:
    return SimpleNamespace(
        id=call_id,
        function=SimpleNamespace(name=name, arguments=json.dumps(arguments)),
    )


def _response(content: str | None = None, calls: list[Any] | None = None) -> Any:
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=calls or []))])


class FakeLLM:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = iter(responses)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    async def create(self, **_: Any) -> Any:
        return next(self.responses)


class FakeMCP:
    def __init__(self, results: dict[str, MCPToolResult] | None = None) -> None:
        self.tools = [{"type": "function", "function": {"name": name, "parameters": {"type": "object"}}} for name in ("preview_order", "place_order")]
        self.results = results or {}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> MCPToolResult:
        self.calls.append((name, arguments))
        return self.results.get(name, MCPToolResult("{}"))


def test_plain_affirmatives_match_the_entire_normalized_message() -> None:
    assert is_plain_yes("  YeS  ")
    assert is_plain_yes("haan")
    assert not is_plain_yes("yes but make it two")
    assert not is_plain_yes("yes please add another")
    assert not is_plain_yes("not yes")
    assert not is_plain_yes("order it")


@pytest.mark.parametrize("answer", ["yes", "haan"])
def test_matching_saved_preview_allows(answer: str) -> None:
    decision = confirmation_gate(answer, {"confirmation_id": "C1", "items": []}, "C1")
    assert decision.allowed


def test_gate_rejects_missing_or_mismatched_preview() -> None:
    assert not confirmation_gate("yes", None, "C1").allowed
    assert not confirmation_gate("yes", {"confirmation_id": "C1"}, "C2").allowed


@pytest.mark.anyio
async def test_place_order_without_prior_visible_preview_is_not_called() -> None:
    llm = FakeLLM([_response(calls=[_call("place_order", {"confirmation_id": "C1"})]), _response(content="blocked")])
    mcp = FakeMCP()
    events = [event async for event in run_agent("yes", [], "token", llm_client=llm, mcp_client=mcp)]
    assert mcp.calls == []
    assert events[1]["result"]["is_error"] is True
    assert "No order preview" in events[1]["result"]["content"]


@pytest.mark.anyio
async def test_preview_and_approval_in_same_turn_are_blocked() -> None:
    preview = MCPToolResult('{"confirmation_id":"C1"}', {"confirmation_id": "C1", "items": []})
    llm = FakeLLM([
        _response(calls=[_call("preview_order", {})]),
        _response(calls=[_call("place_order", {"confirmation_id": "C1"})]),
        _response(content="blocked"),
    ])
    mcp = FakeMCP({"preview_order": preview})
    events = [event async for event in run_agent("yes", [], "token", llm_client=llm, mcp_client=mcp)]
    assert [name for name, _ in mcp.calls] == ["preview_order"]
    assert any(event.get("result", {}).get("is_error") for event in events if event["type"] == "tool_end")
