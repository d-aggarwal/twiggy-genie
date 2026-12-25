"""Persisted order-status simulation helpers."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from app.models import Order, OrderEvent


STATUS_DURATIONS: dict[str, int] = {
    "PLACED": 60,
    "ACCEPTED": 60,
    "PREPARING": 120,
    "OUT_FOR_DELIVERY": 120,
}
NEXT_STATUS = {
    "PLACED": "ACCEPTED",
    "ACCEPTED": "PREPARING",
    "PREPARING": "OUT_FOR_DELIVERY",
    "OUT_FOR_DELIVERY": "DELIVERED",
}
ACTIVE_STATUSES = tuple(STATUS_DURATIONS)


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def advance_order(order: Order, now: datetime | None = None) -> Order:
    """Advance an order using persisted event timestamps.

    Transition timestamps are the exact due times derived from the previous
    persisted state. This makes catch-up deterministic after a restart and
    records every intermediate state when multiple durations have elapsed.
    """

    current_time = _utc(now or datetime.now(timezone.utc))
    events = {event.status: event for event in order.events}

    # Orders placed before lifecycle events were introduced still get a
    # persisted starting event when first observed.
    if order.status == "PLACED" and "PLACED" not in events:
        placed_at = _utc(order.placed_at)
        initial = OrderEvent(status="PLACED", created_at=placed_at)
        order.events.append(initial)
        if session := object_session(order):
            session.add(initial)
        events["PLACED"] = initial

    current = order.status
    while current in NEXT_STATUS:
        started_at = events.get(current)
        state_started = _utc(started_at.created_at if started_at else order.placed_at)
        due_at = state_started + timedelta(seconds=STATUS_DURATIONS[current])
        if current_time < due_at:
            break

        next_status = NEXT_STATUS[current]
        transition = events.get(next_status)
        if transition is None:
            transition = OrderEvent(status=next_status, created_at=due_at)
            order.events.append(transition)
            if session := object_session(order):
                session.add(transition)
            events[next_status] = transition
        order.status = next_status
        current = next_status

    return order


def estimated_minutes_remaining(order: Order, now: datetime | None = None) -> int:
    """Return the remaining minutes in the persisted current state."""

    if order.status not in STATUS_DURATIONS:
        return 0
    current_time = _utc(now or datetime.now(timezone.utc))
    events = {event.status: event for event in order.events}
    started_at = events.get(order.status)
    state_started = _utc(started_at.created_at if started_at else order.placed_at)
    remaining = (state_started + timedelta(seconds=STATUS_DURATIONS[order.status]) - current_time).total_seconds()
    return max(0, math.ceil(remaining / 60))


def advance_active_orders(session: Session, now: datetime | None = None) -> int:
    """Advance all active orders in the caller's transaction."""

    orders = session.scalars(
        select(Order)
        .where(Order.status.in_(ACTIVE_STATUSES))
        .with_for_update()
    ).all()
    for order in orders:
        advance_order(order, now=now)
    return len(orders)
