import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.eta import calculate_eta, haversine_distance, is_open


def restaurant(hours="10:00-23:00", available=True):
    return {"open_hours": hours, "is_open": available}


def test_identical_coordinates_have_zero_distance():
    assert haversine_distance((18.52, 73.85), (18.52, 73.85)) == 0.0


def test_known_one_degree_equator_distance():
    assert haversine_distance((0, 0), (0, 1)) == pytest.approx(111.1949, rel=1e-5)


def test_eta_adds_preparation_and_travel_time():
    eta = calculate_eta((0, 0), (0, 1), 10)
    assert eta == math.ceil(10 + 111.19492664455873 / 20 * 60)


def test_eta_rounds_up():
    assert calculate_eta((0, 0), (0, 0.01), 1) == 5


@pytest.mark.parametrize(
    "position",
    [((91, 0), (0, 0)), ((0, 181), (0, 0)), ((0, 0), (-91, 0))],
)
def test_invalid_coordinates_are_rejected(position):
    with pytest.raises(ValueError):
        haversine_distance(*position)


def test_negative_preparation_time_is_rejected():
    with pytest.raises(ValueError):
        calculate_eta((0, 0), (0, 0), -1)


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (datetime(2026, 1, 1, 9, 59), False),
        (datetime(2026, 1, 1, 10, 0), True),
        (datetime(2026, 1, 1, 23, 0), False),
    ],
)
def test_normal_opening_hours(now, expected):
    assert is_open(restaurant(), now) is expected


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (datetime(2026, 1, 1, 23, 30), True),
        (datetime(2026, 1, 2, 0, 30), True),
        (datetime(2026, 1, 2, 2, 0), False),
    ],
)
def test_overnight_opening_hours(now, expected):
    assert is_open(restaurant("18:00-02:00"), now) is expected


def test_closed_availability_flag_overrides_hours():
    assert is_open(restaurant(available=False), datetime(2026, 1, 1, 12, 0)) is False


def test_naive_datetime_is_interpreted_as_ist():
    assert is_open(restaurant(), datetime(2026, 1, 1, 10, 0)) is True


def test_aware_datetime_is_converted_to_ist():
    utc_midnight = datetime(2026, 1, 1, 4, 30, tzinfo=timezone.utc)
    assert is_open(restaurant(), utc_midnight) is True


@pytest.mark.parametrize("hours", [None, "", "10:00", "25:00-26:00", "10:00-10:00"])
def test_missing_or_malformed_hours_are_closed(hours):
    assert is_open(restaurant(hours), datetime(2026, 1, 1, 12, 0)) is False
