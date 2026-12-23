"""ORM models for Plans, Add-ons, Versioned Price Books, Tax Rules, and Region Cells."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ews_control_plane.core.db import Base, JSONType, TimestampMixin, UUIDType, utc_now
from ews_control_plane.core.ids import new_uuid7


class Plan(Base, TimestampMixin):
    """Commercial subscription tier (free, bronze, silver, gold, enterprise_custom)."""

    __tablename__ = "plans"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_self_serve_eligible: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    included_seats: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    min_seats: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    included_storage_gb: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    default_features_jsonb: Mapped[dict[str, Any]] = mapped_column(
        JSONType, default=dict, nullable=False
    )
    support_sla_tier: Mapped[str] = mapped_column(String(64), default="Standard8x5", nullable=False)
    trial_days: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Addon(Base, TimestampMixin):
    """Modular commercial add-on (extra seats, storage TB, OCR, AI, LMS, sandbox)."""

    __tablename__ = "addons"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    unit_type: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # per_seat | per_tb | flat_workspace
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class PriceBookEntry(Base, TimestampMixin):
    """Versioned multi-currency pricing in integer minor units (cents/paise/satang)."""

    __tablename__ = "price_book_entries"
    __table_args__ = (
        Index(
            "ix_price_book_lookup",
            "target_type",
            "target_code",
            "currency_code",
            "billing_interval",
            "is_active",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)  # plan | addon
    target_id: Mapped[uuid.UUID] = mapped_column(UUIDType, nullable=False, index=True)
    target_code: Mapped[str] = mapped_column(String(64), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)  # USD | INR | THB
    billing_interval: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # monthly | quarterly | annual | multi_year
    unit_amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    stripe_price_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    effective_from_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    effective_to_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class TaxRule(Base, TimestampMixin):
    """Country tax rate in basis points (e.g., 1800 = 18.00% GST, 700 = 7.00% VAT)."""

    __tablename__ = "tax_rules"
    __table_args__ = (Index("ix_tax_rules_country_active", "country_code", "is_active"),)

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False)
    tax_name: Mapped[str] = mapped_column(String(32), nullable=False)  # GST | VAT | SalesTax
    rate_bps: Mapped[int] = mapped_column(Integer, nullable=False)
    b2b_reverse_charge: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    effective_from_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    effective_to_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class RegionCell(Base, TimestampMixin):
    """Multi-region Data Plane cluster registry with immutable residency-zone tagging."""

    __tablename__ = "region_cells"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    cell_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    region_name: Mapped[str] = mapped_column(String(128), nullable=False)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False, index=True)
    residency_zone: Mapped[str] = mapped_column(
        String(32), nullable=False, index=True
    )  # IN-DPDP | TH-PDPA | EU-GDPR | SG-PDPA | US
    workspace_base_domain: Mapped[str] = mapped_column(String(255), nullable=False)
    dp_api_base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    adapter_type: Mapped[str] = mapped_column(
        String(32), default="unified_dms", nullable=False
    )  # unified_dms | xt_onedrive_shim
    mtls_cert_secret_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    max_workspaces: Mapped[int] = mapped_column(Integer, default=500, nullable=False)
    active_workspaces: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    health_status: Mapped[str] = mapped_column(
        String(32), default="Healthy", nullable=False
    )  # Healthy | Draining | Degraded | Offline
    is_accepting_new: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
