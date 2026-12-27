"""Authenticated Server-Sent Events endpoint for the agent chat loop."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.loop import run_agent
from app.config import get_settings
from app.db import SessionLocal, get_db
from app.models import Conversation, User
from app.security import current_token, current_user


router = APIRouter(prefix="/api", tags=["chat"])


class ChatAction(BaseModel):
    type: Literal["confirm_order"]
    confirmation_id: str = Field(min_length=1, max_length=255)


class ChatRequest(BaseModel):
    message: str | None = Field(default=None, min_length=1, max_length=20_000)
    conversation_id: str | None = None
    action: ChatAction | None = None

    @model_validator(mode="after")
    def require_one_input(self) -> "ChatRequest":
        if (self.message is None) == (self.action is None):
            raise ValueError("Provide either message or action.")
        return self


def _conversation_id(value: str | None) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="Conversation not found.") from exc


def _owned_conversation(
    session: Session,
    user: User,
    conversation_id: str | None,
) -> uuid.UUID | None:
    parsed = _conversation_id(conversation_id)
    if parsed is None:
        return None
    exists = session.scalar(
        select(Conversation.id).where(
            Conversation.id == parsed,
            Conversation.user_id == user.id,
        )
    )
    if exists is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return parsed


_SECRET_PATTERNS = (
    re.compile(r"(?i)(bearer\s+)[^\s,;]+"),
    re.compile(r"(?i)((?:api[_-]?key|token|password|secret)\s*[:=]\s*)[^\s,;]+"),
)


def _safe_error(exc: BaseException) -> str:
    message = str(exc).strip() or "Unable to process the chat request."
    for pattern in _SECRET_PATTERNS:
        message = pattern.sub(r"\1[REDACTED]", message)
    return message[:2_000]


def _sse(event: dict[str, Any]) -> str:
    event_type = str(event.get("type", "message"))
    payload = dict(event)
    if event_type == "error":
        payload["error"] = _safe_error(RuntimeError(str(payload.get("error", "Agent error."))))
    return f"event: {event_type}\ndata: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


async def _event_stream(
    request: ChatRequest,
    raw_token: str,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    mcp_endpoint: str,
) -> AsyncIterator[str]:
    """Run the agent and yield each event immediately as an SSE frame."""

    try:
        with SessionLocal() as session:
            user = session.get(User, user_id)
            if user is None:
                yield _sse({"type": "error", "error": "Authentication failed."})
                yield _sse({"type": "done"})
                return
            async for event in run_agent(
                request.message or "[confirm_order action]",
                [],
                raw_token,
                mcp_endpoint=mcp_endpoint,
                conversation_id=conversation_id,
                session=session,
                user=user,
                structured_confirmation_id=(
                    request.action.confirmation_id if request.action is not None else None
                ),
            ):
                yield _sse(event)
    except Exception as exc:
        yield _sse({"type": "error", "error": _safe_error(exc)})
        yield _sse({"type": "done"})


@router.post("/chat")
async def chat(
    request: ChatRequest,
    http_request: Request,
    raw_token: str = Depends(current_token),
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> StreamingResponse:
    conversation_id = _owned_conversation(session, user, request.conversation_id)
    configured_endpoint = get_settings().mcp_endpoint
    if configured_endpoint:
        mcp_endpoint = configured_endpoint.rstrip("/")
        if not mcp_endpoint.endswith("/mcp"):
            mcp_endpoint += "/mcp"
    else:
        forwarded_proto = http_request.headers.get("x-forwarded-proto")
        scheme = forwarded_proto.split(",", 1)[0].strip() if forwarded_proto else http_request.url.scheme
        mcp_endpoint = f"{scheme}://{http_request.url.netloc}/mcp"
    return StreamingResponse(
        _event_stream(request, raw_token, user.id, conversation_id, mcp_endpoint),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "Content-Type": "text/event-stream",
        },
    )
