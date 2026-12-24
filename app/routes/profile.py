"""Authenticated user profile endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, StrictInt, field_validator
from sqlalchemy.orm import Session

from app.db import get_db
from app.errors import AppError
from app.models import Profile, User
from app.security import current_user


router = APIRouter(prefix="/api/profile", tags=["profile"])
ALLOWED_DIETS = {"veg", "jain", "eggetarian", "nonveg"}
ALLOWED_ALLERGENS = {
    "dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"
}


class ProfileUpdate(BaseModel):
    city: str | None = Field(default=None, max_length=64)
    delivery_address: str | None = Field(default=None, max_length=2000)
    diet: str | None = None
    allergens: list[str] | None = None
    budget: StrictInt | None = Field(default=None, gt=0)

    @field_validator("city", "delivery_address")
    @classmethod
    def normalize_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Value must not be empty.")
        return value

    @field_validator("diet")
    @classmethod
    def validate_diet(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip().lower()
        if value not in ALLOWED_DIETS:
            raise ValueError("Invalid diet.")
        return value

    @field_validator("allergens")
    @classmethod
    def validate_allergens(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        normalized: list[str] = []
        for allergen in value:
            canonical = allergen.strip().lower()
            if canonical not in ALLOWED_ALLERGENS:
                raise ValueError("Invalid allergen.")
            if canonical not in normalized:
                normalized.append(canonical)
        return normalized


class ProfileResponse(BaseModel):
    user_id: str
    email: str
    city: str | None
    delivery_address: str | None
    diet: str | None
    allergens: list[str]
    budget: int | None


def _response(user: User, profile: Profile) -> ProfileResponse:
    return ProfileResponse(
        user_id=str(user.id),
        email=user.email,
        city=profile.city,
        delivery_address=profile.delivery_address,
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
    for field, value in changes.model_dump(exclude_unset=True).items():
        setattr(profile, field, value)
    session.commit()
    return _response(user, profile)
