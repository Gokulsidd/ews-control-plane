"""Pydantic schemas for Identity, OTP, Home-Realm Discovery, SSO IdPs, and Internal Staff."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import EmailStr, Field

from ews_control_plane.core.pagination import CamelModel


class OpsMeResponse(CamelModel):
    admin_id: uuid.UUID
    entra_oid: str
    email: str
    full_name: str
    roles: list[str]
    permissions: list[str]
    allowed_countries: list[str]
    is_global: bool


class RoleSummaryResponse(CamelModel):
    id: uuid.UUID
    code: str
    name: str
    description: str
    permissions: list[str]


class StaffUserCreateRequest(CamelModel):
    entra_oid: str = Field(min_length=3, max_length=128)
    entra_tid: str | None = Field(default=None, max_length=128)
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=200)
    role_codes: list[str] = Field(min_length=1)
    country_scopes: list[str] = Field(default_factory=lambda: ["*"])


class StaffUserUpdateRequest(CamelModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=200)
    is_active: bool | None = None
    role_codes: list[str] | None = None
    country_scopes: list[str] | None = None


class StaffUserResponse(CamelModel):
    id: uuid.UUID
    entra_oid: str
    email: str
    full_name: str
    is_active: bool
    roles: list[str]
    country_scopes: list[str]
    created_utc: datetime


class OtpSendRequest(CamelModel):
    email: EmailStr
    full_name: str | None = Field(default=None, min_length=2, max_length=200)
    purpose: Literal["signup", "console_login", "status_lookup"] = "signup"


class OtpSendResponse(CamelModel):
    challenge_id: str
    expires_in_seconds: int
    dev_code: str | None = Field(
        default=None,
        description="Populated ONLY in development/test environments when debug is enabled.",
    )


class OtpVerifyRequest(CamelModel):
    challenge_id: str
    email: EmailStr
    code: str = Field(pattern=r"^\d{6}$")
    full_name: str | None = Field(default=None, min_length=2, max_length=200)


class OtpVerifyResponse(CamelModel):
    verified: bool
    user_id: uuid.UUID
    email: str
    access_token: str
    expires_in_seconds: int


class HomeRealmResponse(CamelModel):
    email: str
    domain: str
    auth_mode: Literal["enterprise_sso", "otp_or_social"]
    organization_id: uuid.UUID | None = None
    organization_name: str | None = None
    sso_enforced: bool = False
    providers: list[dict[str, Any]] = Field(default_factory=list)


class OrgIdpCreateRequest(CamelModel):
    protocol: Literal["oidc", "saml2"] = "oidc"
    provider_name: Literal["entra_id", "google", "okta", "custom"] = "entra_id"
    issuer_url: str = Field(min_length=8, max_length=512)
    client_id: str | None = Field(default=None, max_length=255)
    secret_config: dict[str, Any] = Field(
        default_factory=dict,
        description="Encrypted at rest using AES-256-GCM (e.g., clientSecret or samlX509Cert).",
    )
    jit_provisioning_enabled: bool = True
    default_workspace_role: Literal["member", "workspace_admin", "billing_admin"] = "member"


class OrgIdpResponse(CamelModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    protocol: str
    provider_name: str
    issuer_url: str
    client_id: str | None = None
    jit_provisioning_enabled: bool
    default_workspace_role: str
    is_active: bool
    has_encrypted_secrets: bool = True
    created_utc: datetime
