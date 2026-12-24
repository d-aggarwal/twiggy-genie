"""Database-backed restaurant and dish search."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.orm import Session

from app.models import Dish, Restaurant, User
from app.services.eta import calculate_eta, is_open
from app.services.safety import check_dish


def search_catalog(
    session: Session,
    user: User,
    *,
    cuisine: str | None = None,
    max_price: int | None = None,
    min_spice: int | None = None,
    min_rating: float | None = None,
    text: str | None = None,
    max_eta: int | None = None,
    include_closed: bool = False,
    now: datetime,
) -> dict[str, Any]:
    """Search SQL candidates, then apply safety, ETA, and hours in Python."""

    profile = user.profile
    if profile is None or not profile.city or profile.lat is None or profile.lng is None:
        return {"restaurants": [], "total_count": 0}

    conditions = [func.lower(Restaurant.city) == profile.city.lower()]
    if cuisine:
        conditions.append(func.lower(Restaurant.cuisine) == cuisine.strip().lower())
    if max_price is not None:
        conditions.append(Dish.price <= max_price)
    if min_spice is not None:
        conditions.append(Dish.spice_level >= min_spice)
    if min_rating is not None:
        conditions.append(Restaurant.rating >= min_rating)
    if text and text.strip():
        pattern = f"%{text.strip()}%"
        conditions.append(
            or_(
                Restaurant.name.ilike(pattern),
                Restaurant.description.ilike(pattern),
                Restaurant.cuisine.ilike(pattern),
                Dish.name.ilike(pattern),
            )
        )

    statement: Select[tuple[Restaurant, Dish]] = (
        select(Restaurant, Dish)
        .join(Dish, Dish.restaurant_id == Restaurant.id)
        .where(and_(*conditions))
    )
    candidates = session.execute(statement).all()
    grouped: dict[str, dict[str, Any]] = {}

    for restaurant, dish in candidates:
        safety = check_dish(dish, profile.diet, profile.allergens)
        if not safety["allowed"]:
            continue
        try:
            eta = calculate_eta(
                (float(restaurant.lat), float(restaurant.lng)),
                (float(profile.lat), float(profile.lng)),
                dish.prep_minutes,
            )
        except (TypeError, ValueError):
            continue
        if max_eta is not None and eta > max_eta:
            continue
        restaurant_open = is_open(restaurant, now)
        if not restaurant_open and not include_closed:
            continue

        result = grouped.setdefault(
            restaurant.id,
            {
                "id": restaurant.id,
                "name": restaurant.name,
                "city": restaurant.city,
                "cuisine": restaurant.cuisine,
                "rating": restaurant.rating,
                "is_open": restaurant_open,
                "dishes": [],
            },
        )
        result["dishes"].append(
            {
                "id": dish.id,
                "name": dish.name,
                "price": dish.price,
                "spice_level": dish.spice_level,
                "eta_minutes": eta,
            }
        )

    restaurants = list(grouped.values())
    for restaurant in restaurants:
        restaurant["dishes"].sort(key=lambda dish: (dish["eta_minutes"], dish["price"], dish["name"]))
        restaurant["dishes"] = restaurant["dishes"][:3]
        restaurant["eta_minutes"] = min(dish["eta_minutes"] for dish in restaurant["dishes"])
    restaurants.sort(
        key=lambda restaurant: (-float(restaurant["rating"]), restaurant["eta_minutes"])
    )
    return {"restaurants": restaurants[:5], "total_count": len(restaurants)}
