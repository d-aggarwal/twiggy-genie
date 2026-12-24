"""Validate and seed the Twiggy Genie restaurant and dish dataset."""

from __future__ import annotations

import json
import os
import re
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from pydantic import ValidationError
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DATA_DIR = ROOT / "data"
RESTAURANTS_PATH = DATA_DIR / "restaurants.json"
DISHES_PATH = DATA_DIR / "dishes.json"

RESTAURANT_FIELDS = {
    "id",
    "name",
    "city",
    "cuisine",
    "description",
    "lat",
    "lng",
    "rating",
    "open_hours",
    "is_open",
    "price_band",
}
DISH_FIELDS = {
    "id",
    "restaurant_id",
    "name",
    "veg_type",
    "jain_friendly",
    "spice_level",
    "allergens",
    "price",
    "prep_minutes",
    "rating",
}
ALLOWED_CITIES = {"Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"}
ALLOWED_CUISINES = {
    "Biryani",
    "Chinese",
    "Desserts",
    "Healthy",
    "North Indian",
    "Seafood",
    "South Indian",
    "Street Food",
}
ALLOWED_OPEN_HOURS = {"10:00-23:00", "18:00-02:00"}
ALLOWED_PRICE_BANDS = {1, 2, 3}
ALLOWED_VEG_TYPES = {"veg", "egg", "nonveg"}
ALLOWED_ALLERGENS = {
    "dairy",
    "egg",
    "gluten",
    "peanut",
    "shellfish",
    "soy",
    "tree_nut",
}
ID_PATTERN = re.compile(r"^[A-Za-z0-9]+$")


class DatasetError(ValueError):
    """A user-actionable dataset validation error."""


def _with_psycopg_driver(database_url: str) -> str:
    """Use the psycopg 3 driver, matching the application's database helper."""

    if database_url.startswith("postgresql+psycopg2://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgresql+psycopg2://")
    if database_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgresql://")
    if database_url.startswith("postgres://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgres://")
    return database_url


def _fail(kind: str, index: int, message: str) -> DatasetError:
    return DatasetError(f"{kind} record {index + 1}: {message}")


def _read_json(path: Path) -> list[dict[str, Any]]:
    try:
        with path.open("r", encoding="utf-8") as source:
            value = json.load(source, parse_float=Decimal)
    except (OSError, json.JSONDecodeError) as exc:
        raise DatasetError(f"Could not read {path.name}: {exc}") from None
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise DatasetError(f"{path.name} must contain a JSON array of objects.")
    return value


def _required_string(record: dict[str, Any], field: str, kind: str, index: int, max_length: int) -> str:
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        raise _fail(kind, index, f"{field} must be a non-empty string")
    if len(value) > max_length:
        raise _fail(kind, index, f"{field} exceeds the model length limit of {max_length}")
    return value


def _decimal(record: dict[str, Any], field: str, kind: str, index: int, scale: int) -> Decimal:
    value = record.get(field)
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise _fail(kind, index, f"{field} must be a JSON number")
    value = Decimal(value)
    if not value.is_finite() or value.as_tuple().exponent < -scale:
        raise _fail(kind, index, f"{field} has more than {scale} decimal places")
    return value


def _integer(record: dict[str, Any], field: str, kind: str, index: int) -> int:
    value = record.get(field)
    if isinstance(value, bool) or not isinstance(value, int):
        raise _fail(kind, index, f"{field} must be an integer")
    return value


def _check_fields(record: dict[str, Any], expected: set[str], kind: str, index: int) -> None:
    missing = sorted(expected - record.keys())
    extra = sorted(record.keys() - expected)
    if missing:
        raise _fail(kind, index, f"missing required field(s): {', '.join(missing)}")
    if extra:
        raise _fail(kind, index, f"unknown field(s): {', '.join(extra)}")


