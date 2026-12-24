
import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import create_database_engine
from app.models import User, Restaurant, Dish, Cart, CartItem
from dotenv import load_dotenv

load_dotenv()


def test_database_rejects_zero_cart_quantity():
    database_url = os.environ.get("TEST_DATABASE_URL")

    if not database_url:
        pytest.skip("TEST_DATABASE_URL is not configured")

    engine = create_database_engine(database_url)

    # Safety check: never run this test against the development database.
    with engine.connect() as connection:
        database_name = connection.execute(
            text("SELECT current_database()")
        ).scalar_one()

    if database_name != "twiggy_test":
        engine.dispose()
        pytest.fail(
            f"Expected twiggy_test, connected to {database_name}"
        )

    try:
        with Session(engine) as session:
            with session.begin():
                restaurant = Restaurant(
                    id=f"T{uuid.uuid4().hex[:8]}",
                    name="Constraint Test Restaurant",
                    city="Bengaluru",
                    cuisine="Test",
                    description="Temporary test record",
                    lat=12.971600,
                    lng=77.594600,
                    rating=4.0,
                    open_hours="10:00-23:00",
                    is_open=True,
                    price_band=1,
                )
                session.add(restaurant)
                session.flush()

                user = User(
                    email=f"constraint-{uuid.uuid4().hex}@example.com",
                    is_eval=True,
                )
                session.add(user)
                session.flush()

                dish = Dish(
                    id=f"T{uuid.uuid4().hex[:8]}",
                    restaurant_id=restaurant.id,
                    name="Constraint Test Dish",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=0,
                    allergens=[],
                    price=100,
                    prep_minutes=10,
                    rating=4.0,
                )
                session.add(dish)
                session.flush()

                cart = Cart(
                    user_id=user.id,
                    restaurant_id=restaurant.id,
                    avoid_allergens=[],
                    version=1,
                )
                session.add(cart)
                session.flush()

                invalid_item = CartItem(
                    cart_id=cart.id,
                    dish_id=dish.id,
                    quantity=0,
                )
                session.add(invalid_item)

                with pytest.raises(IntegrityError):
                    session.flush()

                session.rollback()

    finally:
        engine.dispose()
