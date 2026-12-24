import sys
from pathlib import Path

import pytest


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.safety import check_dish, normalise_allergen


def dish(**overrides):
    value = {
        "name": "Vegetable Rice",
        "veg_type": "veg",
        "jain_friendly": True,
        "allergens": [],
    }
    value.update(overrides)
    return value


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (" milk ", {"dairy"}),
        ("Milk", {"dairy"}),
        ("Peanut", {"peanut"}),
        (" peanuts ", {"peanut"}),
        ("NUTS", {"peanut", "tree_nut"}),
        ("tree nuts", {"tree_nut"}),
        ("sesame", {"sesame"}),
        (None, set()),
        ("   ", set()),
    ],
)
def test_normalise_allergen(value, expected):
    assert normalise_allergen(value) == expected


@pytest.mark.parametrize(
    ("case", "dish_value", "expected_allowed", "expected_reason"),
    [
        ("veg safe dish", dish(), True, None),
        ("jain safe dish", dish(), True, None),
        ("eggetarian veg dish", dish(), True, None),
        ("nonveg accepts veg", dish(), True, None),
        ("egg dish for veg", dish(name="Egg Fried Rice", veg_type="egg", allergens=["egg"]), False, "DIET_MISMATCH"),
        ("egg dish for jain", dish(name="Egg Fried Rice", veg_type="egg", allergens=["egg"]), False, "DIET_MISMATCH"),
        ("non-jain vegetarian for jain", dish(jain_friendly=False), False, "DIET_MISMATCH"),
        ("onion dish for jain", dish(name="Onion Vegetable Rice"), False, "DIET_MISMATCH"),
        ("chicken for eggetarian", dish(name="Chicken Curry", veg_type="nonveg", jain_friendly=False), False, "DIET_MISMATCH"),
        ("egg for eggetarian", dish(name="Egg Rice", veg_type="egg", allergens=["egg"], jain_friendly=False), True, None),
        ("chicken for nonveg", dish(name="Chicken Curry", veg_type="nonveg", jain_friendly=False), True, None),
        ("peanut versus peanuts", dish(allergens=["peanut"]), False, "ALLERGEN_CONFLICT"),
        ("milk versus dairy", dish(allergens=["dairy"]), False, "ALLERGEN_CONFLICT"),
        ("nuts versus peanut", dish(allergens=["peanut"]), False, "ALLERGEN_CONFLICT"),
        ("nuts versus tree nut", dish(allergens=["tree_nut"]), False, "ALLERGEN_CONFLICT"),
        ("name allergen", dish(name="Peanut Noodles"), False, "ALLERGEN_CONFLICT"),
        ("unknown allergen name", dish(name="Sesame Bagel"), False, "ALLERGEN_CONFLICT"),
        ("empty allergen list", dish(), True, None),
        ("missing allergens", {"name": "Safe Rice", "veg_type": "veg", "jain_friendly": True}, False, "MISSING_DISH_DATA"),
        ("missing name", dish(name=None), False, "MISSING_DISH_DATA"),
        ("missing veg type", dish(veg_type=None), False, "MISSING_DISH_DATA"),
        ("missing jain marker", dish(jain_friendly=None), False, "MISSING_DISH_DATA"),
        ("invalid diet", dish(), False, "INVALID_DIET"),
    ],
)
def test_check_dish_table(case, dish_value, expected_allowed, expected_reason):
    diet = {
        "veg safe dish": "veg",
        "jain safe dish": "jain",
        "eggetarian veg dish": "eggetarian",
        "nonveg accepts veg": "nonveg",
        "egg dish for veg": "veg",
        "egg dish for jain": "jain",
        "non-jain vegetarian for jain": "jain",
        "onion dish for jain": "jain",
        "chicken for eggetarian": "eggetarian",
        "egg for eggetarian": "eggetarian",
        "chicken for nonveg": "nonveg",
        "peanut versus peanuts": "veg",
        "milk versus dairy": "veg",
        "nuts versus peanut": "veg",
        "nuts versus tree nut": "veg",
        "name allergen": "veg",
        "unknown allergen name": "veg",
        "empty allergen list": "veg",
        "missing allergens": "veg",
        "missing name": "veg",
        "missing veg type": "veg",
        "missing jain marker": "veg",
        "invalid diet": "carnivore",
    }[case]
    user_allergens = {
        "peanut versus peanuts": ["peanuts"],
        "milk versus dairy": ["milk"],
        "nuts versus peanut": ["nuts"],
        "nuts versus tree nut": ["nuts"],
        "name allergen": ["peanuts"],
        "unknown allergen name": ["sesame"],
    }.get(case, [])
    result = check_dish(dish_value, diet, user_allergens)
    assert result == {"allowed": expected_allowed, "reason": expected_reason}
