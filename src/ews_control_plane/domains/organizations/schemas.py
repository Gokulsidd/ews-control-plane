"""Pydantic schemas for Organizations and Corporate Domain Verification."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import EmailStr, Field

from ews_control_plane.core.pagination import CamelModel


class OrganizationCreateRequest(CamelModel):
    account_segment: Literal["individual_plg", "smb_plg", "enterprise_slg"] = "enterprise_slg"
    legal_name: str = Field(min_length=2, max_length=255)
    display_name: str | None = Field(default=None, min_length=2, max_length=255)
    country_code: str = Field(min_length=2, max_length=2)
    tax_id: str | None = Field(default=None, max_length=128)
    billing_email: EmailStr | None = None
    billing_address: dict[str, Any] | None = None


class OrganizationUpdateRequest(CamelModel):
    version: int = Field(ge=1)
    legal_name: str | None = Field(default=None, min_length=2, max_length=255)
    display_name: str | None = Field(default=None, min_length=2, max_length=255)
    tax_id: str | None = Field(default=None, max_length=128)
    billing_email: EmailStr | None = None
    billing_address: dict[str, Any] | None = None
    status: Literal["Onboarding", "Active", "Suspended", "Offboarded"] | None = None


class OrganizationResponse(CamelModel):
    id: uuid.UUID
    org_code: str
    account_segment: str
    legal_name: str
    display_name: str
    country_code: str
    tax_id: str | None = None
    billing_email: str | None = None
    billing_address_jsonb: dict[str, Any] | None = None
    status: str
    version: int
    created_utc: datetime
    updated_utc: datetime


class DomainClaimRequest(CamelModel):
    domain: str = Field(min_length=3, max_length=255)
    verification_method: Literal["dns_txt", "entra_tenant_claim"] = "dns_txt"
    entra_tenant_id: str | None = None


class DomainVerifyRequest(CamelModel):
    proof_token: str | None = Field(
        default=None,
        description="Optional verification proof token (used in dev/manual verification).",
    )
    sso_enforced: bool = False


class OrgDomainResponse(CamelModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    domain: str
    verification_method: str
    verification_token: str
    dns_txt_record: str
    entra_tenant_id: str | None = None
    status: str
    sso_enforced: bool
    verified_utc: datetime | None = None
    created_utc: datetime
