"""Pydantic schemas for PLG Self-Serve Signup and Stripe Webhooks."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import Field

from ews_control_plane.core.pagination import CamelModel
from ews_control_plane.domains.workspaces_fleet.schemas import ProvisioningStepResponse


class PlgSignupRequest(CamelModel):
    organization_name: str = Field(min_length=2, max_length=255)
    account_segment: Literal["individual_plg", "smb_plg"] = "individual_plg"
    country_code: str = Field(default="US", min_length=2, max_length=2)
    workspace_slug: str = Field(
        min_length=3, max_length=64, pattern=r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$"
    )
    cell_code: str = Field(min_length=3, max_length=64)
    residency_zone: str = Field(min_length=2, max_length=32)
    plan_code: Literal["free", "bronze", "silver", "gold"] = "free"
    seats: int = Field(default=1, ge=1, le=500)
    billing_interval: Literal["monthly", "annual"] = "monthly"
    currency_code: Literal["USD", "INR", "THB"] = "USD"


class PlgSignupResponse(CamelModel):
    organization_id: uuid.UUID
    workspace_id: uuid.UUID
    subscription_id: uuid.UUID
    status: Literal["Active", "AwaitingPayment", "Provisioning"]
    workspace_url: str | None = None
    checkout_url: str | None = None
    stripe_session_id: str | None = None
    capability_token: str | None = None
    provisioning_steps: list[ProvisioningStepResponse] = Field(default_factory=list)


class WebhookAckResponse(CamelModel):
    received: bool = True
    deduplicated: bool = False
    event_id: str
    status: str
