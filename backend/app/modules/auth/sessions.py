"""PostgreSQL-backed HttpOnly cookie session, CSRF, refresh rotation, and reuse detection."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.db.models import FacilityMembership, RefreshToken, User
from app.errors import AppError
from app.modules.auth.rbac import AuthContext
from app.modules.auth.security import create_access_token

ACCESS_COOKIE_NAME = "mednexus_access"
REFRESH_COOKIE_NAME = "mednexus_refresh"
CSRF_COOKIE_NAME = "mednexus_csrf"
CSRF_HEADER_NAME = "X-CSRF-Token"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _hash_refresh_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def set_session_cookies(
    response: Response,
    *,
    access_token: str,
    raw_refresh_token: str,
    csrf_token: str,
) -> None:
    settings = get_settings()
    secure = settings.cookie_secure
    samesite = settings.cookie_samesite
    access_max_age = settings.jwt_access_token_expire_minutes * 60
    refresh_max_age = settings.jwt_refresh_token_expire_days * 86400

    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=access_token,
        httponly=True,
        secure=secure,
        samesite=samesite,
        path="/api",
        max_age=access_max_age,
    )
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_refresh_token,
        httponly=True,
        secure=secure,
        samesite=samesite,
        path="/api/auth",
        max_age=refresh_max_age,
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        httponly=False,
        secure=secure,
        samesite=samesite,
        path="/",
        max_age=refresh_max_age,
    )


def clear_session_cookies(response: Response) -> None:
    settings = get_settings()
    secure = settings.cookie_secure
    samesite = settings.cookie_samesite
    response.delete_cookie(ACCESS_COOKIE_NAME, path="/api", secure=secure, samesite=samesite)
    response.delete_cookie(REFRESH_COOKIE_NAME, path="/api/auth", secure=secure, samesite=samesite)
    response.delete_cookie(CSRF_COOKIE_NAME, path="/", secure=secure, samesite=samesite)


def issue_session(
    db: Session,
    response: Response,
    *,
    user_id: UUID,
    email: str,
) -> str:
    """Create a fresh access JWT + PostgreSQL refresh token family and attach HttpOnly cookies."""
    settings = get_settings()
    now = _utcnow()
    access_token = create_access_token(user_id=user_id, email=email)
    raw_refresh = secrets.token_urlsafe(48)
    csrf_token = secrets.token_urlsafe(32)

    db.add(
        RefreshToken(
            user_id=user_id,
            family_id=uuid.uuid4(),
            token_hash=_hash_refresh_token(raw_refresh),
            issued_at=now,
            expires_at=now + timedelta(days=settings.jwt_refresh_token_expire_days),
        )
    )
    db.commit()

    set_session_cookies(
        response,
        access_token=access_token,
        raw_refresh_token=raw_refresh,
        csrf_token=csrf_token,
    )
    return access_token


def rotate_refresh_session(
    db: Session,
    response: Response,
    raw_refresh_token: str | None,
) -> tuple[str, AuthContext]:
    """Atomically rotate a refresh token with row locking and token-family reuse detection."""
    if not raw_refresh_token:
        clear_session_cookies(response)
        raise AppError(
            status_code=401,
            code="MISSING_REFRESH_TOKEN",
            message="Refresh token was not provided.",
        )

    settings = get_settings()
    now = _utcnow()
    token_hash = _hash_refresh_token(raw_refresh_token)

    row = db.scalar(
        select(RefreshToken)
        .where(RefreshToken.token_hash == token_hash)
        .with_for_update(of=RefreshToken)
    )
    if row is None:
        clear_session_cookies(response)
        raise AppError(
            status_code=401,
            code="INVALID_REFRESH_TOKEN",
            message="Refresh token is invalid.",
        )

    # Refresh token reuse detection: presenting an already-revoked token compromises the family
    if row.revoked_at is not None:
        db.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == row.family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        db.commit()
        clear_session_cookies(response)
        raise AppError(
            status_code=401,
            code="REFRESH_TOKEN_REUSE_DETECTED",
            message="Refresh token reuse detected; session family has been revoked.",
        )

    if row.expires_at <= now:
        row.revoked_at = now
        db.commit()
        clear_session_cookies(response)
        raise AppError(
            status_code=401,
            code="REFRESH_TOKEN_EXPIRED",
            message="Refresh token has expired. Please sign in again.",
        )

    user = db.scalar(
        select(User)
        .options(selectinload(User.memberships).selectinload(FacilityMembership.facility))
        .where(User.id == row.user_id)
    )
    if user is None or not user.active:
        db.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == row.family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        db.commit()
        clear_session_cookies(response)
        raise AppError(
            status_code=401,
            code="INACTIVE_USER",
            message="User account is inactive or no longer exists.",
        )

    # Rotate atomically inside the locked transaction
    new_raw_refresh = secrets.token_urlsafe(48)
    new_csrf = secrets.token_urlsafe(32)
    new_row = RefreshToken(
        user_id=user.id,
        family_id=row.family_id,
        token_hash=_hash_refresh_token(new_raw_refresh),
        issued_at=now,
        expires_at=now + timedelta(days=settings.jwt_refresh_token_expire_days),
    )
    db.add(new_row)
    db.flush()

    row.revoked_at = now
    row.replaced_by_id = new_row.id
    db.commit()

    access_token = create_access_token(user_id=user.id, email=user.email)
    set_session_cookies(
        response,
        access_token=access_token,
        raw_refresh_token=new_raw_refresh,
        csrf_token=new_csrf,
    )
    ctx = AuthContext(user=user, memberships=list(user.memberships))
    return access_token, ctx


def revoke_refresh_session(
    db: Session,
    response: Response,
    raw_refresh_token: str | None,
) -> None:
    """Revoke the entire refresh token family on logout and clear all session cookies."""
    now = _utcnow()
    if raw_refresh_token:
        token_hash = _hash_refresh_token(raw_refresh_token)
        row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
        if row is not None:
            db.execute(
                update(RefreshToken)
                .where(RefreshToken.family_id == row.family_id, RefreshToken.revoked_at.is_(None))
                .values(revoked_at=now)
            )
            db.commit()
    clear_session_cookies(response)
