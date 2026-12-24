"""Pure dietary and allergen safety checks for dishes."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any


DIETS = {"veg", "jain", "eggetarian", "nonveg"}
VEG_TYPES = {"veg", "egg", "nonveg"}

_ALLERGEN_SYNONYMS: dict[str, set[str]] = {
    "milk": {"dairy"},
    "milks": {"dairy"},
    "dairies": {"dairy"},
    "peanuts": {"peanut"},
    "nut": {"peanut", "tree_nut"},
    "nuts": {"peanut", "tree_nut"},
    "tree nut": {"tree_nut"},
    "tree nuts": {"tree_nut"},
    "tree_nuts": {"tree_nut"},
    "eggs": {"egg"},
    "soya": {"soy"},
}

_NAME_TERMS: dict[str, tuple[str, ...]] = {
    "dairy": ("dairy", "milk", "milks"),
    "egg": ("egg", "eggs"),
    "gluten": ("gluten", "wheat"),
    "peanut": ("peanut", "peanuts"),
    "shellfish": ("shellfish",),
    "soy": ("soy", "soya"),
    "tree_nut": ("tree nut", "tree nuts", "tree_nut", "nuts"),
}


def normalise_allergen(value: Any) -> set[str]:
    """Return canonical allergen names, preserving unknown words.

    The return value is a set because a synonym such as ``nuts`` expands to
    both ``peanut`` and ``tree_nut``. Missing and empty values normalize to an
    empty set.
    """

    if value is None or not isinstance(value, str):
        return set()
    cleaned = value.strip().lower().replace("-", " ")
    if not cleaned:
        return set()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return set(_ALLERGEN_SYNONYMS.get(cleaned, {cleaned.replace(" ", "_")}))


def _field(dish: Any, name: str, default: Any = None) -> Any:
    if isinstance(dish, Mapping):
        return dish.get(name, default)
    return getattr(dish, name, default)


def _normalised_user_allergens(allergens: Any) -> set[str]:
    if allergens is None:
        return set()
    if isinstance(allergens, str):
        return normalise_allergen(allergens)
    if not isinstance(allergens, Iterable):
        return set()
    normalized: set[str] = set()
    for allergen in allergens:
        normalized.update(normalise_allergen(allergen))
    return normalized


def _dish_allergens(dish_allergens: Any) -> set[str] | None:
    if dish_allergens is None or not isinstance(dish_allergens, Iterable) or isinstance(dish_allergens, (str, bytes)):
        return None
    normalized: set[str] = set()
    for allergen in dish_allergens:
        if not isinstance(allergen, str) or not allergen.strip():
            return None
        normalized.update(normalise_allergen(allergen))
    return normalized


def _name_contains(name: str, allergen: str) -> bool:
    terms = _NAME_TERMS.get(allergen, (allergen.replace("_", " "),))
    for term in terms:
        pattern = r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])"
        if re.search(pattern, name):
            return True
    return False


def _missing_dish_data(dish: Any) -> bool:
    name = _field(dish, "name")
    veg_type = _field(dish, "veg_type")
    jain_friendly = _field(dish, "jain_friendly")
    allergens = _field(dish, "allergens")
    return (
        not isinstance(name, str)
        or not name.strip()
        or veg_type not in VEG_TYPES
        or not isinstance(jain_friendly, bool)
        or _dish_allergens(allergens) is None
    )


def check_dish(dish: Any, diet: str | None, allergens: Any = None) -> dict[str, bool | str | None]:
    """Return a structured, conservative safety decision for one dish."""

    normalized_diet = diet.strip().lower() if isinstance(diet, str) else ""
    if normalized_diet not in DIETS:
        return {"allowed": False, "reason": "INVALID_DIET"}
    if _missing_dish_data(dish):
        return {"allowed": False, "reason": "MISSING_DISH_DATA"}

    name = _field(dish, "name").strip().lower()
    dish_allergens = _dish_allergens(_field(dish, "allergens"))
    requested_allergens = _normalised_user_allergens(allergens)
    assert dish_allergens is not None
    if any(
        requested in dish_allergens or _name_contains(name, requested)
        for requested in requested_allergens
    ):
        return {"allowed": False, "reason": "ALLERGEN_CONFLICT"}

    veg_type = _field(dish, "veg_type")
    jain_friendly = _field(dish, "jain_friendly")
    contains_egg = (
        veg_type == "egg"
        or "egg" in dish_allergens
        or _name_contains(name, "egg")
    )
    is_vegetarian = veg_type == "veg" and not contains_egg

    if normalized_diet == "nonveg":
        return {"allowed": True, "reason": None}
    if normalized_diet == "veg" and is_vegetarian:
        return {"allowed": True, "reason": None}
    if normalized_diet == "jain":
        if is_vegetarian and jain_friendly and not _name_contains(name, "onion"):
            return {"allowed": True, "reason": None}
        return {"allowed": False, "reason": "DIET_MISMATCH"}
    if normalized_diet == "eggetarian" and veg_type in {"veg", "egg"}:
        return {"allowed": True, "reason": None}
    return {"allowed": False, "reason": "DIET_MISMATCH"}
