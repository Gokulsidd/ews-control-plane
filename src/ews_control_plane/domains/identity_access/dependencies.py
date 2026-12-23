"""FastAPI authentication, RBAC permission, and ABAC region-scope dependencies."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import get_db_session
from ews_control_plane.core.errors import ForbiddenError, UnauthorizedError
from ews_control_plane.core.security import TokenVerifier
from ews_control_plane.domains.identity_access.models import (
    AdminRegionScope,
    AdminRole,
    AdminRoleAssignment,
    AdminRolePermission,
    AdminUser,
    User,
)

_bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class OpsPrincipal:
    """Verified internal XecTec Ops principal with RBAC roles, permissions & country scopes."""

    admin_id: uuid.UUID
    entra_oid: str
    email: str
    full_name: str
    roles: frozenset[str]
    permissions: frozenset[str]
    allowed_countries: frozenset[str]

    @property
    def is_global(self) -> bool:
        return "*" in self.allowed_countries or "super_admin" in self.roles

    @property
    def primary_role(self) -> str:
        return sorted(self.roles)[0] if self.roles else "unassigned"

    def can_access_country(self, country_code: str) -> bool:
        return self.is_global or country_code.upper() in self.allowed_countries

    def assert_country_access(self, country_code: str) -> None:
        if not self.can_access_country(country_code):
            raise ForbiddenError(
                f"Your regional scope does not permit access to country '{country_code.upper()}'.",
                code="REGION_SCOPE_FORBIDDEN",
            )


@dataclass(frozen=True)
class CustomerPrincipal:
    """Verified customer console principal."""

    user_id: uuid.UUID
    email: str
    full_name: str
    scope: str


async def _load_ops_principal(session: AsyncSession, *, entra_oid: str) -> OpsPrincipal:
    admin = (
        await session.execute(select(AdminUser).where(AdminUser.entra_oid == entra_oid))
    ).scalar_one_or_none()
    if admin is None or not admin.is_active:
        raise ForbiddenError(
            "Admin account is not registered or is deactivated.",
            code="ADMIN_NOT_ACTIVE",
        )

    role_rows = (
        await session.execute(
            select(AdminRole.id, AdminRole.code)
            .join(AdminRoleAssignment, AdminRoleAssignment.role_id == AdminRole.id)
            .where(AdminRoleAssignment.admin_user_id == admin.id)
        )
    ).all()
    role_ids = [r[0] for r in role_rows]
    role_codes = frozenset(r[1] for r in role_rows)

    permissions: set[str] = set()
    if role_ids:
        perm_rows = (
            (
                await session.execute(
                    select(AdminRolePermission.permission_code).where(
                        AdminRolePermission.role_id.in_(role_ids)
                    )
                )
            )
            .scalars()
            .all()
        )
        permissions.update(perm_rows)

    scope_rows = (
        (
            await session.execute(
                select(AdminRegionScope.country_code).where(
                    AdminRegionScope.admin_user_id == admin.id
                )
            )
        )
        .scalars()
        .all()
    )
    allowed_countries = frozenset(c.upper() for c in scope_rows)

    return OpsPrincipal(
        admin_id=admin.id,
        entra_oid=admin.entra_oid,
        email=admin.email,
        full_name=admin.full_name,
        roles=role_codes,
        permissions=frozenset(permissions),
        allowed_countries=allowed_countries,
    )


def require_ops_admin(
    permission: str | None = None,
) -> Callable[..., Coroutine[Any, Any, OpsPrincipal]]:
    """Dependency factory enforcing Entra/Dev Ops JWT + optional RBAC permission."""

    async def _dependency(
        credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
        session: AsyncSession = Depends(get_db_session),
    ) -> OpsPrincipal:
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise UnauthorizedError("Missing Bearer authorization token.")

        verifier = TokenVerifier()
        claims = verifier.verify_ops_token(credentials.credentials)
        entra_oid = str(claims.get("oid") or claims.get("sub") or "")
        if not entra_oid:
            raise UnauthorizedError("Token missing subject/oid claim.")

        principal = await _load_ops_principal(session, entra_oid=entra_oid)
        if permission is not None and permission not in principal.permissions:
            raise ForbiddenError(
                f"Missing required permission '{permission}'.",
                code="PERMISSION_DENIED",
            )
        return principal

    return _dependency


async def get_current_customer_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    session: AsyncSession = Depends(get_db_session),
) -> CustomerPrincipal:
    """Dependency verifying Customer Console session JWT."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("Missing customer Bearer authorization token.")

    verifier = TokenVerifier()
    claims = verifier.verify_customer_session_token(credentials.credentials)
    raw_sub = claims.get("sub")
    if not raw_sub:
        raise UnauthorizedError("Customer token missing subject.")

    try:
        user_uuid = uuid.UUID(str(raw_sub))
    except ValueError as exc:
        raise UnauthorizedError("Invalid customer subject UUID.") from exc

    user = (await session.execute(select(User).where(User.id == user_uuid))).scalar_one_or_none()
    if user is None or user.status != "Active":
        raise ForbiddenError("Customer user account is not active.", code="USER_INACTIVE")

    return CustomerPrincipal(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        scope=str(claims.get("scope", "console")),
    )
