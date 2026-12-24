"""Password and session-token security helpers."""

from __future__ import annotations

import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.errors import AppError
from app.models import ApiToken, User


SESSION_COOKIE_NAME = "twiggy_session"
SESSION_TOKEN_TTL = timedelta(days=7)
password_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    if not password_hash:
        return False
    try:
        return password_hasher.verify(password_hash, password)
    except (InvalidHashError, VerificationError, VerifyMismatchError):
        return False


def generate_token() -> str:
    """Generate a token which must never be logged or persisted in raw form."""

    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session_token(
    session: Session,
    user: User,
    *,
    expires_in: timedelta = SESSION_TOKEN_TTL,
) -> str:
    return create_api_token(
        session,
        user,
        kind="session",
        expires_in=expires_in,
    )


def create_api_token(
    session: Session,
    user: User,
    *,
    kind: str,
    expires_in: timedelta,
    issued_at: datetime | None = None,
) -> str:
    issued_at = issued_at or datetime.now(timezone.utc)
    raw_token = generate_token()
    session.add(
        ApiToken(
            user_id=user.id,
            token_hash=token_hash(raw_token),
            kind=kind,
            created_at=issued_at,
            expires_at=issued_at + expires_in,
        )
    )
    return raw_token


def _is_expired(expires_at: datetime | None) -> bool:
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at <= datetime.now(timezone.utc)


def user_from_token(session: Session, raw_token: str) -> User | None:
    record = session.scalar(
        select(ApiToken).where(ApiToken.token_hash == token_hash(raw_token))
    )
    if record is None or record.revoked_at is not None or _is_expired(record.expires_at):
        return None
    return session.get(User, record.user_id)


def _presented_token(request: Request, authorization: str | None) -> str:
    if authorization:
        scheme, separator, credentials = authorization.partition(" ")
        if scheme.lower() == "bearer" and separator and credentials.strip():
            return credentials.strip()
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_token:
        return cookie_token
    raise AppError(
        "authentication_required",
        "Authentication is required.",
        "Provide a valid bearer token or sign in.",
        status_code=401,
    )


def current_token(
    request: Request,
    authorization: str | None = Header(default=None),
) -> str:
    return _presented_token(request, authorization)


def current_user(
    raw_token: str = Depends(current_token),
    session: Session = Depends(get_db),
) -> User:
    user = user_from_token(session, raw_token)
    if user is None:
        raise AppError(
            "invalid_authentication",
            "Authentication failed.",
            "Sign in again with valid credentials.",
            status_code=401,
        )
    return user


def session_cookie_secure() -> bool:
    return os.environ.get("SESSION_COOKIE_SECURE", "false").lower() in {
        "1", "true", "yes", "on"
    }
