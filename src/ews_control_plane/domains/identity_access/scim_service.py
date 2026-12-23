"""SCIM 2.0 (RFC 7644) provisioning service with transactional seat-cap locking."""

from __future__ import annotations

import secrets
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import utc_now
from ews_control_plane.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UnauthorizedError,
)
from ews_control_plane.core.ids import new_uuid7
from ews_control_plane.core.pagination import CamelModel
from ews_control_plane.core.security import normalize_email, sha256_bytes
from ews_control_plane.domains.audit_governance.service import AuditService
from ews_control_plane.domains.catalog_cpq.models import RegionCell
from ews_control_plane.domains.events_outbox.service import OutboxService
from ews_control_plane.domains.identity_access.models import User
from ews_control_plane.domains.identity_access.scim_models import ScimDirectory
from ews_control_plane.domains.workspaces_fleet.models import Workspace, WorkspaceMembership

SCIM_USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"
SCIM_LIST_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:ListResponse"


class ScimTokenCreateResponse(CamelModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    token_prefix: str
    raw_token: str
    is_active: bool


class ScimTokenSummaryResponse(CamelModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    token_prefix: str
    is_active: bool
    last_sync_utc: Any | None = None
    created_utc: Any


class ScimService:
    """Manages SCIM 2.0 tokens and RFC 7644 User lifecycle synced to regional Outbox."""

    @staticmethod
    def _format_scim_user(user: User, membership: WorkspaceMembership) -> dict[str, Any]:
        return {
            "schemas": [SCIM_USER_SCHEMA],
            "id": str(user.id),
            "externalId": membership.scim_external_id,
            "userName": user.email,
            "name": {"formatted": user.full_name},
            "emails": [{"value": user.email, "primary": True}],
            "active": membership.is_active,
            "meta": {"resourceType": "User"},
        }

    @classmethod
    async def create_token(
        cls,
        session: AsyncSession,
        *,
        workspace_id: uuid.UUID,
        actor_type: str,
        actor_id: str,
        actor_email: str,
    ) -> ScimTokenCreateResponse:
        ws = (
            await session.execute(
                select(Workspace).where(
                    Workspace.id == workspace_id, Workspace.deleted_utc.is_(None)
                )
            )
        ).scalar_one_or_none()
        if ws is None:
            raise NotFoundError("Workspace not found.", code="WORKSPACE_NOT_FOUND")

        raw = f"ews_scim_{secrets.token_urlsafe(32)}"
        prefix = raw[:16]
        directory = ScimDirectory(
            id=new_uuid7(),
            organization_id=ws.organization_id,
            workspace_id=ws.id,
            token_prefix=prefix,
            token_hash=sha256_bytes(raw),
            is_active=True,
        )
        session.add(directory)
        await session.flush()

        await AuditService.record(
            session,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_email=actor_email,
            action="scim.token_created",
            entity_type="scim_directory",
            entity_id=str(directory.id),
            after={"workspaceId": str(ws.id), "tokenPrefix": prefix},
        )
        await session.commit()
        return ScimTokenCreateResponse(
            id=directory.id,
            workspace_id=ws.id,
            token_prefix=prefix,
            raw_token=raw,
            is_active=True,
        )

    @classmethod
    async def list_tokens(
        cls, session: AsyncSession, *, workspace_id: uuid.UUID
    ) -> list[ScimTokenSummaryResponse]:
        rows = (
            (
                await session.execute(
                    select(ScimDirectory)
                    .where(ScimDirectory.workspace_id == workspace_id)
                    .order_by(ScimDirectory.created_utc.desc())
                )
            )
            .scalars()
            .all()
        )
        return [ScimTokenSummaryResponse.model_validate(r) for r in rows]

    @classmethod
    async def authenticate_scim_token(cls, session: AsyncSession, raw_token: str) -> ScimDirectory:
        token_hash = sha256_bytes(raw_token.strip())
        directory = (
            await session.execute(
                select(ScimDirectory).where(
                    ScimDirectory.token_hash == token_hash,
                    ScimDirectory.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if directory is None:
            raise UnauthorizedError(
                "Invalid or revoked SCIM bearer token.", code="INVALID_SCIM_TOKEN"
            )
        directory.last_sync_utc = utc_now()
        return directory

    @classmethod
    async def list_users(
        cls,
        session: AsyncSession,
        *,
        directory: ScimDirectory,
        user_name_filter: str | None = None,
    ) -> dict[str, Any]:
        stmt = (
            select(WorkspaceMembership, User)
            .join(User, User.id == WorkspaceMembership.user_id)
            .where(
                WorkspaceMembership.workspace_id == directory.workspace_id,
                WorkspaceMembership.deleted_utc.is_(None),
            )
        )
        if user_name_filter:
            stmt = stmt.where(User.email == normalize_email(user_name_filter))
        rows = (await session.execute(stmt)).all()
        resources = [cls._format_scim_user(u, m) for m, u in rows]
        return {
            "schemas": [SCIM_LIST_SCHEMA],
            "totalResults": len(resources),
            "startIndex": 1,
            "itemsPerPage": len(resources),
            "Resources": resources,
        }

    @classmethod
    async def provision_user(
        cls, session: AsyncSession, *, directory: ScimDirectory, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """SCIM POST /scim/v2/Users with row-locked seat enforcement."""
        ws = (
            await session.execute(
                select(Workspace).where(Workspace.id == directory.workspace_id).with_for_update()
            )
        ).scalar_one()

        raw_email = payload.get("userName") or ((payload.get("emails") or [{}])[0].get("value"))
        if not raw_email:
            raise ConflictError("SCIM payload missing userName/email.", code="SCIM_INVALID_PAYLOAD")
        email = normalize_email(str(raw_email))

        name_obj = payload.get("name") or {}
        full_name = (
            name_obj.get("formatted")
            or f"{name_obj.get('givenName', '')} {name_obj.get('familyName', '')}".strip()
            or email.split("@")[0]
        )
        active = bool(payload.get("active", True))
        ext_id = payload.get("externalId")

        user = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
        if user is None:
            user = User(
                id=new_uuid7(),
                email=email,
                full_name=full_name,
                is_email_verified=True,
                status="Active",
            )
            session.add(user)
            await session.flush()

        existing = (
            await session.execute(
                select(WorkspaceMembership).where(
                    WorkspaceMembership.workspace_id == ws.id,
                    WorkspaceMembership.user_id == user.id,
                    WorkspaceMembership.deleted_utc.is_(None),
                )
            )
        ).scalar_one_or_none()

        if existing is None:
            if active and ws.active_seats >= ws.seat_limit:
                raise ForbiddenError(
                    f"SCIM seat limit reached ({ws.active_seats}/{ws.seat_limit}).",
                    code="SEAT_LIMIT_REACHED",
                )
            membership = WorkspaceMembership(
                id=new_uuid7(),
                workspace_id=ws.id,
                user_id=user.id,
                scim_external_id=str(ext_id) if ext_id else None,
                role="member",
                seat_consuming=True,
                is_active=active,
                provisioned_via="scim",
            )
            session.add(membership)
            if active:
                ws.active_seats += 1
                ws.version += 1
        else:
            membership = existing
            if not membership.is_active and active:
                if ws.active_seats >= ws.seat_limit:
                    raise ForbiddenError(
                        f"SCIM seat limit reached ({ws.active_seats}/{ws.seat_limit}).",
                        code="SEAT_LIMIT_REACHED",
                    )
                ws.active_seats += 1
                ws.version += 1
            elif membership.is_active and not active:
                ws.active_seats = max(0, ws.active_seats - 1)
                ws.version += 1
            membership.is_active = active
            if ext_id:
                membership.scim_external_id = str(ext_id)

        await session.flush()
        cell = (
            await session.execute(select(RegionCell).where(RegionCell.id == ws.region_cell_id))
        ).scalar_one()
        action = "upserted" if active else "deactivated"
        await OutboxService.enqueue(
            session,
            subject=f"ews.v1.memberships.{cell.cell_code}.{action}",
            aggregate_type="workspace_membership",
            aggregate_id=str(membership.id),
            event_type=f"ews.membership.{action}.v1",
            data={
                "workspaceId": str(ws.id),
                "userId": str(user.id),
                "email": user.email,
                "isActive": active,
                "via": "scim",
            },
        )
        await AuditService.record(
            session,
            actor_type="system",
            actor_id=f"scim:{directory.token_prefix}",
            action=f"scim.user_{action}",
            entity_type="workspace_membership",
            entity_id=str(membership.id),
            after={"email": user.email, "active": active, "activeSeats": ws.active_seats},
        )
        await session.commit()
        return cls._format_scim_user(user, membership)

    @classmethod
    async def patch_user(
        cls,
        session: AsyncSession,
        *,
        directory: ScimDirectory,
        user_id: uuid.UUID,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """SCIM PATCH /scim/v2/Users/{id} supporting Entra/Okta instant offboarding."""
        ws = (
            await session.execute(
                select(Workspace).where(Workspace.id == directory.workspace_id).with_for_update()
            )
        ).scalar_one()

        row = (
            await session.execute(
                select(WorkspaceMembership, User)
                .join(User, User.id == WorkspaceMembership.user_id)
                .where(
                    WorkspaceMembership.workspace_id == ws.id,
                    WorkspaceMembership.user_id == user_id,
                    WorkspaceMembership.deleted_utc.is_(None),
                )
            )
        ).first()
        if row is None:
            raise NotFoundError("SCIM user not found in workspace.", code="SCIM_USER_NOT_FOUND")
        membership, user = row

        desired_active = membership.is_active
        for op in payload.get("Operations", []):
            path = str(op.get("path", "")).lower()
            val = op.get("value")
            if path == "active":
                desired_active = bool(val)
            elif isinstance(val, dict) and "active" in val:
                desired_active = bool(val["active"])

        if membership.is_active != desired_active:
            if desired_active:
                if membership.seat_consuming and ws.active_seats >= ws.seat_limit:
                    raise ForbiddenError(
                        f"SCIM seat limit reached ({ws.active_seats}/{ws.seat_limit}).",
                        code="SEAT_LIMIT_REACHED",
                    )
                if membership.seat_consuming:
                    ws.active_seats += 1
            elif membership.seat_consuming:
                ws.active_seats = max(0, ws.active_seats - 1)
            membership.is_active = desired_active
            ws.version += 1

            cell = (
                await session.execute(select(RegionCell).where(RegionCell.id == ws.region_cell_id))
            ).scalar_one()
            ev = "upserted" if desired_active else "deactivated"
            await OutboxService.enqueue(
                session,
                subject=f"ews.v1.memberships.{cell.cell_code}.{ev}",
                aggregate_type="workspace_membership",
                aggregate_id=str(membership.id),
                event_type=f"ews.membership.{ev}.v1",
                data={"workspaceId": str(ws.id), "email": user.email, "isActive": desired_active},
            )
            await AuditService.record(
                session,
                actor_type="system",
                actor_id=f"scim:{directory.token_prefix}",
                action=f"scim.user_{ev}",
                entity_type="workspace_membership",
                entity_id=str(membership.id),
                after={
                    "email": user.email,
                    "active": desired_active,
                    "activeSeats": ws.active_seats,
                },
            )
            await session.commit()

        return cls._format_scim_user(user, membership)
