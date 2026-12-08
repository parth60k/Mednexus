"""Backend-authoritative RBAC and facility-scoping helpers."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.contracts.schemas import FacilityMembership as FacilityMembershipSchema
from app.contracts.schemas import UserProfile, UserRole
from app.db.models import Facility, FacilityMembership, User
from app.db.session import get_db
from app.errors import AppError
from app.modules.auth.security import decode_access_token

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class AuthContext:
    user: User
    memberships: list[FacilityMembership]

    @property
    def active_memberships(self) -> list[FacilityMembership]:
        return [m for m in self.memberships if m.active]

    @property
    def facility_roles(self) -> dict[UUID, UserRole]:
        return {m.facility_id: UserRole(m.role) for m in self.active_memberships}

    @property
    def all_roles(self) -> set[UserRole]:
        return {UserRole(m.role) for m in self.active_memberships}

    @property
    def primary_role(self) -> str:
        if UserRole.ADMINISTRATOR in self.all_roles:
            return UserRole.ADMINISTRATOR.value
        if UserRole.NETWORK_COORDINATOR in self.all_roles:
            return UserRole.NETWORK_COORDINATOR.value
        if self.active_memberships:
            return self.active_memberships[0].role
        return "unassigned"

    def is_admin(self) -> bool:
        return UserRole.ADMINISTRATOR in self.all_roles

    def is_network_coordinator(self) -> bool:
        return self.user.is_network_wide and UserRole.NETWORK_COORDINATOR in self.all_roles

    def is_network_scoped(self) -> bool:
        # Network-wide visibility is strictly restricted to administrator or network_coordinator.
        return self.is_admin() or self.is_network_coordinator()

    def role_for_facility(self, facility_id: UUID) -> UserRole | None:
        return self.facility_roles.get(facility_id)

    def has_facility_access(
        self,
        facility_id: UUID,
        allowed_roles: Iterable[UserRole] | None = None,
    ) -> bool:
        if self.is_admin():
            return True
        if allowed_roles is None:
            return self.is_network_scoped() or facility_id in self.facility_roles

        allowed_set = set(allowed_roles)
        if self.is_network_coordinator() and UserRole.NETWORK_COORDINATOR in allowed_set:
            return True
        role = self.facility_roles.get(facility_id)
        return role is not None and role in allowed_set

    def require_facility_access(
        self,
        facility_id: UUID,
        allowed_roles: Iterable[UserRole] | None = None,
    ) -> None:
        if not self.has_facility_access(facility_id, allowed_roles):
            raise AppError(
                status_code=403,
                code="FORBIDDEN_FACILITY_SCOPE",
                message=(
                    "You do not have permission to perform this action for the requested facility."
                ),
                details={"facility_id": str(facility_id)},
            )

    def get_scoped_facility_ids(self, db: Session) -> list[UUID]:
        if self.is_network_scoped():
            rows = db.scalars(select(Facility.id)).all()
            return list(rows)
        return list(self.facility_roles.keys())

    def to_user_profile(self) -> UserProfile:
        return UserProfile(
            id=self.user.id,
            email=self.user.email,
            full_name=self.user.full_name,
            is_network_wide=self.user.is_network_wide,
            memberships=[
                FacilityMembershipSchema(
                    facility_id=m.facility_id,
                    facility_name=m.facility.name,
                    role=UserRole(m.role),
                    active=m.active,
                )
                for m in self.memberships
            ],
        )


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> AuthContext:
    raw_token: str | None = None
    if credentials is not None and credentials.credentials:
        raw_token = credentials.credentials
    else:
        raw_token = request.cookies.get("mednexus_access")

    if not raw_token:
        raise AppError(
            status_code=401,
            code="UNAUTHORIZED",
            message="Authentication credentials were not provided.",
        )

    try:
        payload = decode_access_token(raw_token)
        user_id = UUID(str(payload["sub"]))
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise AppError(
            status_code=401,
            code="INVALID_TOKEN",
            message="Authentication token is invalid or expired.",
        ) from exc

    stmt = (
        select(User)
        .options(selectinload(User.memberships).selectinload(FacilityMembership.facility))
        .where(User.id == user_id)
    )
    user = db.scalar(stmt)
    if user is None or not user.active:
        raise AppError(
            status_code=401,
            code="INACTIVE_USER",
            message="User account is inactive or no longer exists.",
        )

    return AuthContext(user=user, memberships=list(user.memberships))
