from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

import app.mcp_server as mcp_server
from app.models import Base, CartItem, Dish, Profile, Restaurant, User


def test_add_to_cart_with_allergen_override_preserves_profile_owner(monkeypatch):
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = Session(engine)
    try:
        restaurant = Restaurant(
            id="restaurant-1",
            name="Test Kitchen",
            city="Bengaluru",
            cuisine="Indian",
            description="Test restaurant",
            lat=12.9716,
            lng=77.5946,
            rating=4.5,
            open_hours="00:00-23:59",
            is_open=True,
            price_band=2,
        )
        dish = Dish(
            id="dish-1",
            restaurant=restaurant,
            name="Paneer Chilli",
            veg_type="veg",
            jain_friendly=False,
            spice_level=3,
            allergens=[],
            price=300,
            prep_minutes=10,
            rating=4.2,
        )
        user = User(email="mcp-cart-test@example.com", is_eval=True)
        user.profile = Profile(
            diet="veg",
            allergens=[],
            city="Bengaluru",
            delivery_address="Test address",
            lat=12.9716,
            lng=77.5946,
            budget=500,
        )
        session.add_all([restaurant, dish, user])
        session.commit()
        profile_user_id = user.profile.user_id

        @contextmanager
        def session_scope_override():
            yield session

        monkeypatch.setattr(mcp_server, "session_scope", session_scope_override)
        monkeypatch.setattr(mcp_server, "get_access_token", lambda: SimpleNamespace(token="test-token"))
        monkeypatch.setattr(mcp_server, "user_from_token", lambda _session, _token: user)

        server = mcp_server.create_mcp_server()
        add_to_cart = server._tool_manager._tools["add_to_cart"].fn
        result = add_to_cart(
            dish_id=dish.id,
            quantity=1,
            avoid_allergens=[],
        )
        session.commit()

        profile = session.scalar(select(Profile).where(Profile.id == user.profile.id))
        item = session.scalar(select(CartItem).where(CartItem.dish_id == dish.id))
        assert result.lines[0].dish_id == dish.id
        assert profile is not None
        assert profile.user_id == profile_user_id
        assert item is not None
        assert item.quantity == 1
    finally:
        session.close()
        engine.dispose()
