"""Authenticated user profile endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, StrictInt, field_validator
from sqlalchemy.orm import Session

from app.db import get_db
from app.errors import AppError
from app.models import Profile, User
from app.schemas import Diet, SUPPORTED_ALLERGENS
from app.security import current_user
from app.services.location import canonical_city, location_for_city


router = APIRouter(prefix="/api/profile", tags=["profile"])
class ProfileUpdate(BaseModel):
    city: str | None = Field(default=None, max_length=64)
    delivery_address: str | None = Field(default=None, max_length=2000)
    diet: Diet | None = None
    allergens: list[str] | None = None
    budget: StrictInt | None = Field(default=None, gt=0)

    @field_validator("delivery_address")
    @classmethod
    def normalize_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Value must not be empty.")
        return value

    @field_validator("diet", mode="before")
    @classmethod
    def validate_diet(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip().lower()
        if value not in {"veg", "jain", "eggetarian", "nonveg"}:
            raise ValueError("Invalid diet.")
        return value

    @field_validator("city", mode="before")
    @classmethod
    def validate_city(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return canonical_city(value)

    @field_validator("allergens")
    @classmethod
    def validate_allergens(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        normalized: list[str] = []
        for allergen in value:
            canonical = allergen.strip().lower()
            if canonical not in SUPPORTED_ALLERGENS:
                raise ValueError("Invalid allergen.")
            if canonical not in normalized:
                normalized.append(canonical)
        return normalized


class ProfileResponse(BaseModel):
    user_id: str
    email: str
    city: str | None
    delivery_address: str | None
    lat: float | None
    lng: float | None
    diet: str | None
    allergens: list[str]
    budget: int | None


def _response(user: User, profile: Profile) -> ProfileResponse:
    return ProfileResponse(
        user_id=str(user.id),
        email=user.email,
        city=profile.city,
        delivery_address=profile.delivery_address,
        lat=float(profile.lat) if profile.lat is not None else None,
        lng=float(profile.lng) if profile.lng is not None else None,
        diet=profile.diet,
        allergens=profile.allergens,
        budget=profile.budget,
    )


def _require_profile(user: User) -> Profile:
    if user.profile is None:
        raise AppError(
            "profile_not_found",
            "Profile not found.",
            "Contact support to restore the profile.",
            status_code=404,
        )
    return user.profile


@router.get("", response_model=ProfileResponse)
def get_profile(user: User = Depends(current_user)) -> ProfileResponse:
    return _response(user, _require_profile(user))


@router.put("", response_model=ProfileResponse)
def update_profile(
    changes: ProfileUpdate,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> ProfileResponse:
    profile = _require_profile(user)
    changed = changes.model_dump(exclude_unset=True)
    if "city" in changed and changed["city"] is not None:
        profile.lat, profile.lng = location_for_city(changed["city"])
    for field, value in changed.items():
        setattr(profile, field, value)
    session.commit()
    return _response(user, profile)
