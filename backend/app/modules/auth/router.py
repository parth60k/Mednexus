"""Authentication endpoints: POST /api/auth/login and GET /api/auth/me."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.contracts.schemas import LoginRequest, LoginResponse, UserProfile
from app.db.models import FacilityMembership, User
from app.db.session import get_db
from app.errors import AppError
from app.modules.auth.rbac import AuthContext, get_current_user
from app.modules.auth.security import create_access_token, verify_password

router = APIRouter(prefix="/auth", tags=["Auth"])


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> LoginResponse:
    stmt = (
        select(User)
        .options(selectinload(User.memberships).selectinload(FacilityMembership.facility))
        .where(User.email == payload.email.lower())
    )
    user = db.scalar(stmt)
    if user is None or not user.active or not verify_password(payload.password, user.password_hash):
        raise AppError(
            status_code=401,
            code="INVALID_CREDENTIALS",
            message="Invalid email or password.",
        )

    ctx = AuthContext(user=user, memberships=list(user.memberships))
    token = create_access_token(user_id=user.id, email=user.email)
    return LoginResponse(access_token=token, token_type="bearer", user=ctx.to_user_profile())


@router.get("/me", response_model=UserProfile)
def me(ctx: AuthContext = Depends(get_current_user)) -> UserProfile:
    return ctx.to_user_profile()
