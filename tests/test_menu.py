import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.orm import Session


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import create_database_engine, get_db
from app.errors import AppError
from app.main import app
from app.models import Dish, Restaurant
from app.security import current_user
from app.services.catalog import get_menu
from app.services.location import location_for_city
from app.services.safety import check_dish


load_dotenv()
DATA_DIR = Path(__file__).resolve().parents[1] / "data"
RESTAURANTS = json.loads((DATA_DIR / "restaurants.json").read_text(encoding="utf-8"))
DISHES = json.loads((DATA_DIR / "dishes.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def menu_session():
    database_url = os.environ.get("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("TEST_DATABASE_URL is not configured")
    engine = create_database_engine(database_url)
    seeded_here = False
    with engine.connect() as connection:
        if connection.execute(text("SELECT current_database()")).scalar_one() != "twiggy_test":
            engine.dispose()
            pytest.fail("Expected TEST_DATABASE_URL to point to twiggy_test")
    try:
        with Session(engine) as session:
            restaurant_count = session.scalar(select(func.count()).select_from(Restaurant))
            dish_count = session.scalar(select(func.count()).select_from(Dish))
            if not restaurant_count and not dish_count:
                session.execute(insert(Restaurant), RESTAURANTS)
                session.execute(insert(Dish), DISHES)
                session.commit()
                seeded_here = True
            elif restaurant_count != len(RESTAURANTS) or dish_count != len(DISHES):
                pytest.skip("Test database does not contain the complete catalog dataset")
            yield session
    finally:
        if seeded_here:
            with Session(engine) as session:
                session.execute(delete(Dish))
                session.execute(delete(Restaurant))
                session.commit()
        engine.dispose()


def make_user(city="Pune", diet="veg", allergens=None):
    lat, lng = location_for_city(city)
    return SimpleNamespace(
        profile=SimpleNamespace(
            city=city,
            diet=diet,
            allergens=allergens or [],
            lat=lat,
            lng=lng,
        )
    )


def source_dishes(restaurant_id):
    return [dish for dish in DISHES if dish["restaurant_id"] == restaurant_id]


def test_veg_user_sees_only_safe_dishes(menu_session):
    current = make_user(diet="veg")
    result = get_menu(menu_session, "R001", current)
    expected = [
        dish["id"]
        for dish in source_dishes("R001")
        if check_dish(dish, "veg", []) ["allowed"]
    ]
    assert [dish["id"] for dish in result["dishes"]] == expected


def test_nonveg_user_sees_additional_eligible_dishes(menu_session):
    veg = get_menu(menu_session, "R001", make_user(diet="veg"))
    nonveg = get_menu(menu_session, "R001", make_user(diet="nonveg"))
    assert len(nonveg["dishes"]) > len(veg["dishes"])


def test_allergen_restricted_dishes_are_hidden(menu_session):
    result = get_menu(menu_session, "R001", make_user(diet="veg", allergens=["dairy"]))
    expected = [
        dish["id"]
        for dish in source_dishes("R001")
        if check_dish(dish, "veg", ["dairy"])["allowed"]
    ]
    assert [dish["id"] for dish in result["dishes"]] == expected


def test_hidden_count_counts_every_rejected_dish(menu_session):
    result = get_menu(menu_session, "R001", make_user(diet="jain"))
    expected_hidden = sum(
        not check_dish(dish, "jain", [])["allowed"] for dish in source_dishes("R001")
    )
    assert result["hidden_count"] == expected_hidden
    assert len(result["dishes"]) + result["hidden_count"] == len(source_dishes("R001"))


def test_unknown_restaurant_returns_404(menu_session):
    with pytest.raises(AppError) as error:
        get_menu(menu_session, "R999", make_user())
    assert error.value.status_code == 404


def test_menu_does_not_include_descriptions(menu_session):
    result = get_menu(menu_session, "R001", make_user(diet="nonveg"))
    assert all("description" not in dish for dish in result["dishes"])


def test_empty_safe_menu_has_correct_hidden_count(menu_session):
    result = get_menu(menu_session, "R003", make_user(city="Delhi", diet="jain"))
    assert result["dishes"] == []
    assert result["hidden_count"] == len(source_dishes("R003"))


def test_menu_endpoint_requires_authentication(menu_session):
    with TestClient(app) as client:
        response = client.get("/api/restaurants/R001/menu")
    assert response.status_code == 401


def test_menu_endpoint_returns_safe_menu(menu_session):
    current = make_user(diet="veg")

    def override_user():
        return current

    def override_db():
        yield menu_session

    app.dependency_overrides[current_user] = override_user
    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            response = client.get("/api/restaurants/R001/menu")
        assert response.status_code == 200
        payload = response.json()
        assert payload["restaurant_id"] == "R001"
        assert payload["restaurant_name"] == "Chaat Hub 1"
        assert all("description" not in dish for dish in payload["dishes"])
    finally:
        app.dependency_overrides.pop(current_user, None)
        app.dependency_overrides.pop(get_db, None)
