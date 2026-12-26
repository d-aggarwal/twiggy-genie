"""Evaluation-user token endpoint."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, StrictInt, field_validator
from sqlalchemy.orm import Session

from app.db import get_db
from app.errors import AppError
from app.models import Profile, User
from app.schemas import Diet, SUPPORTED_ALLERGENS
from app.security import create_api_token
from app.services.location import canonical_city, location_for_city


router = APIRouter(prefix="/api/eval", tags=["eval"])
EVAL_TOKEN_TTL = timedelta(days=7)


class EvalTokenRequest(BaseModel):
    diet: Diet
    allergens: list[str] = Field(default_factory=list)
    city: str
    budget: StrictInt = Field(gt=0)

    @field_validator("diet", mode="before")
    @classmethod
    def normalize_diet(cls, value: str) -> str:
        if not isinstance(value, str):
            raise ValueError("Invalid diet.")
        return value.strip().lower()

    @field_validator("allergens")
    @classmethod
    def normalize_allergens(cls, value: list[str]) -> list[str]:
        normalized: list[str] = []
        for allergen in value:
            canonical = allergen.strip().lower()
            if canonical not in SUPPORTED_ALLERGENS:
                raise ValueError("Invalid allergen.")
            if canonical not in normalized:
                normalized.append(canonical)
        return normalized

    @field_validator("city")
    @classmethod
    def normalize_city(cls, value: str) -> str:
        if not isinstance(value, str):
            raise ValueError("Invalid city.")
        return canonical_city(value)


class EvalTokenResponse(BaseModel):
    token: str


@router.post("/token", response_model=EvalTokenResponse)
def create_eval_token(
    request: EvalTokenRequest,
    session: Session = Depends(get_db),
) -> EvalTokenResponse:
    lat, lng = location_for_city(request.city)
    issued_at = datetime.now(timezone.utc)
    user = User(
        email=f"eval-{uuid.uuid4().hex}@evaluation.twiggy",
        is_eval=True,
        password_hash=None,
    )
    user.profile = Profile(
        diet=request.diet,
        allergens=request.allergens,
        city=request.city,
        delivery_address=(
            f"{request.city} (city-level evaluation location; exact street address not provided)"
        ),
        lat=lat,
        lng=lng,
        budget=request.budget,
    )
    session.add(user)
    try:
        session.flush()
        raw_token = create_api_token(
            session,
            user,
            kind="eval",
            expires_in=EVAL_TOKEN_TTL,
            issued_at=issued_at,
        )
        session.commit()
    except Exception:
        session.rollback()
        raise AppError(
            "evaluation_token_unavailable",
            "Unable to create an evaluation token.",
            "Try again later.",
            status_code=500,
        ) from None
    return EvalTokenResponse(token=raw_token)
