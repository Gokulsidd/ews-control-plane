"""Pydantic schemas for Approval Policies, Parallel Gates, and SLA Escalation."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from ews_control_plane.core.pagination import CamelModel


class ApprovalPolicyCreateRequest(CamelModel):
    code: str = Field(min_length=3, max_length=64)
    name: str = Field(min_length=3, max_length=160)
    gate_type: Literal["compliance_kyc", "finance_credit", "tech_readiness", "executive_discount"]
    condition: dict[str, Any]
    required_role_code: str = Field(min_length=2, max_length=64)
    sla_warn_hours: int = Field(default=24, ge=1, le=720)
    sla_escalate_hours: int = Field(default=48, ge=1, le=1440)
    escalate_to_role_code: str = "super_admin"
    priority: int = Field(default=100, ge=1, le=1000)


class ApprovalPolicyResponse(CamelModel):
    id: uuid.UUID
    code: str
    name: str
    gate_type: str
    condition_jsonb: dict[str, Any]
    required_role_code: str
    sla_warn_hours: int
    sla_escalate_hours: int
    escalate_to_role_code: str
    priority: int
    is_active: bool


class ApprovalGateResponse(CamelModel):
    id: uuid.UUID
    deal_id: uuid.UUID
    deal_code: str | None = None
    organization_name: str | None = None
    country_code: str | None = None
    quote_id: uuid.UUID | None = None
    quote_number: str | None = None
    quote_total_minor: int | None = None
    quote_currency: str | None = None
    gate_type: str
    required_role_code: str
    status: str
    decided_by_admin_id: uuid.UUID | None = None
    decision_note: str | None = None
    sla_warn_utc: datetime
    sla_escalate_utc: datetime
    decided_utc: datetime | None = None
    created_utc: datetime


class ApprovalDecisionRequest(CamelModel):
    decision: Literal["Approved", "Rejected", "ChangesRequested", "Waived"]
    note: str = Field(min_length=2, max_length=1000)


class ApprovalDecisionResponse(CamelModel):
    gate: ApprovalGateResponse
    deal_stage: str
    quote_status: str | None = None
    remaining_pending_gates: int
