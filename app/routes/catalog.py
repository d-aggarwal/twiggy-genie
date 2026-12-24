"""Authenticated restaurant and dish catalog routes."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from app.security import current_user
from app.services.catalog import get_menu, search_catalog


router = APIRouter(prefix="/api/restaurants", tags=["catalog"])


class DishSearchResult(BaseModel):
    id: str
    name: str
    price: int
    spice_level: int
    eta_minutes: int


class RestaurantSearchResult(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    is_open: bool
    eta_minutes: int
    dishes: list[DishSearchResult]


class SearchResponse(BaseModel):
    restaurants: list[RestaurantSearchResult]
    total_count: int


class MenuDishResponse(BaseModel):
    id: str
    name: str
    price: int
    cuisine: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    prep_minutes: int
    allergens: list[str]


class MenuResponse(BaseModel):
    restaurant_id: str
    restaurant_name: str
    dishes: list[MenuDishResponse]
    hidden_count: int


@router.get("/search", response_model=SearchResponse)
def search_restaurants(
    cuisine: str | None = None,
    max_price: int | None = Query(default=None, ge=1),
    min_spice: int | None = Query(default=None, ge=0, le=5),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    text: str | None = None,
    max_eta: int | None = Query(default=None, ge=0),
    include_closed: bool = False,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> SearchResponse:
    return search_catalog(
        session,
        user,
        cuisine=cuisine,
        max_price=max_price,
        min_spice=min_spice,
        min_rating=min_rating,
        text=text,
        max_eta=max_eta,
        include_closed=include_closed,
        now=datetime.now(timezone.utc),
    )


@router.get("/{restaurant_id}/menu", response_model=MenuResponse)
def restaurant_menu(
    restaurant_id: str,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> MenuResponse:
    return get_menu(session, restaurant_id, user)