def _validate_restaurants(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(records) != 120:
        raise DatasetError(f"Expected exactly 120 restaurants, found {len(records)}.")

    validated: list[dict[str, Any]] = []
    ids: set[str] = set()
    for index, record in enumerate(records):
        kind = "Restaurant"
        _check_fields(record, RESTAURANT_FIELDS, kind, index)
        restaurant_id = _required_string(record, "id", kind, index, 16)
        if not ID_PATTERN.fullmatch(restaurant_id):
            raise _fail(kind, index, "id must contain only letters and digits")
        if restaurant_id in ids:
            raise _fail(kind, index, f"duplicate id {restaurant_id}")
        ids.add(restaurant_id)

        name = _required_string(record, "name", kind, index, 255)
        city = _required_string(record, "city", kind, index, 64)
        cuisine = _required_string(record, "cuisine", kind, index, 64)
        description = _required_string(record, "description", kind, index, 2**31 - 1)
        open_hours = _required_string(record, "open_hours", kind, index, 32)
        if city not in ALLOWED_CITIES:
            raise _fail(kind, index, f"unknown city {city!r}")
        if cuisine not in ALLOWED_CUISINES:
            raise _fail(kind, index, f"unknown cuisine {cuisine!r}")
        if open_hours not in ALLOWED_OPEN_HOURS:
            raise _fail(kind, index, f"invalid open_hours {open_hours!r}")

        lat = _decimal(record, "lat", kind, index, 6)
        lng = _decimal(record, "lng", kind, index, 6)
        rating = _decimal(record, "rating", kind, index, 1)
        if not -90 <= lat <= 90 or not -180 <= lng <= 180:
            raise _fail(kind, index, "coordinates are outside valid latitude/longitude ranges")
        if not Decimal("12.9004") <= lat <= Decimal("28.68876") or not Decimal("72.80325") <= lng <= Decimal("80.34771"):
            raise _fail(kind, index, "coordinates are outside the inspected dataset range")
        if not Decimal("3.2") <= rating <= Decimal("4.8"):
            raise _fail(kind, index, "restaurant rating is outside the inspected dataset range 3.2-4.8")
        is_open = record["is_open"]
        if not isinstance(is_open, bool):
            raise _fail(kind, index, "is_open must be boolean")
        price_band = _integer(record, "price_band", kind, index)
        if price_band not in ALLOWED_PRICE_BANDS:
            raise _fail(kind, index, f"price_band must be one of {sorted(ALLOWED_PRICE_BANDS)}")

        validated.append({
            "id": restaurant_id,
            "name": name,
            "city": city,
            "cuisine": cuisine,
            "description": description,
            "lat": lat,
            "lng": lng,
            "rating": rating,
            "open_hours": open_hours,
            "is_open": is_open,
            "price_band": price_band,
        })
    return validated


def _validate_allergens(value: Any, kind: str, index: int) -> list[str]:
    if not isinstance(value, list):
        raise _fail(kind, index, "allergens must be an array")
    normalized: list[str] = []
    for allergen in value:
        if not isinstance(allergen, str) or not allergen.strip():
            raise _fail(kind, index, "allergens must contain non-empty strings")
        canonical = allergen.strip().lower()
        if canonical not in ALLOWED_ALLERGENS:
            raise _fail(kind, index, f"unknown allergen {allergen!r}")
        if canonical in normalized:
            raise _fail(kind, index, f"duplicate allergen {canonical!r}")
        normalized.append(canonical)
    return normalized


def _validate_dishes(records: list[dict[str, Any]], restaurant_ids: set[str]) -> list[dict[str, Any]]:
    if len(records) != 3000:
        raise DatasetError(f"Expected exactly 3,000 dishes, found {len(records)}.")

    validated: list[dict[str, Any]] = []
    ids: set[str] = set()
    for index, record in enumerate(records):
        kind = "Dish"
        _check_fields(record, DISH_FIELDS, kind, index)
        dish_id = _required_string(record, "id", kind, index, 16)
        if not ID_PATTERN.fullmatch(dish_id):
            raise _fail(kind, index, "id must contain only letters and digits")
        if dish_id in ids:
            raise _fail(kind, index, f"duplicate id {dish_id}")
        ids.add(dish_id)

        restaurant_id = _required_string(record, "restaurant_id", kind, index, 16)
        if restaurant_id not in restaurant_ids:
            raise _fail(kind, index, f"restaurant_id {restaurant_id!r} does not exist")
        name = _required_string(record, "name", kind, index, 255)
        veg_type = _required_string(record, "veg_type", kind, index, 16)
        if veg_type not in ALLOWED_VEG_TYPES:
            raise _fail(kind, index, f"invalid veg_type {veg_type!r}")
        jain_friendly = record["jain_friendly"]
        if not isinstance(jain_friendly, bool):
            raise _fail(kind, index, "jain_friendly must be boolean")
        spice_level = _integer(record, "spice_level", kind, index)
        if not 0 <= spice_level <= 5:
            raise _fail(kind, index, "spice_level must be between 0 and 5")
        allergens = _validate_allergens(record["allergens"], kind, index)

        price = record["price"]
        if isinstance(price, bool) or not isinstance(price, int) or isinstance(price, Decimal):
            raise _fail(kind, index, "price must be a whole-rupee integer; decimal prices are not allowed")
        if price <= 0:
            raise _fail(kind, index, "price must be greater than 0")
        if not 92 <= price <= 706:
            raise _fail(kind, index, "price is outside the inspected dataset range 92-706")
        prep_minutes = _integer(record, "prep_minutes", kind, index)
        if prep_minutes <= 0:
            raise _fail(kind, index, "prep_minutes must be greater than 0")
        if not 10 <= prep_minutes <= 30:
            raise _fail(kind, index, "prep_minutes is outside the inspected dataset range 10-30")
        rating = _decimal(record, "rating", kind, index, 1)
        if not Decimal("3.0") <= rating <= Decimal("4.9"):
            raise _fail(kind, index, "dish rating is outside the inspected dataset range 3.0-4.9")

        validated.append({
            "id": dish_id,
            "restaurant_id": restaurant_id,
            "name": name,
            "veg_type": veg_type,
            "jain_friendly": jain_friendly,
            "spice_level": spice_level,
            "allergens": allergens,
            "price": price,
            "prep_minutes": prep_minutes,
            "rating": rating,
        })
    return validated


def _upsert(session: Any, model: Any, rows: list[dict[str, Any]]) -> None:
    statement = pg_insert(model.__table__).values(rows)
    update_values = {column.name: statement.excluded[column.name] for column in model.__table__.columns if not column.primary_key}
    session.execute(statement.on_conflict_do_update(index_elements=[model.__table__.primary_key.columns[0]], set_=update_values))


def main() -> int:
    """Validate all input before opening the development database transaction."""
    load_dotenv(ROOT / ".env")
    try:
        restaurants = _validate_restaurants(_read_json(RESTAURANTS_PATH))
        dishes = _validate_dishes(_read_json(DISHES_PATH), {row["id"] for row in restaurants})

        from app.models import Dish, Restaurant

        database_url = os.environ.get("DATABASE_URL") or os.environ.get("database_url")
        if not database_url:
            raise RuntimeError("DATABASE_URL is required for the development database.")
        engine = create_engine(
            _with_psycopg_driver(database_url),
            pool_pre_ping=True,
            hide_parameters=True,
        )
        try:
            SessionLocal = sessionmaker(
                bind=engine,
                autoflush=False,
                autocommit=False,
                expire_on_commit=False,
            )
            with SessionLocal.begin() as session:
                _upsert(session, Restaurant, restaurants)
                _upsert(session, Dish, dishes)
        finally:
            engine.dispose()
    except DatasetError as exc:
        print(f"Seed validation failed: {exc}", file=sys.stderr)
        return 1
    except (RuntimeError, ValidationError, SQLAlchemyError):
        print("Seed import failed; the transaction was rolled back.", file=sys.stderr)
        return 1

    print(f"Seeded {len(restaurants)} restaurants and {len(dishes)} dishes in the development database.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
