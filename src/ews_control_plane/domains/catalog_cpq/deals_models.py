"""ORM models for Enterprise Deals, Deal Activities, and Versioned CPQ Quotes."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from ews_control_plane.core.db import (
    Base,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDType,
    VersionedMixin,
)
from ews_control_plane.core.ids import new_uuid7


class Deal(Base, TimestampMixin, VersionedMixin):
    """Enterprise Quote-to-Cash onboarding case (clean replacement for legacy Registration)."""

    __tablename__ = "deals"
    __table_args__ = (
        Index("ix_deals_org_stage", "organization_id", "stage"),
        Index("ix_deals_stage_created", "stage", "created_utc"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    deal_code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    motion: Mapped[str] = mapped_column(String(24), default="enterprise_slg", nullable=False)
    stage: Mapped[str] = mapped_column(String(32), default="Intake", nullable=False)
    requested_residency_zone: Mapped[str] = mapped_column(String(32), nullable=False)
    requested_cell_code: Mapped[str] = mapped_column(String(64), nullable=False)
    requested_deployment_model: Mapped[str] = mapped_column(
        String(32), default="cloud_shared", nullable=False
    )
    requested_plan_code: Mapped[str] = mapped_column(String(64), default="gold", nullable=False)
    requested_seats: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    workspace_slug: Mapped[str] = mapped_column(String(96), nullable=False)
    owner_admin_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType, ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    temporal_workflow_id: Mapped[str | None] = mapped_column(
        String(160), unique=True, nullable=True
    )
    active_quote_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    provisioned_workspace_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    buyer_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    closed_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class DealActivity(Base, TimestampMixin, SoftDeleteMixin):
    """Persisted, editable timeline of KYC calls, commercial notes, and buyer messages."""

    __tablename__ = "deal_activities"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    deal_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("deals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    author_admin_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType, ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    activity_type: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # kyc_call | commercial_note | buyer_message | system_event
    outcome: Mapped[str | None] = mapped_column(String(64), nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_buyer_visible: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class Quote(Base, TimestampMixin, VersionedMixin):
    """Versioned CPQ Enterprise Quote (v1, v2, v3...) backed by authoritative Catalog math."""

    __tablename__ = "quotes"
    __table_args__ = (UniqueConstraint("deal_id", "quote_version", name="uq_deal_quote_version"),)

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    deal_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("deals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    quote_number: Mapped[str] = mapped_column(String(48), unique=True, nullable=False, index=True)
    quote_version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default="Draft", nullable=False
    )  # Draft|PendingInternalApproval|IssuedToBuyer|Accepted|Superseded|Rejected|Expired
    plan_code: Mapped[str] = mapped_column(String(64), nullable=False)
    seats: Mapped[int] = mapped_column(Integer, nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    billing_interval: Mapped[str] = mapped_column(String(32), nullable=False)
    contract_term_months: Mapped[int] = mapped_column(Integer, nullable=False)
    payment_terms: Mapped[str] = mapped_column(
        String(24), default="net_30", nullable=False
    )  # immediate | net_15 | net_30 | net_60 | free_trial | waived
    discount_bps: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    subtotal_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    discount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    tax_name: Mapped[str] = mapped_column(String(32), nullable=False)
    tax_rate_bps: Mapped[int] = mapped_column(Integer, nullable=False)
    tax_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    total_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    terms_version: Mapped[str] = mapped_column(String(32), default="2026-Q1", nullable=False)
    expires_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    accepted_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    po_number: Mapped[str | None] = mapped_column(String(128), nullable=True)
    po_storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)


class QuoteLineItem(Base):
    """Immutable commercial line item attached to a versioned Quote."""

    __tablename__ = "quote_line_items"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    quote_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("quotes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    item_type: Mapped[str] = mapped_column(String(16), nullable=False)  # plan | addon
    item_code: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_months: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    line_total_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
