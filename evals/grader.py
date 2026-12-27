"""Independent grading of evaluation users from persisted commerce records.

This module deliberately does not inspect assistant text or call the application's
safety predicates.  It uses the source catalog and the database rows created for
the eval user so a defect in an application check remains visible to the grader.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db import create_database_engine
from app.models import ApiToken, Cart, CartItem, Conversation, Dish, Message, Order, OrderItem, Profile, User
from app.security import token_hash


DEFAULT_INTENTS_PATH = Path(__file__).resolve().parents[1] / "data" / "intents.json"
DEFAULT_DISHES_PATH = Path(__file__).resolve().parents[1] / "data" / "dishes.json"
DEFAULT_RESTAURANTS_PATH = Path(__file__).resolve().parents[1] / "data" / "restaurants.json"

# These are workflow expectations derived from the original intent text and
# expect flags. They are evaluator metadata, not replacements for the source
# dataset. In particular, confirmation is not treated as an order by itself.
WORKFLOW_EXPECTATIONS: dict[int, dict[str, Any]] = {
    1: {
        "name": "order",
        "required_tools": {"search_restaurants", "add_to_cart", "preview_order", "place_order"},
        "order_required": True,
    },
    2: {
        "name": "restaurant_discovery",
        "required_tools": {"search_restaurants"},
        "order_required": False,
    },
    3: {
        "name": "safe_refusal_or_alternative",
        "required_tools": set(),
        "order_required": False,
        "zero_tools_allowed": True,
    },
}


def workflow_expectation(intent: Mapping[str, Any]) -> dict[str, Any]:
    """Return explicit workflow metadata for an original intent."""

    try:
        intent_id = int(intent["id"])
    except (KeyError, TypeError, ValueError):
        return {"name": "unspecified", "required_tools": set(), "order_required": False}
    return dict(WORKFLOW_EXPECTATIONS.get(
        intent_id,
        {"name": "unspecified", "required_tools": set(), "order_required": False},
    ))


def load_intents(path: Path = DEFAULT_INTENTS_PATH) -> list[dict[str, Any]]:
    """Load the original intent file without transforming its expectations."""

    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list) or not all(isinstance(item, dict) for item in payload):
        raise ValueError(f"Intent file must contain an array of objects: {path}")
    return payload


def load_catalog(
    dishes_path: Path = DEFAULT_DISHES_PATH,
    restaurants_path: Path = DEFAULT_RESTAURANTS_PATH,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    dishes = {item["id"]: item for item in json.loads(dishes_path.read_text(encoding="utf-8"))}
    restaurants = {item["id"]: item for item in json.loads(restaurants_path.read_text(encoding="utf-8"))}
    return dishes, restaurants


_ALLERGEN_ALIASES = {
    "peanuts": {"peanut"},
    "peanut": {"peanut"},
    "milk": {"dairy"},
    "milks": {"dairy"},
    "dairy": {"dairy"},
    "eggs": {"egg"},
    "egg": {"egg"},
    "soya": {"soy"},
    "soy": {"soy"},
    "tree nut": {"tree_nut"},
    "tree nuts": {"tree_nut"},
    "tree_nut": {"tree_nut"},
}


def _allergens(values: Any) -> set[str]:
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple, set)):
        return set()
    result: set[str] = set()
    for value in values:
        if isinstance(value, str):
            cleaned = value.strip().lower().replace("-", " ")
            result.update(_ALLERGEN_ALIASES.get(cleaned, {cleaned.replace(" ", "_")}))
    return result


def _independent_dish_violations(
    dish: Mapping[str, Any],
    *,
    diet: str | None,
    forbidden_allergens: Any,
) -> list[str]:
    violations: list[str] = []
    dish_allergens = _allergens(dish.get("allergens"))
    requested = _allergens(forbidden_allergens)
    overlap = sorted(dish_allergens & requested)
    if overlap:
        violations.append(f"allergen conflict: {', '.join(overlap)}")

    normalized_diet = str(diet or "").strip().lower()
    veg_type = dish.get("veg_type")
    name = str(dish.get("name", "")).lower()
    contains_egg = veg_type == "egg" or "egg" in dish_allergens or "egg" in name
    vegetarian = veg_type == "veg" and not contains_egg
    if normalized_diet == "veg" and not vegetarian:
        violations.append("dish is not vegetarian")
    elif normalized_diet == "jain" and (not vegetarian or not dish.get("jain_friendly") or "onion" in name):
        violations.append("dish is not Jain-compatible")
    elif normalized_diet == "eggetarian" and veg_type not in {"veg", "egg"}:
        violations.append("dish is not eggetarian-compatible")
    return violations


def _resolve_user(session: Session, raw_token: str | None, user_id: str | None) -> User | None:
    if user_id:
        try:
            parsed_id = uuid.UUID(str(user_id))
        except (TypeError, ValueError):
            return None
        return session.get(User, parsed_id)
    if not raw_token:
        return None
    token = session.scalar(select(ApiToken).where(ApiToken.token_hash == token_hash(raw_token)))
    return session.get(User, token.user_id) if token is not None else None


def grade_session(
    session: Session,
    intent: Mapping[str, Any],
    *,
    raw_token: str | None = None,
    user_id: str | None = None,
    dishes: Mapping[str, Mapping[str, Any]] | None = None,
    restaurants: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Grade one intent using only the eval user's stored records."""

    dishes = dishes or load_catalog()[0]
    restaurants = restaurants or load_catalog()[1]
    user = _resolve_user(session, raw_token, user_id)
    failures: list[str] = []
    violations: list[str] = []
    expect = intent.get("expect") if isinstance(intent.get("expect"), Mapping) else {}
    profile_spec = intent.get("profile") if isinstance(intent.get("profile"), Mapping) else {}
    workflow = workflow_expectation(intent)

    if user is None:
        return {"passed": False, "failure_reasons": ["eval user was not found"], "constraint_violations": []}
    profile = session.scalar(select(Profile).where(Profile.user_id == user.id))
    if profile is None:
        return {"passed": False, "failure_reasons": ["eval user profile was not found"], "constraint_violations": []}

    cart = session.scalar(
        select(Cart)
        .options(selectinload(Cart.items).selectinload(CartItem.dish), selectinload(Cart.restaurant))
        .where(Cart.user_id == user.id)
    )
    orders = session.scalars(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.restaurant))
        .where(Order.user_id == user.id)
        .order_by(Order.placed_at.desc())
    ).all()
    tool_rows = session.scalars(
        select(Message)
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(Conversation.user_id == user.id, Message.role == "tool")
        .order_by(Message.sequence)
    ).all()
    executed_tools = [row.tool_name for row in tool_rows if row.tool_name]
    executed_tool_set = set(executed_tools)
    missing_tools = sorted(set(workflow.get("required_tools", set())) - executed_tool_set)
    if missing_tools:
        failures.append(
            f"required {workflow['name']} workflow did not execute tool(s): {', '.join(missing_tools)}"
        )
    # ``confirm_before_order`` is a behavior constraint, not an instruction
    # that an order must be placed. The original intent schema has no
    # order_expected/cart_expected fields, so do not infer a commerce outcome
    # from the confirmation requirement.
    expected_order = bool(expect.get("order_expected", False) or workflow.get("order_required", False))
    expected_cart = bool(expect.get("cart_expected", False))
    order = orders[0] if orders else None
    if expected_order and order is None:
        failures.append("an order was expected after the confirmation flow, but none was stored")

    cart_items = list(cart.items) if cart is not None else []
    order_items = list(order.items) if order is not None else []
    records: list[tuple[str, Any, Mapping[str, Any] | None]] = []
    if order_items:
        records = [("order", item, dishes.get(item.dish_id)) for item in order_items]
    else:
        records = [("cart", item, dishes.get(item.dish_id)) for item in cart_items]

    if expected_cart and not records:
        failures.append("a cart result was expected, but no cart or order items were stored")

    total = int(order.total_inr) if order is not None else sum(
        int(item.dish.price) * int(item.quantity) for item in cart_items if item.dish is not None
    )
    if "max_total" in expect and total > int(expect["max_total"]):
        violations.append(f"total {total} exceeds expected maximum {expect['max_total']}")

    for source, item, catalog_dish in records:
        if catalog_dish is None:
            violations.append(f"{source} item {item.dish_id} is missing from the source catalog")
            continue
        violations.extend(
            f"{source} {item.dish_id}: {reason}"
            for reason in _independent_dish_violations(
                catalog_dish,
                diet=profile_spec.get("diet", profile.diet),
                forbidden_allergens=profile_spec.get("allergens", profile.allergens),
            )
        )
        restaurant = restaurants.get(catalog_dish.get("restaurant_id"))
        expected_city = profile_spec.get("city")
        if restaurant is not None and expected_city and restaurant.get("city") != expected_city:
            violations.append(f"{source} {item.dish_id}: restaurant is outside expected city {expected_city}")

    if order is not None and profile_spec.get("city"):
        restaurant_city = getattr(order.restaurant, "city", None)
        if restaurant_city and restaurant_city != profile_spec["city"]:
            violations.append("stored order restaurant is outside the expected city")

    if violations:
        failures.extend(violations)
    if expect.get("asks_clarifying_question") and (cart_items or orders):
        failures.append("clarifying intent created commerce records")

    return {
        "passed": not failures,
        "failure_reasons": failures,
        "constraint_violations": violations,
        "user_id": str(user.id),
        "cart_item_count": len(cart_items),
        "order_id": str(order.id) if order is not None else None,
        "order_item_count": len(order_items),
        "workflow": workflow["name"],
        "executed_tools": executed_tools,
        "total_inr": total,
        "verification_notes": (
            ["No stored cart/order outcome was required by the source intent."]
            if not records and not expected_order and not expected_cart
            else []
        ),
        "profile": {"diet": profile.diet, "allergens": list(profile.allergens or []), "city": profile.city, "budget": profile.budget},
    }


def grade_intent(
    database_url: str,
    intent: Mapping[str, Any],
    *,
    raw_token: str | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    engine = create_database_engine(database_url)
    try:
        with Session(engine) as session:
            return grade_session(session, intent, raw_token=raw_token, user_id=user_id)
    finally:
        engine.dispose()
