"""Order preview and confirmation creation services."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import AppError
from app.models import Cart, Confirmation, Order, OrderEvent, OrderItem, User
from app.security import token_hash
from app.services.cart import _cart, _fail, _profile
from app.services.eta import calculate_eta, is_open
from app.services.safety import check_dish
from app.services.simulator import advance_order, estimated_minutes_remaining


CONFIRMATION_TTL = timedelta(minutes=10)
SECOND_CONFIRMATION_THRESHOLD = 2_000


def _confirmation_now(now: datetime | None) -> datetime:
    value = now or datetime.now(timezone.utc)
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _confirmation_error(code: str, message: str, next_step: str, status_code: int = 400) -> None:
    raise AppError(code, message, next_step, status_code=status_code)


def _current_order_snapshot(user: User, cart: Cart, *, now: datetime) -> dict[str, Any]:
    """Revalidate the locked cart and return authoritative current order data."""

    profile = _profile(user)
    restaurant = cart.restaurant
    if not is_open(restaurant, now):
        _confirmation_error("RESTAURANT_CLOSED", "The restaurant is closed.", "Try again while the restaurant is open.", 409)
    if profile.lat is None or profile.lng is None or not profile.delivery_address:
        _confirmation_error("PROFILE_INCOMPLETE", "Delivery details are missing.", "Set an address and delivery location before placing an order.")

    restrictions = list(profile.allergens or []) + list(cart.avoid_allergens or [])
    items: list[dict[str, Any]] = []
    total = 0
    max_prep = 0
    for cart_item in sorted(cart.items, key=lambda item: item.dish_id):
        dish = cart_item.dish
        if dish is None or not _available(dish):
            _confirmation_error("DISH_UNAVAILABLE", "A dish in the cart is unavailable.", "Create a fresh preview after updating the cart.", 409)
        safety = check_dish(dish, profile.diet, restrictions)
        if not safety["allowed"]:
            _confirmation_error("UNSAFE_DISH", "A dish in the cart no longer satisfies your restrictions.", "Create a fresh preview after updating the cart.")
        unit_price = int(dish.price)
        line_total = unit_price * cart_item.quantity
        total += line_total
        max_prep = max(max_prep, dish.prep_minutes)
        items.append({
            "dish_id": dish.id,
            "dish_name": dish.name,
            "quantity": cart_item.quantity,
            "unit_price": unit_price,
            "line_total": line_total,
        })
    if not items:
        _confirmation_error("CART_EMPTY", "Your cart is empty.", "Add a dish before placing an order.")
    eta = calculate_eta(
        (float(restaurant.lat), float(restaurant.lng)),
        (float(profile.lat), float(profile.lng)),
        max_prep,
    )
    return {
        "cart_id": str(cart.id),
        "cart_version": cart.version,
        "restaurant_id": restaurant.id,
        "restaurant_name": restaurant.name,
        "items": items,
        "total": total,
        "eta": eta,
        "address": profile.delivery_address,
        "avoid_allergens": list(cart.avoid_allergens or []),
    }


def _same_order_snapshot(expected: dict[str, Any], current: dict[str, Any]) -> bool:
    fields = ("cart_id", "cart_version", "restaurant_id", "restaurant_name", "items", "total", "eta", "address", "avoid_allergens")
    return all(expected.get(field) == current.get(field) for field in fields)


def _create_stage_two_confirmation(
    session: Session,
    user: User,
    cart: Cart,
    snapshot: dict[str, Any],
    now: datetime,
) -> tuple[str, datetime]:
    raw_id = secrets.token_urlsafe(32)
    expiry = now + CONFIRMATION_TTL
    session.add(Confirmation(
        user_id=user.id,
        cart_id=cart.id,
        token_hash=token_hash(raw_id),
        cart_version=cart.version,
        total_inr=snapshot["total"],
        snapshot=snapshot,
        stage="2",
        expiry=expiry,
        created_at=now,
    ))
    return raw_id, expiry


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


def place_order(
    session: Session,
    user: User,
    raw_confirmation_id: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Place one order after six ordered, transactional validation checks."""

    now = _confirmation_now(now)

    # 1. Lock and validate the confirmation. Foreign IDs intentionally look
    # identical to unknown IDs.
    confirmation = session.scalar(
        select(Confirmation)
        .where(Confirmation.token_hash == token_hash(raw_confirmation_id))
        .with_for_update()
    )
    if confirmation is None or confirmation.user_id != user.id:
        _confirmation_error("CONFIRMATION_INVALID", "Confirmation is invalid.", "Request a fresh order preview.")
    expiry = confirmation.expiry
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    if expiry <= now:
        _confirmation_error("CONFIRMATION_EXPIRED", "Confirmation has expired.", "Request a fresh order preview.", 409)

    # 2. A row lock makes retries serialize behind the first successful use.
    if confirmation.used_at is not None or confirmation.order_id is not None:
        existing_id = str(confirmation.order_id) if confirmation.order_id is not None else "unknown"
        _confirmation_error("CONFIRMATION_USED", "Confirmation has already been used.", f"Existing order: {existing_id}.", 409)

    # 3. Lock the authenticated user's cart and compare its version.
    cart = _cart(session, user, lock=True)
    if cart is None or cart.id != confirmation.cart_id or cart.version != confirmation.cart_version:
        _confirmation_error("CART_CHANGED", "The cart changed after preview.", "Request a fresh order preview.", 409)

    # 4. Revalidate the complete cart and compare it to the immutable snapshot.
    current = _current_order_snapshot(user, cart, now=now)
    if not _same_order_snapshot(confirmation.snapshot, current):
        _confirmation_error("ORDER_CHANGED", "The order details changed after preview.", "Request a fresh order preview.", 409)

    # 5. Stage 1 over ₹2,000 requires a new stage 2 confirmation only.
    stage_one = confirmation.stage in {None, "", "PENDING", "1", "STAGE_1"}
    if current["total"] > SECOND_CONFIRMATION_THRESHOLD and stage_one:
        raw_id, expiry = _create_stage_two_confirmation(session, user, cart, current, now)
        session.flush()
        return {"needs_second_confirmation": True, "confirmation_id": raw_id, "expires_at": expiry.isoformat()}

    # 6. Create the order, consume the confirmation, and empty the cart.
    order = Order(
        user_id=user.id,
        restaurant_id=current["restaurant_id"],
        status="PLACED",
        total_inr=current["total"],
        address=current["address"],
        eta_minutes=current["eta"],
    )
    order.items = [OrderItem(
        dish_id=item["dish_id"],
        dish_name=item["dish_name"],
        quantity=item["quantity"],
        unit_price=item["unit_price"],
    ) for item in confirmation.snapshot["items"]]
    session.add(order)
    session.flush()
    confirmation.used_at = now
    confirmation.order = order
    cart.items.clear()
    cart.version += 1
    session.flush()
    return {"needs_second_confirmation": False, "order_id": str(order.id), "status": order.status, "total": order.total_inr}


