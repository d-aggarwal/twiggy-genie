"""Authenticated order preview routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from app.security import current_user
from app.services.orders import preview_order


router = APIRouter(prefix="/api/orders", tags=["orders"])


class OrderPreviewItem(BaseModel):
    dish_id: str
    dish_name: str
    quantity: int
    unit_price: int
    line_total: int


class OrderPreviewResponse(BaseModel):
    items: list[OrderPreviewItem]
    total: int
    eta: int
    address: str | None
    warnings: list[str]
    confirmation_id: str
    expires_at: str
    over_budget: bool
    requires_second_confirmation: bool


@router.post("/preview", response_model=OrderPreviewResponse)
def create_order_preview(
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    result = preview_order(session, user)
    session.commit()
    return result
