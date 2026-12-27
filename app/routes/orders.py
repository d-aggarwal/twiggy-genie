"""Authenticated order preview routes."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import SessionLocal, get_db
from app.models import User
from app.models import Order, OrderEvent
from app.security import current_user
from app.services.orders import cancel_order, place_order, preview_order, track_order


router = APIRouter(prefix="/api/orders", tags=["orders"])


class OrderPreviewItem(BaseModel):
    dish_id: str
    dish_name: str
    quantity: int
    unit_price: int
    line_total: int


class OrderPreviewResponse(BaseModel):
    items: list[OrderPreviewItem]
    total: int
    eta: int
    address: str | None
    warnings: list[str]
    confirmation_id: str
    expires_at: str
    over_budget: bool
    requires_second_confirmation: bool


class PlaceOrderRequest(BaseModel):
    confirmation_id: str


class PlaceOrderResponse(BaseModel):
    needs_second_confirmation: bool
    confirmation_id: str | None = None
    expires_at: str | None = None
    order_id: str | None = None
    status: str | None = None
    total: int | None = None


class OrderTrackingEvent(BaseModel):
    status: str
    details: dict[str, Any] | None = None
    created_at: str


class OrderTrackingResponse(BaseModel):
    order_id: str
    status: str
    events: list[OrderTrackingEvent]
    estimated_minutes_remaining: int


TERMINAL_ORDER_STATUSES = {"DELIVERED", "CANCELLED"}


def _order_uuid(order_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(order_id)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="Order not found.") from exc


def _order_event_sse(event: OrderEvent) -> str:
    payload = {
        "order_id": str(event.order_id),
        "status": event.status,
        "created_at": event.created_at.isoformat(),
        "details": event.details,
    }
    return f"id: {event.id}\nevent: order_status\ndata: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


async def _order_event_stream(
    request: Request,
    order_id: uuid.UUID,
    user_id: uuid.UUID,
    last_event_id: str | None,
) -> AsyncIterator[str]:
    """Poll persisted order events until the order reaches a terminal state."""

    sent_ids: set[str] = set()
    resume_seen = last_event_id is None
    with SessionLocal() as stream_session:
        while True:
            if await request.is_disconnected():
                return

            order = stream_session.scalar(
                select(Order).where(Order.id == order_id, Order.user_id == user_id)
            )
            if order is None:
                return

            events = stream_session.scalars(
                select(OrderEvent)
                .where(OrderEvent.order_id == order_id)
                .order_by(OrderEvent.created_at, OrderEvent.id)
            ).all()
            event_ids = {str(event.id) for event in events}
            if not resume_seen and last_event_id not in event_ids:
                # A stale or unknown cursor starts from the currently
                # persisted history instead of silently skipping it.
                resume_seen = True

            for event in events:
                event_id = str(event.id)
                if not resume_seen:
                    if event_id == last_event_id:
                        resume_seen = True
                    continue
                if event_id in sent_ids:
                    continue
                sent_ids.add(event_id)
                yield _order_event_sse(event)
                if event.status in TERMINAL_ORDER_STATUSES:
                    return

            if order.status in TERMINAL_ORDER_STATUSES:
                return
            await asyncio.sleep(1)


@router.post("/preview", response_model=OrderPreviewResponse)
def create_order_preview(
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    result = preview_order(session, user)
    session.commit()
    return result


@router.post("", response_model=PlaceOrderResponse)
def place_order_route(
    request: PlaceOrderRequest,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    result = place_order(session, user, request.confirmation_id)
    session.commit()
    return result


@router.get("/{order_id}", response_model=OrderTrackingResponse)
def get_order_tracking(
    order_id: str,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    result = track_order(session, user, order_id)
    session.commit()
    return result


@router.get("/{order_id}/events")
async def order_events(
    order_id: str,
    request: Request,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> StreamingResponse:
    parsed_order_id = _order_uuid(order_id)
    owned = session.scalar(
        select(Order.id).where(Order.id == parsed_order_id, Order.user_id == user.id)
    )
    if owned is None:
        raise HTTPException(status_code=404, detail="Order not found.")
    return StreamingResponse(
        _order_event_stream(
            request,
            parsed_order_id,
            user.id,
            request.headers.get("Last-Event-ID"),
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "Content-Type": "text/event-stream",
        },
    )


@router.delete("/{order_id}")
def cancel_order_route(
    order_id: str,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    result = cancel_order(session, user, order_id)
    session.commit()
    return result