def _order_error(code: str, message: str, next_step: str, status_code: int = 400) -> None:
    raise AppError(code, message, next_step, status_code=status_code)


def track_order(
    session: Session,
    user: User,
    order_id: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Advance and return an order owned by the authenticated user."""

    order = session.scalar(
        select(Order)
        .where(Order.id == order_id, Order.user_id == user.id)
        .with_for_update()
    )
    if order is None:
        _order_error("ORDER_NOT_FOUND", "Order not found.", "Use an order belonging to the authenticated user.", 404)

    advance_order(order, now=now)
    session.flush()
    events = sorted(order.events, key=lambda event: event.created_at)
    return {
        "order_id": str(order.id),
        "status": order.status,
        "events": [
            {
                "status": event.status,
                "details": event.details,
                "created_at": event.created_at.isoformat(),
            }
            for event in events
        ],
        "estimated_minutes_remaining": estimated_minutes_remaining(order, now=now),
    }


def cancel_order(
    session: Session,
    user: User,
    order_id: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Cancel an owned order while it is still PLACED or ACCEPTED."""

    order = session.scalar(
        select(Order)
        .where(Order.id == order_id, Order.user_id == user.id)
        .with_for_update()
    )
    if order is None:
        _order_error("ORDER_NOT_FOUND", "Order not found.", "Use an order belonging to the authenticated user.", 404)

    now = _confirmation_now(now)
    advance_order(order, now=now)
    if order.status not in {"PLACED", "ACCEPTED"}:
        _order_error("ORDER_CANNOT_BE_CANCELLED", "This order can no longer be cancelled.", "Cancel only while the order is placed or accepted.", 409)

    order.status = "CANCELLED"
    order.cancelled_at = now
    cancellation_event = OrderEvent(status="CANCELLED", created_at=now)
    order.events.append(cancellation_event)
    session.add(cancellation_event)
    session.flush()
    return {"order_id": str(order.id), "status": order.status}
