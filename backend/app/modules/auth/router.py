"""Authentication endpoints: POST /api/auth/login (DB rate-limited) and GET /api/auth/me."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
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
    create_access_token,
    verify_password,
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
    token = create_access_token(user_id=user.id, email=user.email)
    return LoginResponse(access_token=token, token_type="bearer", user=ctx.to_user_profile())


@router.get("/me", response_model=UserProfile)
def me(ctx: AuthContext = Depends(get_current_user)) -> UserProfile:
    return ctx.to_user_profile()
