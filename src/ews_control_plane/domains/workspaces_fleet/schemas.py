"""Pydantic schemas for Workspaces, Provisioning Steps, and Memberships."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import EmailStr, Field

from ews_control_plane.core.pagination import CamelModel


class WorkspaceCreateRequest(CamelModel):
    slug: str = Field(min_length=3, max_length=64, pattern=r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$")
    environment: Literal["production", "sandbox", "uat"] = "sandbox"
    deployment_model: Literal["cloud_shared", "dedicated_cloud", "on_premises"] = "cloud_shared"
    cell_code: str = Field(min_length=3, max_length=64)
    residency_zone: str = Field(min_length=2, max_length=32)


class ProvisioningStepResponse(CamelModel):
    step_order: int
    step_code: str
    status: str
    detail: str | None = None
    external_ref: str | None = None
    started_utc: datetime
    completed_utc: datetime | None = None


class WorkspaceResponse(CamelModel):
    id: uuid.UUID
    workspace_code: str
    organization_id: uuid.UUID
    environment: str
    deployment_model: str
    region_cell_id: uuid.UUID
    residency_zone: str
    slug: str
    workspace_url: str | None = None
    external_dp_workspace_id: str | None = None
    status: str
    active_seats: int
    seat_limit: int
    available_seats: int
    version: int
    created_utc: datetime
    provisioned_utc: datetime | None = None
    provisioning_steps: list[ProvisioningStepResponse] = Field(default_factory=list)


class MemberAddRequest(CamelModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=200)
    role: Literal["org_owner", "workspace_admin", "billing_admin", "member"] = "member"
    seat_consuming: bool = True


class MemberStatusUpdateRequest(CamelModel):
    is_active: bool


class WorkspaceMemberResponse(CamelModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    user_id: uuid.UUID
    email: str
    full_name: str
    role: str
    seat_consuming: bool
    is_active: bool
    provisioned_via: str
    created_utc: datetime
