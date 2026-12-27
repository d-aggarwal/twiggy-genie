"""Small, testable LLM-to-MCP agent loop."""

from __future__ import annotations

import asyncio
import inspect
import json
import re
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.llm import _create_client
from app.agent.gate import confirmation_gate
from app.agent.mcp_client import MCPClient, MCPClientError, MCPToolResult
from app.agent.prompt import build_system_prompt
from app.config import get_settings
from app.db import SessionLocal
from app.models import Conversation, Message, User
from app.security import user_from_token
from app.services.cart import view_cart


MAX_TOOL_EXECUTIONS = 8
MAX_HISTORY_TURNS = 12
SYSTEM_PROMPT = build_system_prompt()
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
                    "arguments": _tool_arguments_json(
                        _value(_value(call, "function"), "arguments", "{}")
                    ),
                },
            }
            for index, call in enumerate(calls)
        ]
    return result


def _tool_arguments_json(raw_arguments: Any) -> str:
    """Return tool arguments in the JSON-string form required by chat APIs."""

    try:
        arguments = _parse_tool_arguments(raw_arguments)
    except (TypeError, ValueError, json.JSONDecodeError):
        # Preserve malformed strings for the existing validation path, but never
        # send a non-string value back to an OpenAI-compatible provider.
        return raw_arguments if isinstance(raw_arguments, str) else json.dumps(raw_arguments, ensure_ascii=False, default=str)
    return json.dumps(arguments, ensure_ascii=False, separators=(",", ":"))


_SECRET_PATTERNS = (
    re.compile(r"(?i)(bearer\s+)[^\s,;]+"),
    re.compile(r"(?i)((?:api[_-]?key|token|password|secret)\s*[:=]\s*)[^\s,;]+"),
)


def _safe_text(value: Any, bearer_token: str) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    if bearer_token:
        text = text.replace(bearer_token, "[REDACTED]")
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(r"\1[REDACTED]", text)
    return text


def _safe_metadata(value: Any, bearer_token: str) -> Any:
    if isinstance(value, str):
        return _safe_text(value, bearer_token)
    if isinstance(value, Mapping):
        return {str(key): _safe_metadata(item, bearer_token) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe_metadata(item, bearer_token) for item in value]
    return value


@dataclass
class _ConversationState:
    session: Session
    conversation: Conversation
    user: User
    turn_id: uuid.UUID
    next_sequence: int
    history_rows: list[Message]
    owns_session: bool = False


def _history_messages(
    rows: Sequence[Message],
    *,
    max_history_turns: int = MAX_HISTORY_TURNS,
) -> list[dict[str, Any]]:
    """Convert stored messages back to provider messages, keeping whole turns."""

    if not rows:
        return []
    turn_ids: list[uuid.UUID] = []
    for row in rows:
        if row.turn_id not in turn_ids:
            turn_ids.append(row.turn_id)
    selected = set(turn_ids[-max_history_turns:])
    return [
        {
            "role": row.role,
            "content": row.content,
            **(
                {"tool_calls": row.message_metadata["tool_calls"]}
                if row.role == "assistant"
                and isinstance(row.message_metadata, Mapping)
                and row.message_metadata.get("tool_calls")
                else {}
            ),
            **(
                {"tool_call_id": row.tool_call_id, "name": row.tool_name}
                if row.role == "tool"
                else {}
            ),
        }
        for row in rows
        if row.turn_id in selected
    ]


def _visible_confirmation_from_rows(rows: Sequence[Message]) -> dict[str, Any] | None:
    for row in reversed(rows):
        metadata = row.message_metadata
        if isinstance(metadata, Mapping) and metadata.get("visible_preview"):
            preview = metadata.get("preview")
            if isinstance(preview, Mapping) and preview.get("confirmation_id"):
                return dict(preview)
    return None


