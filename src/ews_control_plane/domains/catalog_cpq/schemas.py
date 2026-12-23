"""Pydantic schemas for Catalog, Multi-Currency Quote Estimator, Tax Rules, and Region Cells."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from ews_control_plane.core.pagination import CamelModel

CurrencyCode = Literal["USD", "INR", "THB"]
BillingInterval = Literal["monthly", "quarterly", "annual", "multi_year"]


class PriceEntryResponse(CamelModel):
    currency_code: str
    billing_interval: str
    unit_amount_minor: int
    stripe_price_id: str | None = None


class PlanResponse(CamelModel):
    id: uuid.UUID
    code: str
    name: str
    description: str
    is_self_serve_eligible: bool
    included_seats: int
    min_seats: int
    included_storage_gb: int
    default_features: dict[str, Any]
    support_sla_tier: str
    trial_days: int
    prices: list[PriceEntryResponse] = Field(default_factory=list)


class AddonResponse(CamelModel):
    id: uuid.UUID
    code: str
    name: str
    description: str
    unit_type: str
    prices: list[PriceEntryResponse] = Field(default_factory=list)


class EstimateAddonItem(CamelModel):
    code: str = Field(min_length=2, max_length=64)
    quantity: int = Field(ge=1, le=10_000)


class EstimateRequest(CamelModel):
    plan_code: str = Field(min_length=2, max_length=64)
    seats: int = Field(ge=1, le=100_000)
    billing_interval: BillingInterval = "annual"
    duration_months: int | None = Field(default=None, ge=1, le=120)
    currency_code: CurrencyCode = "USD"
    country_code: str = Field(default="US", min_length=2, max_length=2)
    is_b2b_with_valid_tax_id: bool = False
    discount_bps: int = Field(default=0, ge=0, le=10_000)
    addons: list[EstimateAddonItem] = Field(default_factory=list)


class EstimateLineItem(CamelModel):
    item_type: Literal["plan", "addon"]
    code: str
    description: str
    quantity: int
    duration_months: int
    unit_amount_minor: int
    line_total_minor: int


class EstimateResponse(CamelModel):
    currency_code: str
    billing_interval: str
    duration_months: int
    country_code: str
    lines: list[EstimateLineItem]
    subtotal_minor: int
    discount_bps: int
    discount_minor: int
    taxable_minor: int
    tax_name: str
    tax_rate_bps: int
    reverse_charge_applied: bool
    tax_minor: int
    total_minor: int
    requires_finance_approval: bool


class TaxRuleCreateRequest(CamelModel):
    country_code: str = Field(min_length=2, max_length=2)
    tax_name: str = Field(min_length=2, max_length=32)
    rate_bps: int = Field(ge=0, le=5000)
    b2b_reverse_charge: bool = False


class TaxRuleResponse(CamelModel):
    id: uuid.UUID
    country_code: str
    tax_name: str
    rate_bps: int
    b2b_reverse_charge: bool
    is_active: bool
    effective_from_utc: datetime


class RegionCellCreateRequest(CamelModel):
    cell_code: str = Field(min_length=3, max_length=64)
    region_name: str = Field(min_length=2, max_length=128)
    country_code: str = Field(min_length=2, max_length=2)
    residency_zone: str = Field(min_length=2, max_length=32)
    workspace_base_domain: str = Field(min_length=4, max_length=255)
    dp_api_base_url: str = Field(min_length=8, max_length=512)
    adapter_type: Literal["unified_dms", "xt_onedrive_shim"] = "unified_dms"
    max_workspaces: int = Field(default=500, ge=1)


class RegionCellResponse(CamelModel):
    id: uuid.UUID
    cell_code: str
    region_name: str
    country_code: str
    residency_zone: str
    workspace_base_domain: str
    dp_api_base_url: str
    adapter_type: str
    max_workspaces: int
    active_workspaces: int
    available_capacity: int
    health_status: str
    is_accepting_new: bool
