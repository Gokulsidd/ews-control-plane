"""Phase 1 core foundation: extensions, audit, idempotency, identity/RBAC, orgs, catalog.

Revision ID: 0001_phase1_core_foundation
Revises: None
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_phase1_core_foundation"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. PostgreSQL extensions (idempotent)
    op.execute("CREATE EXTENSION IF NOT EXISTS citext")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # 2. Idempotency & Hash-Chained Audit Ledger
    op.create_table(
        "idempotency_records",
        sa.Column("idempotency_key", sa.String(128), primary_key=True),
        sa.Column("route_key", sa.String(160), nullable=False),
        sa.Column("actor_fingerprint", sa.String(128), nullable=False),
        sa.Column("request_sha256", sa.String(64), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("response_jsonb", postgresql.JSONB(), nullable=False),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_utc", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "audit_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("seq_num", sa.BigInteger(), nullable=False, unique=True),
        sa.Column("actor_type", sa.String(32), nullable=False),
        sa.Column("actor_id", sa.String(128), nullable=False),
        sa.Column("actor_email", sa.String(255), nullable=True),
        sa.Column("actor_role", sa.String(64), nullable=True),
        sa.Column("action", sa.String(128), nullable=False),
        sa.Column("entity_type", sa.String(64), nullable=False),
        sa.Column("entity_id", sa.String(128), nullable=False),
        sa.Column("before_jsonb", postgresql.JSONB(), nullable=True),
        sa.Column("after_jsonb", postgresql.JSONB(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("ip_address", sa.String(64), nullable=True),
        sa.Column("trace_id", sa.String(128), nullable=False),
        sa.Column("prev_hash", sa.LargeBinary(32), nullable=False),
        sa.Column("entry_hash", sa.LargeBinary(32), nullable=False),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_audit_logs_entity", "audit_logs", ["entity_type", "entity_id"])
    op.create_index("ix_audit_logs_action_created", "audit_logs", ["action", "created_utc"])
    op.create_index("ix_audit_logs_created_utc", "audit_logs", ["created_utc"])

    # 3. Customer Users & Internal Ops RBAC/ABAC
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("email", postgresql.CITEXT(), nullable=False, unique=True),
        sa.Column("full_name", sa.String(200), nullable=False),
        sa.Column("phone_e164", sa.String(32), nullable=True),
        sa.Column("is_email_verified", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("is_phone_verified", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("status", sa.String(32), nullable=False, server_default="Active"),
        sa.Column("last_login_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "user_external_identities",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("idp_type", sa.String(32), nullable=False),
        sa.Column("idp_issuer", sa.String(512), nullable=False),
        sa.Column("external_subject_oid", sa.String(255), nullable=False),
        sa.Column("external_tenant_tid", sa.String(128), nullable=True),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("idp_issuer", "external_subject_oid", name="uq_user_ext_idp_sub"),
    )
    op.create_index("ix_user_ext_identities_user_id", "user_external_identities", ["user_id"])

    op.create_table(
        "admin_users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("entra_oid", sa.String(128), nullable=False, unique=True),
        sa.Column("entra_tid", sa.String(128), nullable=True),
        sa.Column("email", postgresql.CITEXT(), nullable=False, unique=True),
        sa.Column("full_name", sa.String(200), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("last_login_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "admin_roles",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("code", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("description", sa.String(500), nullable=False),
    )

    op.create_table(
        "admin_role_permissions",
        sa.Column(
            "role_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("admin_roles.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("permission_code", sa.String(96), primary_key=True),
    )

    op.create_table(
        "admin_role_assignments",
        sa.Column(
            "admin_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("admin_users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "role_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("admin_roles.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("assigned_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("assigned_utc", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "admin_region_scopes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "admin_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("admin_users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("country_code", sa.String(4), nullable=False),
        sa.UniqueConstraint("admin_user_id", "country_code", name="uq_admin_region_scope"),
    )
    op.create_index("ix_admin_region_scopes_admin", "admin_region_scopes", ["admin_user_id"])

    # 4. Organizations, Verified Corporate Domains & Federated IdPs
    op.create_table(
        "organizations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_code", sa.String(32), nullable=False, unique=True),
        sa.Column("account_segment", sa.String(32), nullable=False),
        sa.Column("legal_name", sa.String(255), nullable=False),
        sa.Column("display_name", sa.String(255), nullable=False),
        sa.Column("country_code", sa.String(2), nullable=False),
        sa.Column("tax_id", sa.String(128), nullable=True),
        sa.Column("billing_email", postgresql.CITEXT(), nullable=True),
        sa.Column("billing_address_jsonb", postgresql.JSONB(), nullable=True),
        sa.Column("stripe_customer_id", sa.String(128), nullable=True, unique=True),
        sa.Column(
            "primary_contact_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "assigned_ae_admin_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("admin_users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("status", sa.String(32), nullable=False, server_default="Onboarding"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_utc", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_organizations_country_status", "organizations", ["country_code", "status"])
    op.execute(
        "CREATE INDEX ix_organizations_legal_name_trgm ON organizations "
        "USING gin (legal_name gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX ix_organizations_display_name_trgm ON organizations "
        "USING gin (display_name gin_trgm_ops)"
    )

    op.create_table(
        "org_domains",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("domain", postgresql.CITEXT(), nullable=False),
        sa.Column("verification_method", sa.String(32), nullable=False),
        sa.Column("verification_token", sa.String(128), nullable=False),
        sa.Column("entra_tenant_id", sa.String(128), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="Pending"),
        sa.Column("sso_enforced", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("verified_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_org_domains_org_id", "org_domains", ["organization_id"])
    op.create_index("ix_org_domains_domain_status", "org_domains", ["domain", "status"])
    op.execute(
        "CREATE UNIQUE INDEX uq_org_domains_verified_domain ON org_domains (domain) "
        "WHERE status = 'Verified'"
    )

    op.create_table(
        "org_identity_providers",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("protocol", sa.String(16), nullable=False),
        sa.Column("provider_name", sa.String(64), nullable=False),
        sa.Column("issuer_url", sa.String(512), nullable=False),
        sa.Column("client_id", sa.String(255), nullable=True),
        sa.Column("config_encrypted_blob", sa.LargeBinary(), nullable=False),
        sa.Column("jit_provisioning_enabled", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("default_workspace_role", sa.String(32), nullable=False, server_default="member"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_org_idps_org_id", "org_identity_providers", ["organization_id"])

    # 5. Catalog, Multi-Currency Price Books, Tax Rules & Region Cells
    op.create_table(
        "plans",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("code", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("is_self_serve_eligible", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("included_seats", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("min_seats", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("included_storage_gb", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("default_features_jsonb", postgresql.JSONB(), nullable=False),
        sa.Column("support_sla_tier", sa.String(64), nullable=False),
        sa.Column("trial_days", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "addons",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("code", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("unit_type", sa.String(32), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "price_book_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("target_type", sa.String(16), nullable=False),
        sa.Column("target_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("target_code", sa.String(64), nullable=False),
        sa.Column("currency_code", sa.String(3), nullable=False),
        sa.Column("billing_interval", sa.String(32), nullable=False),
        sa.Column("unit_amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("stripe_price_id", sa.String(128), nullable=True),
        sa.Column("effective_from_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("effective_to_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_price_book_lookup",
        "price_book_entries",
        ["target_type", "target_code", "currency_code", "billing_interval", "is_active"],
    )

    op.create_table(
        "tax_rules",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("country_code", sa.String(2), nullable=False),
        sa.Column("tax_name", sa.String(32), nullable=False),
        sa.Column("rate_bps", sa.Integer(), nullable=False),
        sa.Column("b2b_reverse_charge", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("effective_from_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("effective_to_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_tax_rules_country_active", "tax_rules", ["country_code", "is_active"])

    op.create_table(
        "region_cells",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("cell_code", sa.String(64), nullable=False, unique=True),
        sa.Column("region_name", sa.String(128), nullable=False),
        sa.Column("country_code", sa.String(2), nullable=False),
        sa.Column("residency_zone", sa.String(32), nullable=False),
        sa.Column("workspace_base_domain", sa.String(255), nullable=False),
        sa.Column("dp_api_base_url", sa.String(512), nullable=False),
        sa.Column("adapter_type", sa.String(32), nullable=False, server_default="unified_dms"),
        sa.Column("mtls_cert_secret_ref", sa.String(128), nullable=True),
        sa.Column("max_workspaces", sa.Integer(), nullable=False, server_default="500"),
        sa.Column("active_workspaces", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("health_status", sa.String(32), nullable=False, server_default="Healthy"),
        sa.Column("is_accepting_new", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_region_cells_country", "region_cells", ["country_code"])
    op.create_index("ix_region_cells_residency", "region_cells", ["residency_zone"])


def downgrade() -> None:
    for table in [
        "region_cells",
        "tax_rules",
        "price_book_entries",
        "addons",
        "plans",
        "org_identity_providers",
        "org_domains",
        "organizations",
        "admin_region_scopes",
        "admin_role_assignments",
        "admin_role_permissions",
        "admin_roles",
        "admin_users",
        "user_external_identities",
        "users",
        "audit_logs",
        "idempotency_records",
    ]:
        op.drop_table(table)