def _open_conversation(
    conversation_id: str | uuid.UUID | None,
    bearer_token: str,
    *,
    session: Session | None,
    user: User | None,
) -> _ConversationState | None:
    owns_session = session is None
    db = session or SessionLocal()
    try:
        authenticated_user = user or user_from_token(db, bearer_token)
        if authenticated_user is None:
            if conversation_id is not None:
                raise ValueError("Conversation is not available.")
            db.close() if owns_session else None
            return None
        if conversation_id is None:
            conversation = Conversation(user_id=authenticated_user.id)
            db.add(conversation)
            db.flush()
        else:
            try:
                parsed_id = conversation_id if isinstance(conversation_id, uuid.UUID) else uuid.UUID(str(conversation_id))
            except (TypeError, ValueError) as exc:
                raise ValueError("Conversation is not available.") from exc
            conversation = db.scalar(
                select(Conversation).where(
                    Conversation.id == parsed_id,
                    Conversation.user_id == authenticated_user.id,
                )
            )
            if conversation is None:
                raise ValueError("Conversation is not available.")
        rows = db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation.id)
            .order_by(Message.sequence)
        ).all()
        next_sequence = max((row.sequence for row in rows), default=0) + 1
        return _ConversationState(
            session=db,
            conversation=conversation,
            user=authenticated_user,
            turn_id=uuid.uuid4(),
            next_sequence=next_sequence,
            history_rows=list(rows),
            owns_session=owns_session,
        )
    except Exception:
        if owns_session:
            db.rollback()
            db.close()
        raise


def _save_message(
    state: _ConversationState,
    *,
    role: str,
    content: Any,
    bearer_token: str,
    metadata: Mapping[str, Any] | None = None,
    tool_call_id: str | None = None,
    tool_name: str | None = None,
) -> Message:
    row = Message(
        conversation_id=state.conversation.id,
        role=role,
        content=_safe_text(content, bearer_token),
        turn_id=state.turn_id,
        sequence=state.next_sequence,
        tool_call_id=tool_call_id,
        tool_name=tool_name,
        message_metadata=_safe_metadata(metadata, bearer_token) if metadata is not None else None,
    )
    state.next_sequence += 1
    state.session.add(row)
    state.session.flush()
    state.session.commit()
    return row


def _mark_visible_preview(state: _ConversationState | None, row: Message, preview: Mapping[str, Any]) -> None:
    if state is None:
        return
    row.message_metadata = {
        **(row.message_metadata or {}),
        "visible_preview": True,
        "preview": dict(preview),
    }
    state.session.commit()


def _cart_context(state: _ConversationState | None) -> dict[str, Any] | None:
    if state is None:
        return None
    try:
        return view_cart(state.session, state.user)
    except Exception:
        return None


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


