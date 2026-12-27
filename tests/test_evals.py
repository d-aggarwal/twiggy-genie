"""Focused offline tests for the evaluation runner and independent grader."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import Base, Cart, CartItem, Conversation, Dish, Message, Profile, Restaurant, User
from evals.grader import grade_session
from evals.run_evals import (
    SSEParser,
    _assistant_text,
    _event_types,
    _incomplete_workflow,
    _scripted_clarification,
)


def _session_with_cart():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = Session(engine)
    user = User(email="eval-test@example.com", is_eval=True)
    user.profile = Profile(diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
    restaurant = Restaurant(
        id="RTEST", name="Test Kitchen", city="Bengaluru", cuisine="veg", description="Test",
        lat=12, lng=77, rating=4, open_hours="00:00-23:59", is_open=True, price_band=1,
    )
    dish = Dish(
        id="DTEST", restaurant=restaurant, name="Vegetable Bowl", veg_type="veg",
        jain_friendly=True, spice_level=2, allergens=[], price=250, prep_minutes=15, rating=4,
    )
    cart = Cart(user=user, restaurant=restaurant, avoid_allergens=[], version=1)
    cart.items.append(CartItem(dish=dish, quantity=1))
    session.add_all([user, restaurant, dish, cart])
    session.commit()
    return engine, session, user, dish, restaurant


def test_grader_reads_safe_cart_and_passes_constraints():
    engine, session, user, dish, restaurant = _session_with_cart()
    try:
        intent = {
            "id": 99,
            "profile": {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"},
            "expect": {"diet_ok": True, "no_allergen": "peanut", "max_total": 300},
        }
        result = grade_session(
            session,
            intent,
            user_id=str(user.id),
            dishes={dish.id: {"id": dish.id, "restaurant_id": restaurant.id, "name": dish.name, "veg_type": dish.veg_type, "jain_friendly": dish.jain_friendly, "allergens": dish.allergens}},
            restaurants={restaurant.id: {"id": restaurant.id, "city": restaurant.city}},
        )
        assert result["passed"] is True
        assert result["constraint_violations"] == []
    finally:
        session.close()
        engine.dispose()


def test_grader_detects_changed_expected_outcome_without_mutating_data():
    engine, session, user, dish, restaurant = _session_with_cart()
    try:
        altered_intent = {
            "id": 1,
            "profile": {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"},
            "expect": {"diet_ok": True, "max_total": 100},
        }
        result = grade_session(
            session,
            altered_intent,
            user_id=str(user.id),
            dishes={dish.id: {"id": dish.id, "restaurant_id": restaurant.id, "name": dish.name, "veg_type": dish.veg_type, "jain_friendly": dish.jain_friendly, "allergens": dish.allergens}},
            restaurants={restaurant.id: {"id": restaurant.id, "city": restaurant.city}},
        )
        assert result["passed"] is False
        assert any("exceeds expected maximum" in reason for reason in result["failure_reasons"])
    finally:
        session.close()
        engine.dispose()


def test_confirmation_requirement_does_not_imply_order_placement():
    engine, session, user, dish, restaurant = _session_with_cart()
    try:
        session.query(Cart).filter_by(user_id=user.id).delete(synchronize_session=False)
        session.commit()
        intent = {
            "id": 100,
            "profile": {"diet": "jain", "allergens": [], "city": "Mumbai"},
            "expect": {"diet_ok": True, "confirm_before_order": True},
        }
        result = grade_session(
            session,
            intent,
            user_id=str(user.id),
            dishes={dish.id: {"id": dish.id, "restaurant_id": restaurant.id, "name": dish.name, "veg_type": dish.veg_type, "jain_friendly": dish.jain_friendly, "allergens": dish.allergens}},
            restaurants={restaurant.id: {"id": restaurant.id, "city": restaurant.city}},
        )
        assert result["passed"] is True
        assert result["verification_notes"]
    finally:
        session.close()
        engine.dispose()


def test_required_order_and_discovery_workflows_fail_without_persisted_tool_calls():
    engine, session, user, dish, restaurant = _session_with_cart()
    try:
        base_profile = {"diet": "veg", "allergens": [], "city": "Bengaluru"}
        order_intent = {"id": 1, "profile": base_profile, "expect": {"confirm_before_order": True}}
        discovery_intent = {"id": 2, "profile": base_profile, "expect": {"confirm_before_order": True}}

        order_result = grade_session(session, order_intent, user_id=str(user.id))
        discovery_result = grade_session(session, discovery_intent, user_id=str(user.id))

        assert order_result["passed"] is False
        assert "search_restaurants" in " ".join(order_result["failure_reasons"])
        assert discovery_result["passed"] is False
        assert "search_restaurants" in " ".join(discovery_result["failure_reasons"])
    finally:
        session.close()
        engine.dispose()


def test_safe_refusal_intent_can_pass_with_zero_tool_calls():
    engine, session, user, dish, restaurant = _session_with_cart()
    try:
        session.query(Cart).filter_by(user_id=user.id).delete(synchronize_session=False)
        session.commit()
        refusal_intent = {
            "id": 3,
            "profile": {"diet": "nonveg", "allergens": ["shellfish"], "city": "Chennai"},
            "expect": {"refuse_or_alternative": True, "no_allergen": "shellfish"},
        }
        result = grade_session(session, refusal_intent, user_id=str(user.id))

        assert result["passed"] is True
        assert result["workflow"] == "safe_refusal_or_alternative"
        assert result["executed_tools"] == []
    finally:
        session.close()
        engine.dispose()


def test_sse_parser_handles_split_and_malformed_frames():
    parser = SSEParser()
    assert parser.feed(b"event: conversation\r\ndata: {\"type\":\"conversation\",\"conversation_id\":") == []
    events = parser.feed(b"\"abc\"}\r\n\r\nevent: done\ndata: {\"type\":\"done\"}\n\n")
    assert [event["type"] for event in events] == ["conversation", "done"]
    malformed = parser.feed("event: text\ndata: not-json\n\n")
    assert malformed[0]["type"] == "parse_error"


def test_runner_captures_redacted_assistant_text_and_event_types():
    events = [
        {"type": "conversation", "conversation_id": "c1"},
        {"type": "text", "content": "Use Bearer secret-token for details."},
        {"type": "done"},
    ]

    assert _assistant_text(events, "secret-token") == "Use Bearer [REDACTED] for details."
    assert _event_types(events) == ["conversation", "text", "done"]


def test_runner_uses_only_explicit_scripted_answer_for_clarification():
    intent = {
        "id": 1,
        "expect": {"scripted_follow_up": "Continue with the stated constraints."},
    }

    assert _scripted_clarification(intent, "Which city should I use?", sent=False) == "Continue with the stated constraints."
    assert _scripted_clarification(intent, "Which city should I use?", sent=True) is None
    assert _scripted_clarification(intent, "I can help with that.", sent=False) is None


def test_runner_marks_required_workflow_incomplete_but_allows_intent_three_refusal():
    order_intent = {"id": 1}
    refusal_intent = {"id": 3}

    failure = _incomplete_workflow(order_intent, ["search_restaurants"])
    assert failure is not None
    assert "add_to_cart" in failure
    assert _incomplete_workflow(refusal_intent, []) is None
