"""ORM models for Subscriptions, Entitlement Snapshots, and Offline License Artifacts."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from ews_control_plane.core.db import (
    Base,
    JSONType,
    TimestampMixin,
    UUIDType,
    VersionedMixin,
    utc_now,
)
from ews_control_plane.core.ids import new_uuid7


class Subscription(Base, TimestampMixin, VersionedMixin):
    """Commercial subscription governing a Workspace's live entitlements."""

    __tablename__ = "subscriptions"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_quote_id: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    billing_engine: Mapped[str] = mapped_column(
        String(32), default="system_free", nullable=False
    )  # stripe_billing | enterprise_contract | system_free
    stripe_subscription_id: Mapped[str | None] = mapped_column(
        String(128), unique=True, nullable=True
    )
    stripe_checkout_session_id: Mapped[str | None] = mapped_column(
        String(160), unique=True, nullable=True
    )
    plan_code: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default="PendingPayment", nullable=False
    )  # PendingPayment | Trialing | Active | PastDue | GraceReadOnly | Suspended | Cancelled
    billing_interval: Mapped[str] = mapped_column(String(32), default="monthly", nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    seat_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    current_period_start_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    current_period_end_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    grace_ends_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    auto_renew: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class SubscriptionItem(Base, TimestampMixin):
    """Individual plan or add-on quantity line attached to a Subscription."""

    __tablename__ = "subscription_items"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    subscription_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("subscriptions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    item_type: Mapped[str] = mapped_column(String(16), nullable=False)  # plan | addon
    item_code: Mapped[str] = mapped_column(String(64), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    unit_amount_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)


class EntitlementSnapshot(Base):
    """Immutable versioned entitlement snapshot signed with Ed25519 for zero-SPOF DMS checks."""

    __tablename__ = "entitlement_snapshots"
    __table_args__ = (
        UniqueConstraint("workspace_id", "snapshot_version", name="uq_ws_entitlement_ver"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subscription_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("subscriptions.id", ondelete="CASCADE"), nullable=False
    )
    snapshot_version: Mapped[int] = mapped_column(Integer, nullable=False)
    seat_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_quota_gb: Mapped[int] = mapped_column(Integer, nullable=False)
    features_jsonb: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    ai_monthly_token_quota: Mapped[int] = mapped_column(BigInteger, default=100_000, nullable=False)
    read_only_mode: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    effective_from_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    expires_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    signing_kid: Mapped[str] = mapped_column(String(64), nullable=False)
    signed_capability_jwt: Mapped[str] = mapped_column(Text, nullable=False)
    synced_to_dp_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class LicenseArtifact(Base):
    """Derived Ed25519 offline license bundle emitted ONLY for on-prem or legacy XT DMS cells."""

    __tablename__ = "license_artifacts"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entitlement_snapshot_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("entitlement_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    masked_code: Mapped[str] = mapped_column(String(32), nullable=False)
    code_sha256: Mapped[bytes] = mapped_column(LargeBinary(32), unique=True, nullable=False)
    external_xt_token_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    signing_kid: Mapped[str] = mapped_column(String(64), nullable=False)
    signed_bundle_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default="Active", nullable=False
    )  # Active | Superseded | Revoked | Expired
    issued_by_actor: Mapped[str] = mapped_column(String(128), nullable=False)
    issued_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    expires_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
