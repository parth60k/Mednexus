"""Authentication endpoints: login, HttpOnly cookie refresh rotation, logout, and /me."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.contracts.schemas import LoginRequest, LoginResponse, UserProfile
from app.db.models import FacilityMembership, User
from app.db.session import get_db
from app.errors import AppError
from app.modules.auth.rate_limit import login_rate_limiter
from app.modules.auth.rbac import AuthContext, get_current_user
from app.modules.auth.security import (
    DUMMY_PASSWORD_HASH,
    verify_password,
)
from app.modules.auth.sessions import (
    REFRESH_COOKIE_NAME,
    issue_session,
    revoke_refresh_session,
    rotate_refresh_session,
)

router = APIRouter(prefix="/auth", tags=["Auth"])


def _extract_client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


@router.post("/login", response_model=LoginResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> LoginResponse:
    client_ip = _extract_client_ip(request)
    email = payload.email.lower()

    allowed, retry_after = login_rate_limiter.check_allowed(db, client_ip, email)
    if not allowed:
        raise AppError(
            status_code=429,
            code="RATE_LIMIT_EXCEEDED",
            message="Too many failed login attempts. Please wait and try again.",
            details={"retry_after_seconds": retry_after},
            headers={"Retry-After": str(retry_after)},
        )

    stmt = (
        select(User)
        .options(selectinload(User.memberships).selectinload(FacilityMembership.facility))
        .where(User.email == email)
    )
    user = db.scalar(stmt)

    # Always run bcrypt verification (against dummy hash if user missing) to avoid timing disclosure
    candidate_hash = user.password_hash if user is not None else DUMMY_PASSWORD_HASH
    password_ok = verify_password(payload.password, candidate_hash)

    if user is None or not user.active or not password_ok:
        login_rate_limiter.record_failure(db, client_ip, email)
        raise AppError(
            status_code=401,
            code="INVALID_CREDENTIALS",
            message="Invalid email or password.",
        )

    login_rate_limiter.record_success(db, client_ip, email)
    ctx = AuthContext(user=user, memberships=list(user.memberships))
    token = issue_session(db, response, user_id=user.id, email=user.email)
    return LoginResponse(access_token=token, token_type="bearer", user=ctx.to_user_profile())


@router.post("/refresh", response_model=LoginResponse)
def refresh(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> LoginResponse:
    raw_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    token, ctx = rotate_refresh_session(db, response, raw_refresh)
    return LoginResponse(access_token=token, token_type="bearer", user=ctx.to_user_profile())


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    raw_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    revoke_refresh_session(db, response, raw_refresh)
    return {"status": "logged_out"}


@router.get("/me", response_model=UserProfile)
def me(ctx: AuthContext = Depends(get_current_user)) -> UserProfile:
    return ctx.to_user_profile()
