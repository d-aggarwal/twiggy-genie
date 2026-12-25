"""Focused tests for persisted order lifecycle behavior."""

from __future__ import annotations

import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from dotenv import load_dotenv
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import create_database_engine
from app.errors import AppError
from app.models import Order, OrderEvent, Profile, Restaurant, User
from app.services.orders import cancel_order, track_order
from app.services.simulator import advance_order


load_dotenv()
pytestmark = pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL is not configured")
NOW = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def lifecycle_context():
    engine = create_database_engine(os.environ["TEST_DATABASE_URL"])
    with engine.connect() as connection:
        if connection.execute(text("SELECT current_database()")).scalar_one() != "twiggy_test":
            engine.dispose()
            pytest.fail("Expected TEST_DATABASE_URL to point to twiggy_test")
    email = f"lifecycle-{uuid.uuid4().hex}@example.com"
    other_email = f"lifecycle-other-{uuid.uuid4().hex}@example.com"
    with Session(engine) as session:
        restaurant = session.scalar(select(Restaurant).where(Restaurant.is_open.is_(True)).order_by(Restaurant.id))
        if restaurant is None:
            pytest.skip("An open seeded restaurant is required")
        user = User(email=email, is_eval=True)
        user.profile = Profile(diet="nonveg", allergens=[], city=restaurant.city, delivery_address="1 Test Street", lat=restaurant.lat, lng=restaurant.lng, budget=500)
        other = User(email=other_email, is_eval=True)
        other.profile = Profile(diet="nonveg", allergens=[], city=restaurant.city, delivery_address="2 Test Street", lat=restaurant.lat, lng=restaurant.lng, budget=500)
        session.add_all([user, other])
        session.commit()
        try:
            yield session, engine, user, other, restaurant
        finally:
            session.rollback()
            users = session.scalars(select(User).where(User.email.in_([email, other_email]))).all()
            user_ids = [record.id for record in users]
            order_ids = select(Order.id).where(Order.user_id.in_(user_ids))
            session.execute(delete(OrderEvent).where(OrderEvent.order_id.in_(order_ids)))
            session.execute(delete(Order).where(Order.user_id.in_(user_ids)))
            session.execute(delete(Profile).where(Profile.user_id.in_(user_ids)))
            session.execute(delete(User).where(User.id.in_(user_ids)))
            session.commit()
    engine.dispose()


def _new_order(context, placed_at=NOW, *, status="PLACED"):
    session, _, user, _, restaurant = context
    order = Order(
        user_id=user.id,
        restaurant_id=restaurant.id,
        status=status,
        total_inr=100,
        address="1 Test Street",
        eta_minutes=10,
        placed_at=placed_at,
    )
    session.add(order)
    session.flush()
    return order


def _seed_events(order, statuses):
    for status, created_at in statuses:
        order.events.append(OrderEvent(status=status, created_at=created_at))


@pytest.mark.parametrize(
    ("elapsed", "expected"),
    [
        (60, "ACCEPTED"),
        (120, "PREPARING"),
        (240, "OUT_FOR_DELIVERY"),
        (360, "DELIVERED"),
    ],
)
def test_order_advances_at_persisted_boundaries(lifecycle_context, elapsed, expected):
    order = _new_order(lifecycle_context)
    advance_order(order, NOW + timedelta(seconds=elapsed))
    assert order.status == expected


def test_overdue_order_records_every_intermediate_event(lifecycle_context):
    order = _new_order(lifecycle_context)
    advance_order(order, NOW + timedelta(seconds=360))
    assert [event.status for event in sorted(order.events, key=lambda event: event.created_at)] == [
        "PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"
    ]


def test_repeated_calls_do_not_duplicate_events_or_move_backwards(lifecycle_context):
    order = _new_order(lifecycle_context)
    advance_order(order, NOW + timedelta(seconds=360))
    count = len(order.events)
    advance_order(order, NOW + timedelta(seconds=60))
    assert order.status == "DELIVERED"
    assert len(order.events) == count


def test_restart_catches_up_from_persisted_timestamps(lifecycle_context):
    session = lifecycle_context[0]
    order = _new_order(lifecycle_context)
    advance_order(order, NOW + timedelta(seconds=120))
    session.commit()
    session.expire_all()
    reloaded = session.get(Order, order.id)
    advance_order(reloaded, NOW + timedelta(seconds=240))
    assert reloaded.status == "OUT_FOR_DELIVERY"
    assert [event.status for event in sorted(reloaded.events, key=lambda event: event.created_at)] == [
        "PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY"
    ]


def test_cancellation_succeeds_while_placed(lifecycle_context):
    order = _new_order(lifecycle_context)
    result = cancel_order(lifecycle_context[0], lifecycle_context[2], str(order.id), now=NOW + timedelta(seconds=1))
    assert result["status"] == "CANCELLED"
    assert order.cancelled_at == NOW + timedelta(seconds=1)
    assert order.events[-1].status == "CANCELLED"


def test_cancellation_succeeds_while_accepted(lifecycle_context):
    order = _new_order(lifecycle_context, status="ACCEPTED")
    _seed_events(order, [("PLACED", NOW), ("ACCEPTED", NOW + timedelta(seconds=60))])
    lifecycle_context[0].flush()
    result = cancel_order(lifecycle_context[0], lifecycle_context[2], str(order.id), now=NOW + timedelta(seconds=61))
    assert result["status"] == "CANCELLED"


def test_cancellation_is_refused_while_preparing(lifecycle_context):
    order = _new_order(lifecycle_context, status="PREPARING")
    _seed_events(order, [("PLACED", NOW), ("ACCEPTED", NOW + timedelta(seconds=60)), ("PREPARING", NOW + timedelta(seconds=120))])
    lifecycle_context[0].flush()
    with pytest.raises(AppError) as error:
        cancel_order(lifecycle_context[0], lifecycle_context[2], str(order.id), now=NOW + timedelta(seconds=121))
    assert error.value.code == "ORDER_CANNOT_BE_CANCELLED"


def test_tracking_another_users_order_returns_not_found(lifecycle_context):
    order = _new_order(lifecycle_context)
    with pytest.raises(AppError) as error:
        track_order(lifecycle_context[0], lifecycle_context[3], str(order.id), now=NOW)
    assert error.value.code == "ORDER_NOT_FOUND"
