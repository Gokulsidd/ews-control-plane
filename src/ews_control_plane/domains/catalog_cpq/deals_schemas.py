"""Pydantic schemas for Enterprise Intake, Deals, Activities, and Versioned CPQ Quotes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field

from ews_control_plane.core.pagination import CamelModel
from ews_control_plane.domains.approvals_compliance.schemas import ApprovalGateResponse
from ews_control_plane.domains.catalog_cpq.schemas import (
    BillingInterval,
    CurrencyCode,
    EstimateAddonItem,
)

PaymentTerms = Literal["immediate", "net_15", "net_30", "net_60", "free_trial", "waived"]


class EnterpriseIntakeRequest(CamelModel):
    organization_id: uuid.UUID | None = None
    organization_name: str = Field(min_length=2, max_length=255)
    country_code: str = Field(min_length=2, max_length=2)
    tax_id: str | None = Field(default=None, max_length=128)
    workspace_slug: str = Field(
        min_length=3, max_length=64, pattern=r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$"
    )
    cell_code: str = Field(min_length=3, max_length=64)
    residency_zone: str = Field(min_length=2, max_length=32)
    deployment_model: Literal["cloud_shared", "dedicated_cloud", "on_premises"] = "cloud_shared"
    requested_plan_code: Literal["bronze", "silver", "gold"] = "gold"
    requested_seats: int = Field(default=25, ge=1, le=100_000)
    buyer_message: str | None = Field(default=None, max_length=2000)


class DealActivityCreateRequest(CamelModel):
    activity_type: Literal["kyc_call", "commercial_note", "buyer_message"] = "kyc_call"
    outcome: str | None = Field(default=None, max_length=64)
    body: str = Field(min_length=2, max_length=4000)
    is_buyer_visible: bool = False


class DealActivityUpdateRequest(CamelModel):
    outcome: str | None = Field(default=None, max_length=64)
    body: str = Field(min_length=2, max_length=4000)


class DealActivityResponse(CamelModel):
    id: uuid.UUID
    deal_id: uuid.UUID
    author_admin_id: uuid.UUID | None = None
    activity_type: str
    outcome: str | None = None
    body: str
    is_buyer_visible: bool
    created_utc: datetime
    updated_utc: datetime


class QuoteCreateRequest(CamelModel):
    plan_code: str = Field(min_length=2, max_length=64)
    seats: int = Field(ge=1, le=100_000)
    billing_interval: BillingInterval = "annual"
    contract_term_months: int | None = Field(default=None, ge=1, le=120)
    currency_code: CurrencyCode = "USD"
    payment_terms: PaymentTerms = "net_30"
    discount_bps: int = Field(default=0, ge=0, le=10_000)
    is_b2b_with_valid_tax_id: bool = False
    valid_days: int = Field(default=30, ge=1, le=180)
    addons: list[EstimateAddonItem] = Field(default_factory=list)


class QuoteLineItemResponse(CamelModel):
    id: uuid.UUID
    item_type: str
    item_code: str
    description: str
    quantity: int
    duration_months: int
    unit_price_minor: int
    line_total_minor: int


class QuoteResponse(CamelModel):
    id: uuid.UUID
    deal_id: uuid.UUID
    organization_id: uuid.UUID
    quote_number: str
    quote_version: int
    status: str
    plan_code: str
    seats: int
    currency_code: str
    billing_interval: str
    contract_term_months: int
    payment_terms: str
    discount_bps: int
    subtotal_minor: int
    discount_minor: int
    tax_name: str
    tax_rate_bps: int
    tax_minor: int
    total_minor: int
    expires_utc: datetime
    accepted_utc: datetime | None = None
    po_number: str | None = None
    version: int
    created_utc: datetime
    line_items: list[QuoteLineItemResponse] = Field(default_factory=list)
    approval_gates: list[ApprovalGateResponse] = Field(default_factory=list)


class QuoteAcceptRequest(CamelModel):
    po_number: str | None = Field(default=None, max_length=128)
    po_storage_key: str | None = Field(default=None, max_length=512)
    accept_terms: bool = True


class QuoteAcceptResponse(CamelModel):
    quote: QuoteResponse
    deal_stage: str
    workspace_id: uuid.UUID | None = None
    workspace_url: str | None = None
    workspace_status: str | None = None
    next_action: str


class DealResponse(CamelModel):
    id: uuid.UUID
    deal_code: str
    organization_id: uuid.UUID
    organization_name: str
    country_code: str
    motion: str
    stage: str
    requested_residency_zone: str
    requested_cell_code: str
    requested_deployment_model: str
    requested_plan_code: str
    requested_seats: int
    workspace_slug: str
    active_quote_id: uuid.UUID | None = None
    provisioned_workspace_id: uuid.UUID | None = None
    buyer_message: str | None = None
    closed_reason: str | None = None
    version: int
    created_utc: datetime
    updated_utc: datetime
    quotes: list[QuoteResponse] = Field(default_factory=list)
    activities: list[DealActivityResponse] = Field(default_factory=list)
    approval_gates: list[ApprovalGateResponse] = Field(default_factory=list)
