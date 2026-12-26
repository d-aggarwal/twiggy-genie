"""Async Streamable HTTP MCP client used by the agent loop."""

from __future__ import annotations

import json
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


class MCPClientError(RuntimeError):
    """A connection, protocol, or tool execution error from the MCP client."""


@dataclass(frozen=True)
class MCPToolResult:
    """Tool output in a form that can be sent back to the LLM."""

    content: str
    structured_content: Any = None
    is_error: bool = False


def _json_content(value: Any) -> str:
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def _content_text(content: list[Any]) -> str:
    parts: list[str] = []
    for item in content:
        text = getattr(item, "text", None)
        if text is not None:
            parts.append(text)
        else:
            parts.append(_json_content(item.model_dump() if hasattr(item, "model_dump") else item))
    return "\n".join(parts)


class MCPClient:
    """Connect to one authenticated MCP Streamable HTTP endpoint."""

    def __init__(self, endpoint: str, bearer_token: str, *, timeout: float = 30.0) -> None:
        self.endpoint = endpoint.rstrip("/")
        self.bearer_token = bearer_token
        self.timeout = timeout
        self._stack: AsyncExitStack | None = None
        self._session: ClientSession | None = None
        self._tools: list[dict[str, Any]] = []

    @property
    def tools(self) -> list[dict[str, Any]]:
        """Return discovered tools in OpenAI-compatible function format."""

        return list(self._tools)

    async def connect(self) -> list[dict[str, Any]]:
        """Open, initialize, and discover the authenticated MCP session."""

        if self._session is not None:
            return self.tools

        stack = AsyncExitStack()
        try:
            http_client = await stack.enter_async_context(
                httpx.AsyncClient(
                    headers={"Authorization": f"Bearer {self.bearer_token}"},
                    timeout=self.timeout,
                )
            )
            streams = await stack.enter_async_context(
                streamable_http_client(self.endpoint, http_client=http_client)
            )
            session = await stack.enter_async_context(ClientSession(*streams))
            await session.initialize()
            listed = await session.list_tools()
            self._session = session
            self._stack = stack
            self._tools = [self._to_openai_tool(tool) for tool in listed.tools]
            return self.tools
        except Exception as exc:
            await stack.aclose()
            if isinstance(exc, MCPClientError):
                raise
            raise MCPClientError(f"Could not connect to MCP endpoint: {exc}") from exc

    async def close(self) -> None:
        if self._stack is not None:
            await self._stack.aclose()
        self._stack = None
        self._session = None
        self._tools = []

    async def __aenter__(self) -> "MCPClient":
        await self.connect()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        await self.close()

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> MCPToolResult:
        """Call a discovered tool, rejecting names absent from tools/list."""

        if name not in {tool["function"]["name"] for tool in self._tools}:
            raise MCPClientError(f"Unknown MCP tool: {name}")
        if self._session is None:
            raise MCPClientError("MCP session is not connected")

        try:
            result = await self._session.call_tool(name, arguments)
        except Exception as exc:
            raise MCPClientError(f"MCP tool {name!r} failed: {exc}") from exc

        structured = getattr(result, "structured_content", None)
        content = _content_text(getattr(result, "content", []))
        if structured is not None:
            content = _json_content(structured)
        is_error = bool(getattr(result, "is_error", False))
        if is_error:
            raise MCPClientError(f"MCP tool {name!r} returned an error: {content}")
        return MCPToolResult(content, structured, False)

    @staticmethod
    def _to_openai_tool(tool: Any) -> dict[str, Any]:
        schema = getattr(tool, "input_schema", None)
        if schema is None:
            schema = getattr(tool, "inputSchema", {})
        return {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description or "",
                "parameters": schema,
            },
        }
