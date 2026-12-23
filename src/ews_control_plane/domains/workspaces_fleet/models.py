"""ORM models for Multi-Region Workspaces, Memberships, and Provisioning Saga Step Logs."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ews_control_plane.core.db import (
    Base,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDType,
    VersionedMixin,
    ci_text,
    utc_now,
)
from ews_control_plane.core.ids import new_uuid7


class Workspace(Base, TimestampMixin, VersionedMixin, SoftDeleteMixin):
    """Residency-pinned DMS tenant instance belonging to an Organization."""

    __tablename__ = "workspaces"
    __table_args__ = (
        Index("ix_workspaces_org_status", "organization_id", "status"),
        Index("ix_workspaces_cell_status", "region_cell_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    workspace_code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    environment: Mapped[str] = mapped_column(
        String(24), default="production", nullable=False
    )  # production | sandbox | uat
    deployment_model: Mapped[str] = mapped_column(
        String(32), default="cloud_shared", nullable=False
    )  # cloud_shared | dedicated_cloud | on_premises
    region_cell_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("region_cells.id", ondelete="RESTRICT"), nullable=False
    )
    residency_zone: Mapped[str] = mapped_column(String(32), nullable=False)
    slug: Mapped[str] = mapped_column(ci_text(96), unique=True, nullable=False, index=True)
    workspace_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    external_dp_workspace_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32), default="Queued", nullable=False
    )  # Queued | Provisioning | Active | GraceReadOnly | Suspended | Failed | Decommissioned
    temporal_provision_workflow_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    active_seats: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    seat_limit: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    provisioned_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkspaceMembership(Base, TimestampMixin, SoftDeleteMixin):
    """User membership and seat allocation within a Workspace."""

    __tablename__ = "workspace_memberships"
    __table_args__ = (Index("ix_ws_memberships_ws_user", "workspace_id", "user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    external_dp_user_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    scim_external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    role: Mapped[str] = mapped_column(
        String(32), default="member", nullable=False
    )  # org_owner | workspace_admin | billing_admin | member
    seat_consuming: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    provisioned_via: Mapped[str] = mapped_column(
        String(24), default="manual", nullable=False
    )  # manual | plg_bootstrap | jit_sso | scim


class ProvisioningStepLog(Base):
    """Observable step-by-step audit of WorkspaceProvisioningSaga execution and rollbacks."""

    __tablename__ = "provisioning_step_logs"
    __table_args__ = (Index("ix_prov_steps_ws_order", "workspace_id", "step_order"),)

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    workflow_id: Mapped[str] = mapped_column(String(160), nullable=False)
    step_order: Mapped[int] = mapped_column(Integer, nullable=False)
    step_code: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default="pending", nullable=False
    )  # pending | running | completed | failed | compensated
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    external_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    started_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    completed_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
