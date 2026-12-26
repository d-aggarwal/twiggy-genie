"""Sign-up, login, and logout endpoints."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import get_db
from app.errors import AppError
from app.models import ApiToken, Profile, User
from app.security import (
    SESSION_COOKIE_NAME,
    SESSION_TOKEN_TTL,
    create_session_token,
    current_token,
    current_user,
    hash_password,
    session_cookie_secure,
    token_hash,
    verify_password,
)


router = APIRouter(prefix="/api/auth", tags=["auth"])


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        value = value.strip().lower()
        if "@" not in value or value.startswith("@") or value.endswith("@"):
            raise ValueError("Enter a valid email address.")
        return value


class SignupCredentials(Credentials):
    delivery_address: str = Field(min_length=1, max_length=2000)

    @field_validator("delivery_address")
    @classmethod
    def normalize_delivery_address(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Delivery address must not be blank.")
        return value


class AuthResponse(BaseModel):
    token: str
    user: dict[str, Any]


def _set_session_cookie(response: Response, raw_token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        max_age=int(SESSION_TOKEN_TTL.total_seconds()),
        httponly=True,
        secure=session_cookie_secure(),
        samesite="lax",
        path="/",
    )


def _auth_response(user: User, raw_token: str) -> AuthResponse:
    return AuthResponse(token=raw_token, user={"id": str(user.id), "email": user.email})


@router.post("/signup", response_model=AuthResponse, status_code=201)
def signup(
    credentials: SignupCredentials,
    response: Response,
    session: Session = Depends(get_db),
) -> AuthResponse:
    if session.scalar(select(User).where(User.email == credentials.email)) is not None:
        raise AppError(
            "email_already_registered",
            "Unable to create an account with those details.",
            "Use a different email address or sign in.",
            status_code=409,
        )

    user = User(email=credentials.email, password_hash=hash_password(credentials.password))
    user.profile = Profile(allergens=[], delivery_address=credentials.delivery_address)
    session.add(user)
    try:
        session.flush()
        raw_token = create_session_token(session, user)
        session.commit()
    except IntegrityError:
        session.rollback()
        raise AppError(
            "email_already_registered",
            "Unable to create an account with those details.",
            "Use a different email address or sign in.",
            status_code=409,
        ) from None
    _set_session_cookie(response, raw_token)
    return _auth_response(user, raw_token)


@router.post("/login", response_model=AuthResponse)
def login(
    credentials: Credentials,
    response: Response,
    session: Session = Depends(get_db),
) -> AuthResponse:
    user = session.scalar(select(User).where(User.email == credentials.email))
    if user is None or not verify_password(credentials.password, user.password_hash):
        raise AppError(
            "invalid_credentials",
            "Invalid email or password.",
            "Check your credentials and try again.",
            status_code=401,
        )
    raw_token = create_session_token(session, user)
    session.commit()
    _set_session_cookie(response, raw_token)
    return _auth_response(user, raw_token)


@router.post("/logout", status_code=204)
def logout(
    response: Response,
    raw_token: str = Depends(current_token),
    _: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> Response:
    record = session.scalar(
        select(ApiToken).where(ApiToken.token_hash == token_hash(raw_token))
    )
    if record is not None and record.revoked_at is None:
        record.revoked_at = datetime.now(timezone.utc)
        session.commit()
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        secure=session_cookie_secure(),
        httponly=True,
        samesite="lax",
    )
    response.status_code = 204
    return response
