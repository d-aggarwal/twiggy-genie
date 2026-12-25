"""Order preview and confirmation creation services."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.errors import AppError
from app.models import Confirmation, User
from app.security import token_hash
from app.services.cart import _cart, _fail, _profile
from app.services.eta import calculate_eta, is_open
from app.services.safety import check_dish


CONFIRMATION_TTL = timedelta(minutes=10)
SECOND_CONFIRMATION_THRESHOLD = 2_000


def _available(dish: Any) -> bool:
    """Read availability when a deployment exposes it; the current model has none."""

    for field in ("is_available", "available"):
        if hasattr(dish, field) and getattr(dish, field) is not True:
            return False
    return True


def preview_order(
    session: Session,
    user: User,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Validate the authenticated user's locked cart and create a confirmation."""

    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cart = _cart(session, user, lock=True)
    if cart is None or not cart.items:
        _fail("cart_empty", "Your cart is empty.", "Add a dish before previewing an order.")

    profile = _profile(user)
    restaurant = cart.restaurant
    if not is_open(restaurant, now):
        _fail("restaurant_closed", "The restaurant is closed.", "Preview the order while the restaurant is open.", 409)
    if profile.lat is None or profile.lng is None:
        _fail("profile_incomplete", "Delivery location is missing.", "Set your delivery location before previewing an order.")

    restrictions = list(profile.allergens or []) + list(cart.avoid_allergens or [])
    items: list[dict[str, Any]] = []
    subtotal = 0
    max_prep = 0
    for cart_item in sorted(cart.items, key=lambda item: item.dish_id):
        dish = cart_item.dish
        if not _available(dish):
            _fail("dish_unavailable", "A dish in the cart is unavailable.", "Remove it and choose another dish.", 409)
        safety = check_dish(dish, profile.diet, restrictions)
        if not safety["allowed"]:
            _fail("unsafe_dish", "A dish in the cart no longer satisfies your restrictions.", str(safety["reason"]))
        unit_price = int(dish.price)
        line_total = unit_price * cart_item.quantity
        subtotal += line_total
        max_prep = max(max_prep, dish.prep_minutes)
        items.append(
            {
                "dish_id": dish.id,
                "dish_name": dish.name,
                "quantity": cart_item.quantity,
                "unit_price": unit_price,
                "line_total": line_total,
            }
        )

    eta = calculate_eta(
        (float(restaurant.lat), float(restaurant.lng)),
        (float(profile.lat), float(profile.lng)),
        max_prep,
    )
    over_budget = profile.budget is not None and subtotal > profile.budget
    requires_second_confirmation = subtotal > SECOND_CONFIRMATION_THRESHOLD
    warnings: list[str] = []
    if over_budget:
        warnings.append("over_budget")
    if requires_second_confirmation:
        warnings.append("requires_second_confirmation")

    raw_confirmation_id = secrets.token_urlsafe(32)
    expiry = now + CONFIRMATION_TTL
    snapshot = {
        "cart_id": str(cart.id),
        "cart_version": cart.version,
        "restaurant_id": restaurant.id,
        "restaurant_name": restaurant.name,
        "items": items,
        "total": subtotal,
        "eta": eta,
        "address": profile.delivery_address,
        "avoid_allergens": list(cart.avoid_allergens or []),
        "user_budget": profile.budget,
        "over_budget": over_budget,
        "requires_second_confirmation": requires_second_confirmation,
    }
    session.add(
        Confirmation(
            user_id=user.id,
            cart_id=cart.id,
            token_hash=token_hash(raw_confirmation_id),
            cart_version=cart.version,
            total_inr=subtotal,
            snapshot=snapshot,
            stage="PENDING",
            expiry=expiry,
            created_at=now,
        )
    )
    session.flush()
    return {
        "items": items,
        "total": subtotal,
        "eta": eta,
        "address": profile.delivery_address,
        "warnings": warnings,
        "confirmation_id": raw_confirmation_id,
        "expires_at": expiry.isoformat(),
        "over_budget": over_budget,
        "requires_second_confirmation": requires_second_confirmation,
    }
