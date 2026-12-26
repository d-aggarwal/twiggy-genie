"""Small, testable LLM-to-MCP agent loop."""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

from app.agent.llm import _create_client
from app.agent.mcp_client import MCPClient, MCPClientError, MCPToolResult
from app.config import get_settings


MAX_TOOL_EXECUTIONS = 8
SYSTEM_PROMPT = (
    "You are a food ordering assistant. Use only the discovered MCP tools. "
    "Use preview_order before place_order, and only use a confirmation ID returned "
    "by the current preview. Never invent a confirmation ID."
)


def _value(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(key, default)
    return getattr(value, key, default)


def _tool_calls(message: Any) -> list[Any]:
    return list(_value(message, "tool_calls", None) or [])


def _parse_tool_arguments(raw_arguments: Any) -> dict[str, Any]:
    """Parse provider tool arguments without inventing an empty argument pair."""

    if raw_arguments is None or raw_arguments == "":
        return {}
    arguments = json.loads(raw_arguments) if isinstance(raw_arguments, str) else raw_arguments
    if arguments == {"": ""}:
        return {}
    if not isinstance(arguments, dict):
        raise ValueError("tool arguments must be a JSON object")
    return arguments


def _assistant_message(message: Any, calls: Sequence[Any]) -> dict[str, Any]:
    result: dict[str, Any] = {"role": "assistant", "content": _value(message, "content")}
    if calls:
        result["tool_calls"] = [
            {
                "id": _value(call, "id", f"tool-call-{index}"),
                "type": "function",
                "function": {
                    "name": _value(_value(call, "function"), "name"),
                    "arguments": _value(_value(call, "function"), "arguments", "{}"),
                },
            }
            for index, call in enumerate(calls)
        ]
    return result


async def _completion(
    client: Any,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    model: str | None = None,
) -> Any:
    create = client.chat.completions.create
    request: dict[str, Any] = {
        "messages": messages,
        "tools": tools,
        "tool_choice": "auto",
    }
    if model is not None:
        request["model"] = model
    if inspect.iscoroutinefunction(create):
        return await create(**request)
    return await asyncio.to_thread(create, **request)


def _result_payload(result: MCPToolResult) -> dict[str, Any]:
    return {
        "content": result.content,
        "structured_content": result.structured_content,
        "is_error": result.is_error,
    }


def _cart_payload(tool_name: str, result: MCPToolResult) -> Any:
    if tool_name not in {"view_cart", "add_to_cart"}:
        return None
    if isinstance(result.structured_content, Mapping) and "lines" in result.structured_content:
        return result.structured_content
    return None


async def run_agent(
    user_message: str,
    conversation_history: Sequence[Mapping[str, Any]],
    bearer_token: str,
    *,
    mcp_endpoint: str | None = None,
    llm_client: Any | None = None,
    mcp_client: Any | None = None,
    max_tool_executions: int = MAX_TOOL_EXECUTIONS,
) -> AsyncIterator[dict[str, Any]]:
    """Yield agent events while reasoning through MCP tools."""

    own_mcp_client = mcp_client is None
    client = mcp_client or MCPClient(mcp_endpoint or "", bearer_token)
    llm = llm_client or _create_client()
    model = get_settings().llm_model if llm_client is None else None
    messages = [dict(message) for message in conversation_history]
    if not any(message.get("role") == "system" for message in messages):
        messages.insert(0, {"role": "system", "content": SYSTEM_PROMPT})
    messages.append({"role": "user", "content": user_message})

    try:
        if own_mcp_client:
            if not mcp_endpoint:
                raise MCPClientError("An MCP endpoint is required")
            await client.connect()
        tools = client.tools
        executions = 0

        while True:
            response = await _completion(llm, messages, tools, model)
            message = response.choices[0].message
            calls = _tool_calls(message)
            text = _value(message, "content")
            if text:
                yield {"type": "text", "content": text}
            if not calls:
                yield {"type": "done"}
                return

            messages.append(_assistant_message(message, calls))
            for index, call in enumerate(calls):
                if executions >= max_tool_executions:
                    yield {
                        "type": "error",
                        "error": f"Tool execution limit of {max_tool_executions} reached",
                    }
                    yield {"type": "done"}
                    return
                function = _value(call, "function")
                name = _value(function, "name")
                raw_arguments = _value(function, "arguments", "{}")
                try:
                    arguments = _parse_tool_arguments(raw_arguments)
                except (TypeError, ValueError, json.JSONDecodeError) as exc:
                    yield {"type": "error", "error": f"Invalid arguments for {name}: {exc}"}
                    yield {"type": "done"}
                    return

                if name not in {tool["function"]["name"] for tool in tools}:
                    yield {"type": "error", "error": f"Unknown MCP tool: {name}"}
                    yield {"type": "done"}
                    return

                call_id = _value(call, "id", f"tool-call-{executions}-{index}")
                yield {"type": "tool_start", "name": name, "arguments": arguments, "call_id": call_id}
                try:
                    result = await client.call_tool(name, arguments)
                except MCPClientError as exc:
                    yield {"type": "error", "error": str(exc), "name": name}
                    yield {"type": "done"}
                    return
                executions += 1
                payload = _result_payload(result)
                yield {"type": "tool_end", "name": name, "call_id": call_id, "result": payload}
                cart = _cart_payload(name, result)
                if cart is not None:
                    yield {"type": "cart", "cart": cart}
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": name,
                        "content": result.content,
                    }
                )
    except Exception as exc:
        yield {"type": "error", "error": str(exc)}
        yield {"type": "done"}
    finally:
        if own_mcp_client:
            await client.close()
