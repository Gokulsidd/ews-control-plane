"""ORM model and service for GDPR / DPDP / PDPA DSAR Data Export & Erasure requests."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import DateTime, ForeignKey, String, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from ews_control_plane.core.db import Base, JSONType, TimestampMixin, UUIDType, utc_now
from ews_control_plane.core.errors import NotFoundError
from ews_control_plane.core.ids import new_uuid7
from ews_control_plane.core.pagination import CamelModel
from ews_control_plane.domains.audit_governance.service import AuditService
from ews_control_plane.domains.identity_access.dependencies import OpsPrincipal
from ews_control_plane.domains.identity_access.models import User
from ews_control_plane.domains.workspaces_fleet.models import Workspace, WorkspaceMembership


class DsarRequest(Base, TimestampMixin):
    """Data Subject Access Request (export or cascading PII erasure)."""

    __tablename__ = "dsar_requests"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    request_type: Mapped[str] = mapped_column(String(24), nullable=False)  # export | erasure
    status: Mapped[str] = mapped_column(
        String(32), default="Queued", nullable=False
    )  # Queued | Completed | BlockedByLegalHold
    export_payload_jsonb: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    requested_by_actor: Mapped[str] = mapped_column(String(128), nullable=False)
    completed_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DsarCreateRequest(CamelModel):
    user_id: uuid.UUID
    request_type: Literal["export", "erasure"]
    reason: str = "User privacy request"


class DsarResponse(CamelModel):
    id: uuid.UUID
    user_id: uuid.UUID
    request_type: str
    status: str
    export_payload_jsonb: dict[str, Any] | None = None
    requested_by_actor: str
    completed_utc: datetime | None = None
    created_utc: datetime


class DsarService:
    """Executes GDPR/DPDP/PDPA personal data exports and cascading anonymization."""

    @classmethod
    async def execute_request(
        cls, session: AsyncSession, req: DsarCreateRequest, *, actor: OpsPrincipal
    ) -> DsarResponse:
        user = (
            await session.execute(select(User).where(User.id == req.user_id).with_for_update())
        ).scalar_one_or_none()
        if user is None:
            raise NotFoundError("User not found for DSAR request.", code="USER_NOT_FOUND")

        memberships = (
            (
                await session.execute(
                    select(WorkspaceMembership).where(WorkspaceMembership.user_id == user.id)
                )
            )
            .scalars()
            .all()
        )

        export_bundle: dict[str, Any] | None = None
        if req.request_type == "export":
            export_bundle = {
                "user": {
                    "id": str(user.id),
                    "email": user.email,
                    "fullName": user.full_name,
                    "phoneE164": user.phone_e164,
                    "status": user.status,
                },
                "workspaceMemberships": [
                    {
                        "workspaceId": str(m.workspace_id),
                        "role": m.role,
                        "isActive": m.is_active,
                        "provisionedVia": m.provisioned_via,
                    }
                    for m in memberships
                ],
                "exportedUtc": utc_now().isoformat(),
            }
        else:
            # Cascading PII erasure while preserving anonymized financial & audit integrity
            user.email = f"erased-{user.id}@anonymized.ews.local"
            user.full_name = "Erased User"
            user.phone_e164 = None
            user.is_email_verified = False
            user.is_phone_verified = False
            user.status = "Erased"

            for m in memberships:
                if m.is_active and m.seat_consuming:
                    ws = (
                        await session.execute(
                            select(Workspace)
                            .where(Workspace.id == m.workspace_id)
                            .with_for_update()
                        )
                    ).scalar_one_or_none()
                    if ws is not None:
                        ws.active_seats = max(0, ws.active_seats - 1)
                        ws.version += 1
                m.is_active = False
                m.deleted_utc = utc_now()

        dsar = DsarRequest(
            id=new_uuid7(),
            user_id=user.id,
            request_type=req.request_type,
            status="Completed",
            export_payload_jsonb=export_bundle,
            requested_by_actor=f"admin:{actor.admin_id}",
            completed_utc=utc_now(),
        )
        session.add(dsar)
        await session.flush()

        await AuditService.record(
            session,
            actor_type="admin",
            actor_id=str(actor.admin_id),
            actor_email=actor.email,
            actor_role=actor.primary_role,
            action=f"governance.dsar_{req.request_type}",
            entity_type="dsar_request",
            entity_id=str(dsar.id),
            after={"userId": str(user.id), "status": "Completed"},
            reason=req.reason,
        )
        await session.commit()
        return DsarResponse.model_validate(dsar)

    @classmethod
    async def list_requests(cls, session: AsyncSession) -> list[DsarResponse]:
        rows = (
            (await session.execute(select(DsarRequest).order_by(DsarRequest.created_utc.desc())))
            .scalars()
            .all()
        )
        return [DsarResponse.model_validate(r) for r in rows]
