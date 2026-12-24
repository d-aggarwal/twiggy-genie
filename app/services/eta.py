"""Pure ETA and restaurant opening-hours calculations."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from datetime import datetime, time
from numbers import Real
from typing import Any
from zoneinfo import ZoneInfo


EARTH_RADIUS_KM = 6_371.0
AVERAGE_SPEED_KMH = 20.0
IST = ZoneInfo("Asia/Kolkata")
_HOURS_PATTERN = re.compile(r"^\s*(\d{2}):(\d{2})-(\d{2}):(\d{2})\s*$")


def _coordinate(value: Any, *, latitude: bool) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError("Coordinates must be real numbers.")
    coordinate = float(value)
    limit = 90.0 if latitude else 180.0
    if not math.isfinite(coordinate) or not -limit <= coordinate <= limit:
        name = "latitude" if latitude else "longitude"
        raise ValueError(f"Invalid {name}.")
    return coordinate


def _position(value: Any) -> tuple[float, float]:
    if isinstance(value, Mapping):
        if "lat" not in value or "lng" not in value:
            raise ValueError("A position must contain lat and lng.")
        latitude, longitude = value["lat"], value["lng"]
    else:
        try:
            latitude, longitude = value
        except (TypeError, ValueError):
            raise ValueError("A position must contain latitude and longitude.") from None
    return (
        _coordinate(latitude, latitude=True),
        _coordinate(longitude, latitude=False),
    )


def haversine_distance(
    first: Any,
    second: Any,
    latitude2: Any | None = None,
    longitude2: Any | None = None,
) -> float:
    """Return straight-line distance in kilometres between two positions.

    Positions may be ``(latitude, longitude)`` pairs or mappings with ``lat``
    and ``lng`` keys. For compatibility, four scalar coordinates are also
    accepted as ``lat1, lng1, lat2, lng2``.
    """

    if latitude2 is None and longitude2 is None:
        lat1, lng1 = _position(first)
        lat2, lng2 = _position(second)
    elif latitude2 is not None and longitude2 is not None:
        lat1 = _coordinate(first, latitude=True)
        lng1 = _coordinate(second, latitude=False)
        lat2 = _coordinate(latitude2, latitude=True)
        lng2 = _coordinate(longitude2, latitude=False)
    else:
        raise ValueError("Provide either two positions or four coordinates.")

    latitude_delta = math.radians(lat2 - lat1)
    longitude_delta = math.radians(lng2 - lng1)
    haversine = (
        math.sin(latitude_delta / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(longitude_delta / 2) ** 2
    )
    return EARTH_RADIUS_KM * 2 * math.asin(math.sqrt(haversine))


def calculate_eta(
    restaurant_position: Any,
    user_position: Any,
    prep_minutes: Any,
) -> int:
    """Return preparation plus 20-km/h travel time, rounded up to minutes."""

    if isinstance(prep_minutes, bool) or not isinstance(prep_minutes, Real):
        raise ValueError("Preparation time must be a real number.")
    if not math.isfinite(float(prep_minutes)) or prep_minutes < 0:
        raise ValueError("Preparation time cannot be negative.")
    distance_km = haversine_distance(restaurant_position, user_position)
    travel_minutes = distance_km / AVERAGE_SPEED_KMH * 60
    return math.ceil(float(prep_minutes) + travel_minutes)


def _restaurant_field(restaurant: Any, field: str, default: Any = None) -> Any:
    if isinstance(restaurant, Mapping):
        return restaurant.get(field, default)
    return getattr(restaurant, field, default)


def _parse_hours(value: Any) -> tuple[time, time] | None:
    if not isinstance(value, str):
        return None
    match = _HOURS_PATTERN.fullmatch(value)
    if match is None:
        return None
    start_hour, start_minute, end_hour, end_minute = (
        int(component) for component in match.groups()
    )
    if start_hour > 23 or end_hour > 23 or start_minute > 59 or end_minute > 59:
        return None
    start = time(start_hour, start_minute)
    end = time(end_hour, end_minute)
    if start == end:
        return None
    return start, end


def is_open(restaurant: Any, now: datetime) -> bool:
    """Return whether a restaurant is open at ``now``.

    Naive datetimes are interpreted as Asia/Kolkata local time. Aware
    datetimes are converted to Asia/Kolkata before comparison. The supplied
    ``restaurant.is_open`` flag is authoritative; malformed or missing data
    safely returns ``False``. Opening is inclusive and closing is exclusive.
    """

    if not isinstance(now, datetime) or _restaurant_field(restaurant, "is_open") is not True:
        return False
    hours = _parse_hours(_restaurant_field(restaurant, "open_hours"))
    if hours is None:
        return False
    local_now = (
        now.replace(tzinfo=IST) if now.tzinfo is None else now.astimezone(IST)
    )
    current = local_now.timetz().replace(tzinfo=None)
    opening, closing = hours
    if opening < closing:
        return opening <= current < closing
    return current >= opening or current < closing
