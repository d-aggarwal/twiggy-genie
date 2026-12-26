"""Authenticated user's cart operations."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.errors import AppError
from app.models import Cart, CartItem, Dish, User
from app.services.eta import calculate_eta, is_open
from app.services.safety import check_dish, normalise_allergen


IST = ZoneInfo("Asia/Kolkata")


def _fail(code: str, message: str, next_step: str, status_code: int = 400) -> None:
    raise AppError(code, message, next_step, status_code=status_code)


def _profile(user: User):
    if user.profile is None:
        _fail("profile_not_found", "Profile not found.", "Complete your profile before using a cart.", 404)
    return user.profile


def _cart(session: Session, user: User, *, lock: bool = False) -> Cart | None:
    if lock:
        # Locking the user also serializes the empty-cart creation path, where
        # there is not yet a cart row available to lock.
        session.execute(select(User.id).where(User.id == user.id).with_for_update())
    statement = (
        select(Cart)
        .options(selectinload(Cart.restaurant), selectinload(Cart.items).selectinload(CartItem.dish))
        .where(Cart.user_id == user.id)
    )
    if lock:
        statement = statement.with_for_update()
    return session.scalar(statement)


def _normalise_allergens(values: Any) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple, set)):
        _fail("invalid_allergens", "Allergens must be a list of strings.", "Send allergen names as a list.")
    normalized: set[str] = set()
    for value in values:
        if not isinstance(value, str) or not value.strip():
            _fail("invalid_allergens", "Allergens must be non-empty strings.", "Send allergen names as a list.")
        normalized.update(normalise_allergen(value))
    return sorted(normalized)


def _dish_or_fail(session: Session, dish_id: str) -> Dish:
    dish = session.scalar(select(Dish).where(Dish.id == dish_id))
    if dish is None:
        _fail("dish_not_found", "Dish not found or unavailable.", "Choose an available dish from the catalog.", 404)
    # The current schema has no availability column. Keep this check compatible
    # with deployments that expose one without trusting a client-supplied value.
    if hasattr(dish, "is_available") and dish.is_available is not True:
        _fail("dish_unavailable", "Dish is unavailable.", "Choose another dish.", 409)
    return dish


def _check_dish(user: User, cart: Cart | None, dish: Dish, *, now: datetime) -> None:
    profile = _profile(user)
    restrictions = list(profile.allergens or [])
    if cart is not None:
        restrictions.extend(cart.avoid_allergens or [])
    result = check_dish(dish, profile.diet, restrictions)
    if not result["allowed"]:
        _fail("unsafe_dish", "Dish does not satisfy your dietary or allergen restrictions.", str(result["reason"]))
    if not is_open(dish.restaurant, now):
        _fail("restaurant_closed", "The restaurant is closed.", "Choose a dish from an open restaurant.", 409)


def _cart_response(session: Session, user: User, cart: Cart | None) -> dict[str, Any]:
    if cart is None:
        return {
            "cart_id": None,
            "restaurant_id": None,
            "restaurant_name": None,
            "version": None,
            "lines": [],
            "items": [],
            "subtotal": 0,
            "estimated_delivery_time": None,
            "eta_minutes": None,
            "user_budget": user.profile.budget if user.profile else None,
            "budget_status": "within_budget",
            "avoid_allergens": [],
        }
    profile = _profile(user)
    lines = []
    max_prep = 0
    subtotal = 0
    for item in sorted(cart.items, key=lambda value: value.dish_id):
        unit_price = int(item.dish.price)
        line_total = unit_price * item.quantity
        subtotal += line_total
        max_prep = max(max_prep, item.dish.prep_minutes)
        lines.append({
            "dish_id": item.dish_id,
            "dish_name": item.dish.name,
            "quantity": item.quantity,
            "unit_price": unit_price,
            "line_total": line_total,
        })
    eta = None
    if lines and profile.lat is not None and profile.lng is not None:
        eta = calculate_eta(
            (float(cart.restaurant.lat), float(cart.restaurant.lng)),
            (float(profile.lat), float(profile.lng)),
            max_prep,
        )
    return {
        "cart_id": str(cart.id),
        "restaurant_id": cart.restaurant_id,
        "restaurant_name": cart.restaurant.name,
        "version": cart.version,
        "lines": lines,
        "items": lines,
        "subtotal": subtotal,
        "estimated_delivery_time": eta,
        "eta_minutes": eta,
        "user_budget": profile.budget,
        "budget_status": "over_budget" if profile.budget is not None and subtotal > profile.budget else "within_budget",
        "avoid_allergens": list(cart.avoid_allergens or []),
    }


def view_cart(session: Session, user: User) -> dict[str, Any]:
    return _cart_response(session, user, _cart(session, user))


def change_item(
    session: Session,
    user: User,
    dish_id: str,
    quantity: int,
    *,
    mode: str = "add",
    replace_cart: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    if mode not in {"add", "set"}:
        _fail("invalid_mode", "Mode must be add or set.", "Use mode='add' or mode='set'.")
    if isinstance(quantity, bool) or not isinstance(quantity, int):
        _fail("invalid_quantity", "Quantity must be an integer.", "Send an integer quantity.")
    if quantity < 0 or quantity > 20 or (quantity == 0 and mode == "add"):
        _fail("invalid_quantity", "Quantity must be between 1 and 20, or zero in set mode.", "Use a quantity from 1 to 20, or set zero to remove.")

    now = now or datetime.now(IST)
    cart = _cart(session, user, lock=True)
    dish = _dish_or_fail(session, dish_id)

    # Removal is a cart operation, not a new safety authorization. It must
    # remain possible even if a restaurant has closed since the item was added.
    if mode == "set" and quantity == 0:
        if cart is None:
            _fail("cart_not_found", "Cart is empty.", "Add a dish before removing one.", 404)
        existing = next((item for item in cart.items if item.dish_id == dish.id), None)
        if existing is None:
            _fail("cart_item_not_found", "Dish is not in the cart.", "Choose a dish currently in your cart.", 404)
        cart.items.remove(existing)
        cart.version += 1
        session.flush()
        return _cart_response(session, user, cart)

    _check_dish(user, cart, dish, now=now)

    if cart is not None and cart.restaurant_id != dish.restaurant_id and not replace_cart:
        _fail("restaurant_mismatch", "A cart can contain dishes from only one restaurant.", "Set replace_cart=true to replace the current cart.", 409)
    existing = next((item for item in cart.items if item.dish_id == dish.id), None) if cart is not None else None
    new_quantity = quantity if mode == "set" else (existing.quantity if existing else 0) + quantity
    if new_quantity > 20:
        _fail("invalid_quantity", "Cart item quantity cannot exceed 20.", "Reduce the requested quantity.")
    if cart is None:
        cart = Cart(user_id=user.id, restaurant_id=dish.restaurant_id, avoid_allergens=[], version=1)
        session.add(cart)
        session.flush()
    elif replace_cart:
        cart.items.clear()
        cart.restaurant_id = dish.restaurant_id

    existing = next((item for item in cart.items if item.dish_id == dish.id), None)
    if new_quantity == 0:
        if existing is not None:
            cart.items.remove(existing)
    elif existing is None:
        cart.items.append(CartItem(dish_id=dish.id, quantity=new_quantity))
    else:
        existing.quantity = new_quantity
    cart.version += 1
    session.flush()
    return _cart_response(session, user, cart)


def remove_item(session: Session, user: User, dish_id: str) -> dict[str, Any]:
    cart = _cart(session, user, lock=True)
    if cart is None:
        _fail("cart_not_found", "Cart is empty.", "Add a dish before removing one.", 404)
    item = next((item for item in cart.items if item.dish_id == dish_id), None)
    if item is None:
        _fail("cart_item_not_found", "Dish is not in the cart.", "Choose a dish currently in your cart.", 404)
    cart.items.remove(item)
    cart.version += 1
    session.flush()
    return _cart_response(session, user, cart)


def clear_cart(session: Session, user: User) -> dict[str, Any]:
    cart = _cart(session, user, lock=True)
    if cart is None:
        return view_cart(session, user)
    cart.items.clear()
    cart.version += 1
    session.flush()
    return _cart_response(session, user, cart)


def update_avoid_allergens(session: Session, user: User, allergens: Any) -> dict[str, Any]:
    cart = _cart(session, user, lock=True)
    if cart is None:
        _fail("cart_not_found", "Cart is empty.", "Add a dish before setting cart restrictions.", 404)
    normalized = _normalise_allergens(allergens)
    profile = _profile(user)
    restrictions = list(profile.allergens or []) + normalized
    for item in cart.items:
        result = check_dish(item.dish, profile.diet, restrictions)
        if not result["allowed"]:
            _fail("unsafe_cart_restriction", "The restriction conflicts with a dish already in the cart.", str(result["reason"]))
    if list(cart.avoid_allergens or []) != normalized:
        cart.avoid_allergens = normalized
        cart.version += 1
        session.flush()
    return _cart_response(session, user, cart)
