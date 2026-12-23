"""ORM models for customer identity, federated IdPs, and internal Ops RBAC/ABAC."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    LargeBinary,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from ews_control_plane.core.db import Base, TimestampMixin, UUIDType, ci_text, utc_now
from ews_control_plane.core.ids import new_uuid7


class User(Base, TimestampMixin):
    """Global customer identity across organizations and workspaces."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    email: Mapped[str] = mapped_column(ci_text(255), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    phone_e164: Mapped[str | None] = mapped_column(String(32), nullable=True)
    is_email_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_phone_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="Active", nullable=False)
    last_login_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UserExternalIdentity(Base, TimestampMixin):
    """Links a customer user to Entra ID, Google Workspace, or Okta SAML subjects."""

    __tablename__ = "user_external_identities"
    __table_args__ = (
        UniqueConstraint("idp_issuer", "external_subject_oid", name="uq_user_ext_idp_sub"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    idp_type: Mapped[str] = mapped_column(String(32), nullable=False)
    idp_issuer: Mapped[str] = mapped_column(String(512), nullable=False)
    external_subject_oid: Mapped[str] = mapped_column(String(255), nullable=False)
    external_tenant_tid: Mapped[str | None] = mapped_column(String(128), nullable=True)


class OrgIdentityProvider(Base, TimestampMixin):
    """Enterprise OIDC / SAML 2.0 Identity Provider configuration per Organization."""

    __tablename__ = "org_identity_providers"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    protocol: Mapped[str] = mapped_column(String(16), nullable=False)  # oidc | saml2
    provider_name: Mapped[str] = mapped_column(
        String(64), nullable=False
    )  # entra_id | google | okta
    issuer_url: Mapped[str] = mapped_column(String(512), nullable=False)
    client_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    config_encrypted_blob: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    jit_provisioning_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    default_workspace_role: Mapped[str] = mapped_column(
        String(32), default="member", nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class AdminUser(Base, TimestampMixin):
    """Internal XecTec Ops staff member authenticated via corporate Entra ID."""

    __tablename__ = "admin_users"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    entra_oid: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    entra_tid: Mapped[str | None] = mapped_column(String(128), nullable=True)
    email: Mapped[str] = mapped_column(ci_text(255), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_login_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AdminRole(Base):
    """RBAC Role catalog (region_ops, deal_desk, compliance_officer, key_accountant, etc.)."""

    __tablename__ = "admin_roles"

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False)


class AdminRolePermission(Base):
    """Granular permissions granted to an AdminRole."""

    __tablename__ = "admin_role_permissions"

    role_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("admin_roles.id", ondelete="CASCADE"), primary_key=True
    )
    permission_code: Mapped[str] = mapped_column(String(96), primary_key=True)


class AdminRoleAssignment(Base):
    """Many-to-many assignment between AdminUser and AdminRole."""

    __tablename__ = "admin_role_assignments"

    admin_user_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("admin_users.id", ondelete="CASCADE"), primary_key=True
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("admin_roles.id", ondelete="CASCADE"), primary_key=True
    )
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(UUIDType, nullable=True)
    assigned_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )


class AdminRegionScope(Base):
    """ABAC Country/Region visibility scopes for internal Ops admins ('*' = Global)."""

    __tablename__ = "admin_region_scopes"
    __table_args__ = (
        UniqueConstraint("admin_user_id", "country_code", name="uq_admin_region_scope"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUIDType, primary_key=True, default=new_uuid7)
    admin_user_id: Mapped[uuid.UUID] = mapped_column(
        UUIDType, ForeignKey("admin_users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    country_code: Mapped[str] = mapped_column(String(4), nullable=False)  # ISO-3166 alpha-2 or '*'
