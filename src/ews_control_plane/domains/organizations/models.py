"""ORM models for Organizations and Verified Domains."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from ews_control_plane.core.db import (
    Base,
    JSONType,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDType,
    VersionedMixin,
    ci_text,
)
from ews_control_plane.core.ids import new_uuid7


class Organization(Base, TimestampMixin, VersionedMixin, SoftDeleteMixin):
    """Legal customer entity capable of owning multiple Workspaces, Domains, and Subscriptions."""

    __tablename__ = "organizations"
    __table_args__ = (Index("ix_organizations_country_status", "country_code", "status"),)

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    org_code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    account_segment: Mapped[str] = mapped_column(
        String(32), nullable=False, default="enterprise_slg"
    )  # individual_plg | smb_plg | enterprise_slg
    legal_name: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False, index=True)
    tax_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    billing_email: Mapped[str | None] = mapped_column(ci_text(255), nullable=True)
    billing_address_jsonb: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    stripe_customer_id: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    primary_contact_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    assigned_ae_admin_id: Mapped[uuid.UUID | None] = mapped_column(
        UUIDType, ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(32), default="Onboarding", nullable=False)


class OrgDomain(Base, TimestampMixin):
    """Corporate domain ownership claim (DNS TXT or Entra tenant verification)."""

    __tablename__ = "org_domains"
    __table_args__ = (Index("ix_org_domains_domain_status", "domain", "status"),)

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    domain: Mapped[str] = mapped_column(ci_text(255), nullable=False)
    verification_method: Mapped[str] = mapped_column(
        String(32), default="dns_txt", nullable=False
    )  # dns_txt | entra_tenant_claim
    verification_token: Mapped[str] = mapped_column(String(128), nullable=False)
    entra_tenant_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32), default="Pending", nullable=False
    )  # Pending | Verified | Revoked
    sso_enforced: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    verified_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
