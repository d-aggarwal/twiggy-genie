"""Unit tests for the LLM-to-MCP agent loop."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent.loop import _completion, run_agent
from app.agent.mcp_client import MCPClientError, MCPToolResult


def _response(content: str | None = None, calls: list[Any] | None = None) -> Any:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content, tool_calls=calls or [])
            )
        ]
    )


def _call(name: str, arguments: dict[str, Any], call_id: str = "call-1") -> Any:
    import json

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
    def __init__(self, results: dict[str, MCPToolResult] | None = None) -> None:
        self.tools = [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": "fake tool",
                    "parameters": {"type": "object"},
                },
            }
            for name in ("search_restaurants", "view_cart", "add_to_cart")
        ]
        self.results = results or {}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> MCPToolResult:
        self.calls.append((name, arguments))
        result = self.results.get(name)
        if result is None:
            return MCPToolResult('{"ok": true}')
        return result


async def _events(**kwargs: Any) -> list[dict[str, Any]]:
    return [event async for event in run_agent(**kwargs)]


@pytest.mark.anyio
async def test_gpt_oss_request_uses_supported_completion_parameters() -> None:
    """Do not send reasoning_format unsupported by the installed client."""
    class CompletionClient:
        def __init__(self) -> None:
            self.request: dict[str, Any] | None = None
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

        async def create(self, **request: Any) -> Any:
            self.request = request
            return _response(content="done")

    client = CompletionClient()
    await _completion(client, [{"role": "user", "content": "Find lunch"}], [], "openai/gpt-oss-20b")

    assert client.request is not None
    assert "reasoning_format" not in client.request
    assert "reasoning_effort" not in client.request


@pytest.mark.anyio
async def test_one_tool_call_then_final_text() -> None:
    llm = FakeLLM(
        [
            _response(calls=[_call("search_restaurants", {"query": "spicy"})]),
            _response(content="I found several spicy options."),
        ]
    )
    mcp = FakeMCP()

    events = await _events(
        user_message="Find spicy food",
        conversation_history=[],
        bearer_token="test-token",
        llm_client=llm,
        mcp_client=mcp,
    )

    assert [event["type"] for event in events] == ["tool_start", "tool_end", "text", "done"]
    assert mcp.calls == [("search_restaurants", {"query": "spicy"})]


@pytest.mark.anyio
async def test_multiple_sequential_tool_calls_are_executed() -> None:
    llm = FakeLLM(
        [
            _response(calls=[_call("search_restaurants", {"query": "pizza"}, "one")]),
            _response(calls=[_call("view_cart", {}, "two")]),
            _response(content="The cart is ready."),
        ]
    )
    mcp = FakeMCP()

    events = await _events(
        user_message="Search and then show my cart",
        conversation_history=[],
        bearer_token="test-token",
        llm_client=llm,
        mcp_client=mcp,
    )

    assert [name for name, _ in mcp.calls] == ["search_restaurants", "view_cart"]
    assert [event["type"] for event in events].count("tool_start") == 2


@pytest.mark.anyio
async def test_tool_results_are_added_to_the_next_llm_request() -> None:
    llm = FakeLLM(
        [
            _response(calls=[_call("search_restaurants", {"city": "Bengaluru"})]),
            _response(content="Here are the results."),
        ]
    )
    mcp = FakeMCP({"search_restaurants": MCPToolResult('{"restaurants": ["R1"]}')})

    await _events(
        user_message="Find restaurants",
        conversation_history=[{"role": "user", "content": "Earlier request"}],
        bearer_token="test-token",
        llm_client=llm,
        mcp_client=mcp,
    )

    next_messages = llm.requests[1]["messages"]
    assert next_messages[-1] == {
        "role": "tool",
        "tool_call_id": "call-1",
        "name": "search_restaurants",
        "content": '{"restaurants": ["R1"]}',
    }


@pytest.mark.anyio
async def test_zero_search_results_followed_by_text_preserves_valid_tool_message_format(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.agent.loop._open_conversation", lambda *_args, **_kwargs: None)
    llm = FakeLLM(
        [
            _response(calls=[SimpleNamespace(
                id="search-call",
                function=SimpleNamespace(
                    name="search_restaurants",
                    # Some providers expose already-decoded arguments.
                    arguments={"city": "Bengaluru", "max_price": 500, "spice_level": "spicy"},
                ),
            )]),
            _response(content="No matching restaurants were found."),
        ]
    )
    mcp = FakeMCP({
        "search_restaurants": MCPToolResult(
            '{"restaurants": [], "total_matches": 0, "hint": "No matching restaurants found."}',
            structured_content={
                "restaurants": [],
                "total_matches": 0,
                "hint": "No matching restaurants found.",
            },
        )
    })

    events = await _events(
        user_message="Find spicy vegetarian food in Bengaluru under 500",
        conversation_history=[],
        bearer_token="test-token",
        llm_client=llm,
        mcp_client=mcp,
    )

    assert [event["type"] for event in events] == ["tool_start", "tool_end", "text", "done"]
    assert mcp.calls == [("search_restaurants", {"city": "Bengaluru", "max_price": 500, "spice_level": "spicy"})]
    next_messages = llm.requests[1]["messages"]
    assistant = next_messages[-2]
    tool = next_messages[-1]
    assert assistant["role"] == "assistant"
    assert assistant["tool_calls"][0]["id"] == "search-call"
    assert isinstance(assistant["tool_calls"][0]["function"]["arguments"], str)
    assert json.loads(assistant["tool_calls"][0]["function"]["arguments"]) == {
        "city": "Bengaluru", "max_price": 500, "spice_level": "spicy"
    }
    assert tool == {
        "role": "tool",
        "tool_call_id": "search-call",
        "name": "search_restaurants",
        "content": '{"restaurants": [], "total_matches": 0, "hint": "No matching restaurants found."}',
    }


@pytest.mark.anyio
async def test_malformed_tool_arguments_stop_before_a_second_llm_request(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.agent.loop._open_conversation", lambda *_args, **_kwargs: None)
    llm = FakeLLM(
        [_response(calls=[SimpleNamespace(
            id="bad-call",
            function=SimpleNamespace(name="search_restaurants", arguments='{"city":'),
        )])]
    )

    events = await _events(
        user_message="Find restaurants",
        conversation_history=[],
        bearer_token="test-token",
        llm_client=llm,
        mcp_client=FakeMCP(),
    )

    assert [event["type"] for event in events] == ["error", "done"]
    assert "Invalid arguments for search_restaurants" in events[0]["error"]
    assert len(llm.requests) == 1


@pytest.mark.anyio
async def test_empty_tool_arguments_are_normalized_to_an_empty_dict() -> None:
    empty_arguments_call = SimpleNamespace(
        id="preview-call",
        function=SimpleNamespace(name="preview_order", arguments='{"": ""}'),
    )
    llm = FakeLLM(
        [
            _response(calls=[empty_arguments_call]),
            _response(content="The order preview is ready."),
        ]
    )
    mcp = FakeMCP()
    mcp.tools.append(
        {
            "type": "function",
            "function": {
                "name": "preview_order",
                "description": "fake tool",
                "parameters": {"type": "object"},
            },
        }
    )

    await _events(
        user_message="Preview my order",
        conversation_history=[],
        bearer_token="test-token",
        llm_client=llm,
        mcp_client=mcp,
    )

    assert mcp.calls == [("preview_order", {})]


@pytest.mark.anyio
async def test_unknown_tool_call_is_rejected() -> None:
    llm = FakeLLM([_response(calls=[_call("delete_database", {})])])
    mcp = FakeMCP()

    events = await _events(
        user_message="Do something",
        conversation_history=[],
        bearer_token="test-token",
        llm_client=llm,
        mcp_client=mcp,
    )

    assert events[-2]["type"] == "error"
    assert "Unknown MCP tool" in events[-2]["error"]
    assert mcp.calls == []


@pytest.mark.anyio
async def test_provider_channel_metadata_in_tool_name_is_rejected_before_mcp_call() -> None:
    """A leaked provider channel marker must not become an executable tool name."""

    llm = FakeLLM(
        [
            _response(calls=[_call("search_restaurants", {"city": "Bengaluru"})]),
            _response(
                calls=[
                    _call(
                        "ask<|channel|>commentary",
                        {"question": "Which option do you prefer?"},
                        "malformed-channel-call",
                    )
                ]
            ),
        ]
    )
    mcp = FakeMCP({"search_restaurants": MCPToolResult('{"restaurants": []}')})

    events = await _events(
        user_message="Find a light Jain lunch",
        conversation_history=[],
        bearer_token="test-token",
        llm_client=llm,
        mcp_client=mcp,
    )

    assert [name for name, _ in mcp.calls] == ["search_restaurants"]
    assert events[-2] == {
        "type": "error",
        "error": "Unknown MCP tool: ask<|channel|>commentary",
    }
    assert events[-1] == {"type": "done"}
    assert len(llm.requests) == 2


@pytest.mark.anyio
async def test_tool_execution_limit_is_eight() -> None:
    llm = FakeLLM([_response(calls=[_call("view_cart", {})]) for _ in range(9)])
    mcp = FakeMCP()

    events = await _events(
        user_message="Keep checking",
        conversation_history=[],
        bearer_token="test-token",
        llm_client=llm,
        mcp_client=mcp,
    )

    assert len(mcp.calls) == 8
    assert events[-2]["type"] == "error"
    assert "limit of 8" in events[-2]["error"]


@pytest.mark.anyio
async def test_mcp_error_produces_error_event() -> None:
    class ErrorMCP(FakeMCP):
        async def call_tool(self, name: str, arguments: dict[str, Any]) -> MCPToolResult:
            raise MCPClientError("backend rejected the request")

    llm = FakeLLM([_response(calls=[_call("view_cart", {})])])
    events = await _events(
        user_message="Show my cart",
        conversation_history=[],
        bearer_token="test-token",
        llm_client=llm,
        mcp_client=ErrorMCP(),
    )

    assert events[-2] == {
        "type": "error",
        "error": "backend rejected the request",
        "name": "view_cart",
    }


@pytest.mark.anyio
async def test_cart_event_is_emitted_for_cart_result() -> None:
    cart = {"cart_id": "C1", "lines": [], "subtotal": 0}
    llm = FakeLLM(
        [
            _response(calls=[_call("view_cart", {})]),
            _response(content="Your cart is empty."),
        ]
    )
    mcp = FakeMCP({"view_cart": MCPToolResult("cart", structured_content=cart)})

    events = await _events(
        user_message="Show my cart",
        conversation_history=[],
        bearer_token="test-token",
        llm_client=llm,
        mcp_client=mcp,
    )

    assert {"type": "cart", "cart": cart} in events
