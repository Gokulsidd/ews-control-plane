"""ORM models for configurable Approval Policies and parallel Approval Gates."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ews_control_plane.core.db import Base, JSONType, TimestampMixin, UUIDType
from ews_control_plane.core.ids import new_uuid7


class ApprovalPolicy(Base, TimestampMixin):
    """Configurable business rule spawning parallel approval gates on Enterprise Deals/Quotes."""

    __tablename__ = "approval_policies"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    gate_type: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # compliance_kyc | finance_credit | tech_readiness | executive_discount
    condition_jsonb: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    required_role_code: Mapped[str] = mapped_column(String(64), nullable=False)
    sla_warn_hours: Mapped[int] = mapped_column(Integer, default=24, nullable=False)
    sla_escalate_hours: Mapped[int] = mapped_column(Integer, default=48, nullable=False)
    escalate_to_role_code: Mapped[str] = mapped_column(
        String(64), default="super_admin", nullable=False
    )
    priority: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class ApprovalGate(Base, TimestampMixin):
    """Individual parallel approval gate instance awaiting role-authorized decision."""

    __tablename__ = "approval_gates"
    __table_args__ = (
        Index("ix_approval_gates_deal_quote", "deal_id", "quote_id"),
        Index("ix_approval_gates_role_status", "required_role_code", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    deal_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("deals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    quote_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType, ForeignKey("quotes.id", ondelete="CASCADE"), nullable=True, index=True
    )
    policy_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("approval_policies.id", ondelete="RESTRICT"), nullable=False
    )
    gate_type: Mapped[str] = mapped_column(String(32), nullable=False)
    required_role_code: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default="Pending", nullable=False
    )  # Pending | Approved | Rejected | ChangesRequested | Waived | Escalated
    assigned_admin_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType, ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    decided_by_admin_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType, ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    sla_warn_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sla_escalate_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
