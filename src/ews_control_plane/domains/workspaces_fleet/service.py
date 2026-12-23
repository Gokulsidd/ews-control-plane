"""Workspace Fleet service with residency pinning and transactional seat-cap locking."""

from __future__ import annotations

import re
import secrets
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.errors import BadRequestError, ConflictError, NotFoundError
from ews_control_plane.core.ids import new_uuid7
from ews_control_plane.core.security import normalize_email
from ews_control_plane.domains.audit_governance.service import AuditService
from ews_control_plane.domains.catalog_cpq.models import RegionCell
from ews_control_plane.domains.events_outbox.service import OutboxService
from ews_control_plane.domains.identity_access.dependencies import OpsPrincipal
from ews_control_plane.domains.identity_access.models import User
from ews_control_plane.domains.organizations.models import Organization
from ews_control_plane.domains.workspaces_fleet.models import (
    ProvisioningStepLog,
    Workspace,
    WorkspaceMembership,
)
from ews_control_plane.domains.workspaces_fleet.schemas import (
    MemberAddRequest,
    ProvisioningStepResponse,
    WorkspaceMemberResponse,
    WorkspaceResponse,
)


def slugify_workspace(raw: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", raw.strip().lower()).strip("-")
    base = cleaned[:48] or "workspace"
    if len(base) < 3:
        base = f"{base}-ws"
    return base


class WorkspaceService:
    """Manages residency-pinned Workspaces and seat-locked memberships."""

    @staticmethod
    def _generate_code() -> str:
        return f"WS-{secrets.token_hex(4).upper()}"

    @classmethod
    async def to_response(
        cls,
        session: AsyncSession,
        ws: Workspace,
        *,
        include_steps: bool = False,
    ) -> WorkspaceResponse:
        steps: list[ProvisioningStepResponse] = []
        if include_steps:
            step_rows = (
                (
                    await session.execute(
                        select(ProvisioningStepLog)
                        .where(ProvisioningStepLog.workspace_id == ws.id)
                        .order_by(ProvisioningStepLog.step_order.asc())
                    )
                )
                .scalars()
                .all()
            )
            steps = [ProvisioningStepResponse.model_validate(s) for s in step_rows]

        return WorkspaceResponse(
            id=ws.id,
            workspace_code=ws.workspace_code,
            organization_id=ws.organization_id,
            environment=ws.environment,
            deployment_model=ws.deployment_model,
            region_cell_id=ws.region_cell_id,
            residency_zone=ws.residency_zone,
            slug=ws.slug,
            workspace_url=ws.workspace_url,
            external_dp_workspace_id=ws.external_dp_workspace_id,
            status=ws.status,
            active_seats=ws.active_seats,
            seat_limit=ws.seat_limit,
            available_seats=max(0, ws.seat_limit - ws.active_seats),
            version=ws.version,
            created_utc=ws.created_utc,
            provisioned_utc=ws.provisioned_utc,
            provisioning_steps=steps,
        )

    @classmethod
    async def create_workspace_record(
        cls,
        session: AsyncSession,
        *,
        org_id: uuid.UUID,
        slug: str,
        cell_code: str,
        residency_zone: str,
        environment: str = "production",
        deployment_model: str = "cloud_shared",
        seat_limit: int = 1,
        actor_type: str,
        actor_id: str,
        actor_email: str | None = None,
    ) -> tuple[Workspace, RegionCell]:
        """Validate cell capacity & residency zone, then insert Queued Workspace."""
        cell = (
            await session.execute(
                select(RegionCell).where(RegionCell.cell_code == cell_code.strip().lower())
            )
        ).scalar_one_or_none()
        if cell is None:
            raise NotFoundError(f"Region cell '{cell_code}' not found.", code="CELL_NOT_FOUND")
        if not cell.is_accepting_new or cell.health_status != "Healthy":
            raise ConflictError(
                f"Region cell '{cell.cell_code}' is not accepting new workspaces.",
                code="CELL_NOT_ACCEPTING",
            )
        if cell.active_workspaces >= cell.max_workspaces:
            raise ConflictError(
                f"Region cell '{cell.cell_code}' has reached capacity.",
                code="CELL_CAPACITY_FULL",
            )

        requested_zone = residency_zone.strip().upper()
        if cell.residency_zone.upper() != requested_zone:
            raise BadRequestError(
                f"Residency zone mismatch: cell '{cell.cell_code}' is pinned to "
                f"'{cell.residency_zone}', not '{requested_zone}'.",
                code="RESIDENCY_ZONE_MISMATCH",
            )

        normalized_slug = slug.strip().lower()
        existing_slug = (
            await session.execute(select(Workspace).where(Workspace.slug == normalized_slug))
        ).scalar_one_or_none()
        if existing_slug is not None:
            raise ConflictError(
                f"Workspace slug '{normalized_slug}' is already taken.",
                code="WORKSPACE_SLUG_TAKEN",
            )

        ws = Workspace(
            id=new_uuid7(),
            workspace_code=cls._generate_code(),
            organization_id=org_id,
            environment=environment,
            deployment_model=deployment_model,
            region_cell_id=cell.id,
            residency_zone=cell.residency_zone,
            slug=normalized_slug,
            status="Queued",
            active_seats=0,
            seat_limit=seat_limit,
        )
        session.add(ws)
        await session.flush()

        await AuditService.record(
            session,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_email=actor_email,
            action="workspace.created",
            entity_type="workspace",
            entity_id=str(ws.id),
            after={
                "workspaceCode": ws.workspace_code,
                "slug": ws.slug,
                "cellCode": cell.cell_code,
                "residencyZone": ws.residency_zone,
            },
        )
        return ws, cell

    @classmethod
    async def add_member(
        cls,
        session: AsyncSession,
        *,
        workspace_id: uuid.UUID,
        req: MemberAddRequest,
        actor_type: str,
        actor_id: str,
        actor_email: str | None = None,
        provisioned_via: str = "manual",
        commit: bool = True,
    ) -> WorkspaceMemberResponse:
        """Add a member under row-level Workspace lock, strictly enforcing seat_limit."""
        ws = (
            await session.execute(
                select(Workspace)
                .where(Workspace.id == workspace_id, Workspace.deleted_utc.is_(None))
                .with_for_update()
            )
        ).scalar_one_or_none()
        if ws is None:
            raise NotFoundError("Workspace not found.", code="WORKSPACE_NOT_FOUND")
        if ws.status not in ("Active", "Provisioning", "Queued"):
            raise ConflictError(
                f"Cannot add members while workspace status is '{ws.status}'.",
                code="WORKSPACE_NOT_ACTIVE",
            )

        email = normalize_email(str(req.email))
        user = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
        if user is None:
            user = User(
                id=new_uuid7(),
                email=email,
                full_name=req.full_name,
                is_email_verified=False,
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
        if existing is not None:
            raise ConflictError(
                f"User '{email}' is already a member of this workspace.",
                code="MEMBER_ALREADY_EXISTS",
            )

        if req.seat_consuming and ws.active_seats >= ws.seat_limit:
            raise ConflictError(
                f"Seat limit reached ({ws.active_seats}/{ws.seat_limit}). "
                "Upgrade seats or deactivate another user first.",
                code="SEAT_LIMIT_REACHED",
            )

        membership = WorkspaceMembership(
            id=new_uuid7(),
            workspace_id=ws.id,
            user_id=user.id,
            role=req.role,
            seat_consuming=req.seat_consuming,
            is_active=True,
            provisioned_via=provisioned_via,
        )
        session.add(membership)
        if req.seat_consuming:
            ws.active_seats += 1
            ws.version += 1
        await session.flush()

        cell = (
            await session.execute(select(RegionCell).where(RegionCell.id == ws.region_cell_id))
        ).scalar_one()

        await OutboxService.enqueue(
            session,
            subject=f"ews.v1.memberships.{cell.cell_code}.upserted",
            aggregate_type="workspace_membership",
            aggregate_id=str(membership.id),
            event_type="ews.membership.upserted.v1",
            data={
                "workspaceId": str(ws.id),
                "externalWorkspaceId": ws.external_dp_workspace_id,
                "userId": str(user.id),
                "email": user.email,
                "role": membership.role,
                "isActive": True,
                "activeSeats": ws.active_seats,
                "seatLimit": ws.seat_limit,
            },
        )
        await AuditService.record(
            session,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_email=actor_email,
            action="workspace.member_added",
            entity_type="workspace_membership",
            entity_id=str(membership.id),
            after={
                "email": user.email,
                "role": membership.role,
                "seatConsuming": req.seat_consuming,
            },
        )
        if commit:
            await session.commit()

        return WorkspaceMemberResponse(
            id=membership.id,
            workspace_id=ws.id,
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=membership.role,
            seat_consuming=membership.seat_consuming,
            is_active=membership.is_active,
            provisioned_via=membership.provisioned_via,
            created_utc=membership.created_utc,
        )

    @classmethod
    async def list_members(
        cls, session: AsyncSession, *, workspace_id: uuid.UUID
    ) -> list[WorkspaceMemberResponse]:
        rows = (
            await session.execute(
                select(WorkspaceMembership, User)
                .join(User, User.id == WorkspaceMembership.user_id)
                .where(
                    WorkspaceMembership.workspace_id == workspace_id,
                    WorkspaceMembership.deleted_utc.is_(None),
                )
                .order_by(WorkspaceMembership.created_utc.asc())
            )
        ).all()
        return [
            WorkspaceMemberResponse(
                id=m.id,
                workspace_id=m.workspace_id,
                user_id=u.id,
                email=u.email,
                full_name=u.full_name,
                role=m.role,
                seat_consuming=m.seat_consuming,
                is_active=m.is_active,
                provisioned_via=m.provisioned_via,
                created_utc=m.created_utc,
            )
            for m, u in rows
        ]

    @classmethod
    async def list_org_workspaces(
        cls, session: AsyncSession, *, org_id: uuid.UUID
    ) -> list[WorkspaceResponse]:
        rows = (
            (
                await session.execute(
                    select(Workspace)
                    .where(Workspace.organization_id == org_id, Workspace.deleted_utc.is_(None))
                    .order_by(Workspace.created_utc.desc())
                )
            )
            .scalars()
            .all()
        )
        return [await cls.to_response(session, w, include_steps=True) for w in rows]

    @classmethod
    async def list_fleet_for_ops(
        cls, session: AsyncSession, *, principal: OpsPrincipal
    ) -> list[WorkspaceResponse]:
        stmt = (
            select(Workspace)
            .join(Organization, Organization.id == Workspace.organization_id)
            .where(Workspace.deleted_utc.is_(None))
            .order_by(Workspace.created_utc.desc())
        )
        if not principal.is_global:
            stmt = stmt.where(Organization.country_code.in_(principal.allowed_countries))
        rows = (await session.execute(stmt)).scalars().all()
        return [await cls.to_response(session, w, include_steps=False) for w in rows]
