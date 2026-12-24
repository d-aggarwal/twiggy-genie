import json
import os
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from dotenv import load_dotenv
from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.orm import Session


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import create_database_engine
from app.models import Dish, Restaurant
from app.services.catalog import search_catalog
from app.services.eta import calculate_eta
from app.services.location import location_for_city
from app.services.safety import check_dish


load_dotenv()
DATA_DIR = Path(__file__).resolve().parents[1] / "data"
RESTAURANTS = json.loads((DATA_DIR / "restaurants.json").read_text(encoding="utf-8"))
DISHES = json.loads((DATA_DIR / "dishes.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 1, 1, 12, 0)


@pytest.fixture(scope="module")
def catalog_session():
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


def profile(city="Pune", diet="nonveg", allergens=None):
    lat, lng = location_for_city(city)
    return SimpleNamespace(
        city=city,
        diet=diet,
        allergens=allergens or [],
        lat=lat,
        lng=lng,
    )


def user(city="Pune", diet="nonveg", allergens=None):
    return SimpleNamespace(profile=profile(city, diet, allergens))


def search(session, **filters):
    return search_catalog(
        session,
        filters.pop("user", user()),
        now=NOW,
        include_closed=True,
        **filters,
    )


def returned_dishes(result):
    return [dish for restaurant in result["restaurants"] for dish in restaurant["dishes"]]


def test_city_restriction(catalog_session):
    result = search(catalog_session, user=user("Pune"))
    assert {restaurant["city"] for restaurant in result["restaurants"]} == {"Pune"}

    expected_ids = {r["id"] for r in RESTAURANTS if r["city"] == "Pune"}
    assert {restaurant["id"] for restaurant in result["restaurants"]} <= expected_ids


def test_cuisine_filter(catalog_session):
    result = search(catalog_session, cuisine="Chinese")
    assert all(restaurant["cuisine"] == "Chinese" for restaurant in result["restaurants"])


def test_maximum_dish_price(catalog_session):
    result = search(catalog_session, max_price=300)
    assert all(dish["price"] <= 300 for dish in returned_dishes(result))


def test_minimum_spice_level(catalog_session):
    result = search(catalog_session, min_spice=2)
    assert all(dish["spice_level"] >= 2 for dish in returned_dishes(result))


def test_minimum_rating(catalog_session):
    result = search(catalog_session, min_rating=4.5)
    assert all(restaurant["rating"] >= 4.5 for restaurant in result["restaurants"])


def test_text_search(catalog_session):
    result = search(catalog_session, user=user("Hyderabad"), text="Biryani")
    assert result["restaurants"]
    source_restaurants = {restaurant["id"]: restaurant for restaurant in RESTAURANTS}
    source_dishes = {
        restaurant_id: [dish for dish in DISHES if dish["restaurant_id"] == restaurant_id]
        for restaurant_id in source_restaurants
    }
    assert all(
        "biryani" in source_restaurants[restaurant["id"]]["name"].lower()
        or "biryani" in source_restaurants[restaurant["id"]]["description"].lower()
        or "biryani" in source_restaurants[restaurant["id"]]["cuisine"].lower()
        or any("biryani" in dish["name"].lower() for dish in source_dishes[restaurant["id"]])
        for restaurant in result["restaurants"]
    )


def test_maximum_eta(catalog_session):
    result = search(catalog_session, max_eta=25)
    assert all(dish["eta_minutes"] <= 25 for dish in returned_dishes(result))


def test_closed_restaurants_hidden_by_default(catalog_session):
    result = search_catalog(catalog_session, user("Pune"), now=NOW)
    assert all(restaurant["is_open"] for restaurant in result["restaurants"])


def test_closed_restaurants_can_be_included_explicitly(catalog_session):
    result = search_catalog(
        catalog_session,
        user("Pune"),
        cuisine="North Indian",
        now=NOW,
        include_closed=True,
    )
    expected_closed = {
        restaurant["id"]
        for restaurant in RESTAURANTS
        if restaurant["city"] == "Pune" and not restaurant["is_open"]
    }
    assert expected_closed <= {restaurant["id"] for restaurant in result["restaurants"]}


def test_restaurant_without_safe_dishes_is_excluded(catalog_session):
    result = search_catalog(
        catalog_session,
        user("Delhi", diet="jain"),
        now=NOW,
        include_closed=True,
    )
    assert "R003" not in {restaurant["id"] for restaurant in result["restaurants"]}


def test_at_most_three_dishes_per_restaurant(catalog_session):
    result = search(catalog_session)
    assert all(len(restaurant["dishes"]) <= 3 for restaurant in result["restaurants"])


def test_at_most_five_restaurants(catalog_session):
    result = search(catalog_session)
    assert len(result["restaurants"]) <= 5


def test_total_count_is_before_five_result_limit(catalog_session):
    result = search(catalog_session, user=user("Pune"))
    assert result["total_count"] >= len(result["restaurants"])
    assert result["total_count"] > 5


def test_sorting_rating_then_eta(catalog_session):
    result = search(catalog_session)
    keys = [(-float(r["rating"]), r["eta_minutes"]) for r in result["restaurants"]]
    assert keys == sorted(keys)


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
def test_all_diets_only_return_safe_dishes(catalog_session, diet):
    current_user = user("Pune", diet=diet, allergens=["peanut"])
    result = search_catalog(catalog_session, current_user, now=NOW, include_closed=True)
    restaurant_rows = {r["id"]: r for r in RESTAURANTS}
    dish_rows = {d["id"]: d for d in DISHES}
    for restaurant in result["restaurants"]:
        for returned in restaurant["dishes"]:
            source = dish_rows[returned["id"]]
            assert check_dish(source, diet, ["peanut"])["allowed"]
            assert source["restaurant_id"] == restaurant["id"]
            assert restaurant_rows[restaurant["id"]]["city"] == "Pune"


def test_filter_cases_exclude_unsafe_over_budget_and_eta_dishes(catalog_session):
    current_user = user("Pune", diet="veg", allergens=["peanut"])
    result = search_catalog(
        catalog_session,
        current_user,
        max_price=250,
        max_eta=25,
        now=NOW,
        include_closed=True,
    )
    source_dishes = {dish["id"]: dish for dish in DISHES}
    for returned in returned_dishes(result):
        source = source_dishes[returned["id"]]
        assert source["price"] <= 250
        assert returned["eta_minutes"] <= 25
        assert check_dish(source, "veg", ["peanut"])["allowed"]