def _visible_confirmation_from_history(history: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    """Recover only confirmation events that the caller previously displayed."""

    for message in reversed(history):
        if message.get("type") not in {"preview", "confirmation_prompt"}:
            continue
        preview = message.get("preview")
        if isinstance(preview, Mapping) and preview.get("confirmation_id"):
            return dict(preview)
    return None


def _confirmation_payload(name: str, result: MCPToolResult) -> dict[str, Any] | None:
    if name == "preview_order" and isinstance(result.structured_content, Mapping):
        if result.structured_content.get("confirmation_id"):
            return dict(result.structured_content)
    if name == "place_order" and isinstance(result.structured_content, Mapping):
        if (
            result.structured_content.get("needs_second_confirmation")
            or result.structured_content.get("status") == "needs_second_confirmation"
        ) and result.structured_content.get("confirmation_id"):
            return dict(result.structured_content)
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
    conversation_id: str | uuid.UUID | None = None,
    session: Session | None = None,
    user: User | None = None,
    max_history_turns: int = MAX_HISTORY_TURNS,
    structured_confirmation_id: str | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Yield agent events while reasoning through MCP tools."""

    own_mcp_client = mcp_client is None
    client = mcp_client or MCPClient(mcp_endpoint or "", bearer_token)
    llm = llm_client or _create_client()
    model = get_settings().llm_model if llm_client is None else None
    conversation_state: _ConversationState | None = None
    try:
        conversation_state = _open_conversation(
            conversation_id,
            bearer_token,
            session=session,
            user=user,
        )
    except Exception as exc:
        yield {"type": "error", "error": str(exc)}
        yield {"type": "done"}
        return

    if conversation_state is not None:
        stored_rows = conversation_state.history_rows
        history_messages = _history_messages(
            stored_rows,
            max_history_turns=max_history_turns,
        )
        saved_preview = _visible_confirmation_from_rows(stored_rows)
    else:
        stored_rows = []
        history_messages = [dict(message) for message in conversation_history if message.get("role")]
        saved_preview = _visible_confirmation_from_history(conversation_history)

    # Preview/confirmation events are UI state, not provider chat messages.
    messages = history_messages
    if conversation_state is None and conversation_history:
        messages = [dict(message) for message in conversation_history if message.get("role")]
    cart = _cart_context(conversation_state)
    profile = conversation_state.user.profile if conversation_state is not None else None
    messages = [message for message in messages if message.get("role") != "system"]
    messages.insert(
        0,
        {
            "role": "system",
            "content": build_system_prompt(profile, cart),
        },
    )
    messages.append({"role": "user", "content": user_message})
    if conversation_state is not None:
        yield {
            "type": "conversation",
            "conversation_id": str(conversation_state.conversation.id),
        }
        _save_message(
            conversation_state,
            role="user",
            content=user_message,
            bearer_token=bearer_token,
        )

    try:
        if own_mcp_client:
            if not mcp_endpoint:
                raise MCPClientError("An MCP endpoint is required")
            await client.connect()
        tools = client.tools
        executions = 0

        while True:
            structured_confirmation = structured_confirmation_id is not None
            if structured_confirmation:
                calls = [{
                    "id": f"structured-confirmation-{uuid.uuid4()}",
                    "type": "function",
                    "function": {
                        "name": "place_order",
                        "arguments": json.dumps({"confirmation_id": structured_confirmation_id}),
                    },
                }]
                message = {"content": None, "tool_calls": calls}
                structured_confirmation_id = None
            else:
                response = await _completion(llm, messages, tools, model)
                message = response.choices[0].message
                calls = _tool_calls(message)
            text = _value(message, "content")
            if text:
                if not calls and conversation_state is not None:
                    _save_message(
                        conversation_state,
                        role="assistant",
                        content=text,
                        bearer_token=bearer_token,
                    )
                yield {"type": "text", "content": text}
            if not calls:
                yield {"type": "done"}
                return

            assistant_message = _assistant_message(message, calls)
            messages.append(assistant_message)
            if conversation_state is not None:
                _save_message(
                    conversation_state,
                    role="assistant",
                    content=assistant_message.get("content") or "",
                    bearer_token=bearer_token,
                    metadata={"tool_calls": assistant_message["tool_calls"]},
                )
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

                if name == "place_order":
                    decision = confirmation_gate(
                        user_message,
                        saved_preview,
                        arguments.get("confirmation_id"),
                        structured_action=structured_confirmation,
                    )
                    if not decision.allowed:
                        blocked = MCPToolResult(
                            f"place_order blocked by confirmation gate: {decision.reason}",
                            is_error=True,
                        )
                        yield {
                            "type": "tool_end",
                            "name": name,
                            "call_id": call_id,
                            "result": _result_payload(blocked),
                        }
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": call_id,
                                "name": name,
                                "content": blocked.content,
                            }
                        )
                        if conversation_state is not None:
                            _save_message(
                                conversation_state,
                                role="tool",
                                content=blocked.content,
                                bearer_token=bearer_token,
                                metadata={"is_error": True},
                                tool_call_id=call_id,
                                tool_name=name,
                            )
                        continue

                try:
                    result = await client.call_tool(name, arguments)
                except MCPClientError as exc:
                    yield {"type": "error", "error": str(exc), "name": name}
                    yield {"type": "done"}
                    return
                executions += 1
                payload = _result_payload(result)
                tool_row = None
                if conversation_state is not None:
                    tool_row = _save_message(
                        conversation_state,
                        role="tool",
                        content=result.content,
                        bearer_token=bearer_token,
                        metadata={
                            "structured_content": result.structured_content,
                            "is_error": result.is_error,
                        },
                        tool_call_id=call_id,
                        tool_name=name,
                    )
                yield {"type": "tool_end", "name": name, "call_id": call_id, "result": payload}
                confirmation = _confirmation_payload(name, result)
                if confirmation is not None:
                    # This state is intentionally not assigned to saved_preview
                    # in the current turn. It becomes eligible only if the
                    # caller stores this emitted event in the next history.
                    event_type = "preview" if name == "preview_order" else "confirmation_prompt"
                    yield {"type": event_type, "preview": confirmation}
                    _mark_visible_preview(conversation_state, tool_row, confirmation)
                cart = _cart_payload(name, result)
                if cart is not None:
                    yield {"type": "cart", "cart": cart}
                if (
                    name == "place_order"
                    and isinstance(result.structured_content, Mapping)
                    and result.structured_content.get("status") == "placed"
                    and "view_cart" in {tool["function"]["name"] for tool in tools}
                ):
                    try:
                        current_cart = await client.call_tool("view_cart", {})
                    except MCPClientError:
                        current_cart = None
                    if current_cart is not None and isinstance(current_cart.structured_content, Mapping):
                        yield {"type": "cart", "cart": current_cart.structured_content}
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
        if conversation_state is not None and conversation_state.owns_session:
            conversation_state.session.close()
