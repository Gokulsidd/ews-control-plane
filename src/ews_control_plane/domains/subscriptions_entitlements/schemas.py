"""Pydantic schemas for Subscriptions, Entitlements, and DMS Tenant Resolution."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import EmailStr, Field

from ews_control_plane.core.pagination import CamelModel


class EntitlementSnapshotResponse(CamelModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    subscription_id: uuid.UUID
    snapshot_version: int
    seat_limit: int
    storage_quota_gb: int
    features_jsonb: dict[str, Any]
    ai_monthly_token_quota: int
    read_only_mode: bool
    signing_kid: str
    signed_capability_jwt: str
    effective_from_utc: datetime
    expires_utc: datetime
    synced_to_dp_utc: datetime | None = None


class SubscriptionResponse(CamelModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    workspace_id: uuid.UUID
    billing_engine: str
    plan_code: str
    status: str
    billing_interval: str
    currency_code: str
    seat_count: int
    current_period_start_utc: datetime
    current_period_end_utc: datetime
    grace_ends_utc: datetime | None = None
    auto_renew: bool


class TenantResolveRequest(CamelModel):
    email: EmailStr
    workspace_slug: str = Field(min_length=3, max_length=96)


class TenantResolveResponse(CamelModel):
    allowed: bool
    workspace_id: uuid.UUID
    external_dp_workspace_id: str | None = None
    workspace_url: str | None = None
    residency_zone: str
    member_role: str
    read_only_mode: bool
    capability_token: str
