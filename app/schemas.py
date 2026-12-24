"""Reusable API validation types."""

from __future__ import annotations

from typing import Literal


Diet = Literal["veg", "jain", "eggetarian", "nonveg"]

SUPPORTED_CITIES = {
    "bengaluru": "Bengaluru",
    "mumbai": "Mumbai",
    "delhi": "Delhi",
    "hyderabad": "Hyderabad",
    "chennai": "Chennai",
    "pune": "Pune",
}

SUPPORTED_ALLERGENS = {
    "dairy",
    "egg",
    "gluten",
    "peanut",
    "peanuts",
    "shellfish",
    "soy",
    "tree_nut",
}
