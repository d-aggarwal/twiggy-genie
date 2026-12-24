"""Canonical city locations calculated from the restaurant dataset."""

from __future__ import annotations

import json
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from app.schemas import SUPPORTED_CITIES


DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "restaurants.json"


@lru_cache(maxsize=1)
def city_locations() -> dict[str, tuple[Decimal, Decimal]]:
    with DATA_PATH.open("r", encoding="utf-8") as source:
        restaurants = json.load(source, parse_float=Decimal)

    totals: dict[str, list[Decimal | int]] = {}
    for restaurant in restaurants:
        city = restaurant["city"]
        if city not in totals:
            totals[city] = [Decimal(0), Decimal(0), 0]
        totals[city][0] += restaurant["lat"]
        totals[city][1] += restaurant["lng"]
        totals[city][2] += 1

    return {
        city: (values[0] / values[2], values[1] / values[2])
        for city, values in totals.items()
    }


def canonical_city(value: str) -> str:
    normalized = value.strip().casefold()
    canonical = SUPPORTED_CITIES.get(normalized)
    if canonical is None or canonical not in city_locations():
        raise ValueError("Invalid city.")
    return canonical


def location_for_city(city: str) -> tuple[Decimal, Decimal]:
    return city_locations()[canonical_city(city)]
