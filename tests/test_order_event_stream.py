"""Focused tests for the authenticated order event stream."""

from __future__ import annotations

import uuid
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import get_db
from app.main import app
from app.models import Base, Order, OrderEvent, Restaurant, User
from app.security import current_user
from app.routes import orders as orders_route


@pytest.fixture
def stream_context(monkeypatch):
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = session_factory()
    owner = User(email=f"owner-{uuid.uuid4().hex}@example.com", is_eval=True)
    other = User(email=f"other-{uuid.uuid4().hex}@example.com", is_eval=True)
    restaurant = Restaurant(
        id=f"test-{uuid.uuid4().hex[:10]}", name="Test Kitchen", city="Bengaluru",
        cuisine="vegetarian", description="Test restaurant", lat=12, lng=77,
        rating=4, open_hours="00:00-23:59", is_open=True, price_band=2,
    )
    session.add_all([owner, other, restaurant])
    session.flush()
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)

    def new_order(user, terminal):
        order = Order(
            user_id=user.id, restaurant_id=restaurant.id, status=terminal,
            total_inr=300, address="Test address", eta_minutes=30, placed_at=now,
        )
        order.events = [
            OrderEvent(status="PLACED", created_at=now, details={"source": "test"}),
            OrderEvent(status=terminal, created_at=now + timedelta(minutes=1), details={"source": "test"}),
        ]
        session.add(order)
        session.flush()
        return order

    delivered = new_order(owner, "DELIVERED")
    cancelled = new_order(owner, "CANCELLED")
    session.commit()

    def override_db():
        with session_factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[current_user] = lambda: owner
    monkeypatch.setattr(orders_route, "SessionLocal", session_factory)
    try:
        yield session_factory, owner, other, delivered, cancelled
    finally:
        app.dependency_overrides.clear()
        session.close()
        engine.dispose()


def _statuses(response):
    frames = [frame for frame in response.text.strip().split("\n\n") if frame]
    return [line.removeprefix("data: ") for frame in frames for line in frame.splitlines() if line.startswith("data:")]


def test_owner_receives_order_events_in_order_and_terminal_stream_closes(stream_context):
    _, _, _, order, _ = stream_context
    response = TestClient(app).get(f"/api/orders/{order.id}/events")

    payloads = _statuses(response)
    assert [payload["status"] for payload in map(json.loads, payloads)] == ["PLACED", "DELIVERED"]
    assert len({frame.split("id: ")[1].split("\n", 1)[0] for frame in response.text.strip().split("\n\n")}) == 2


def test_other_user_cannot_subscribe_to_order_events(stream_context):
    _, _, other, order, _ = stream_context
    app.dependency_overrides[current_user] = lambda: other

    response = TestClient(app).get(f"/api/orders/{order.id}/events")

    assert response.status_code == 404


@pytest.mark.parametrize("terminal", ["DELIVERED", "CANCELLED"])
def test_terminal_status_is_last_event_and_resume_cursor_avoids_duplicates(stream_context, terminal):
    session_factory, _, _, delivered, cancelled = stream_context
    order = delivered if terminal == "DELIVERED" else cancelled
    with session_factory() as session:
        events = session.query(OrderEvent).filter_by(order_id=order.id).order_by(OrderEvent.created_at).all()
    response = TestClient(app).get(
        f"/api/orders/{order.id}/events",
        headers={"Last-Event-ID": str(events[0].id)},
    )

    payloads = [json.loads(payload) for payload in _statuses(response)]
    assert [payload["status"] for payload in payloads] == [terminal]
    assert payloads[0]["order_id"] == str(order.id)
