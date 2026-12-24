"""Authenticated cart routes."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from app.security import current_user
from app.services.cart import change_item, clear_cart, remove_item, update_avoid_allergens, view_cart


router = APIRouter(prefix="/api/cart", tags=["cart"])


class CartItemChange(BaseModel):
    dish_id: str = Field(min_length=1, max_length=16)
    quantity: StrictInt
    mode: Literal["add", "set"] = "add"
    replace_cart: bool = False


class AvoidAllergensUpdate(BaseModel):
    avoid_allergens: list[str]


@router.get("")
def get_cart(user: User = Depends(current_user), session: Session = Depends(get_db)) -> dict[str, Any]:
    return view_cart(session, user)


@router.post("/items")
def post_cart_item(
    change: CartItemChange,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    result = change_item(session, user, change.dish_id, change.quantity, mode=change.mode, replace_cart=change.replace_cart)
    session.commit()
    return result


@router.delete("/items/{dish_id}")
def delete_cart_item(dish_id: str, user: User = Depends(current_user), session: Session = Depends(get_db)) -> dict[str, Any]:
    result = remove_item(session, user, dish_id)
    session.commit()
    return result


@router.delete("")
def delete_cart(user: User = Depends(current_user), session: Session = Depends(get_db)) -> dict[str, Any]:
    result = clear_cart(session, user)
    session.commit()
    return result


@router.put("/avoid-allergens")
def put_avoid_allergens(
    changes: AvoidAllergensUpdate,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    result = update_avoid_allergens(session, user, changes.avoid_allergens)
    session.commit()
    return result
