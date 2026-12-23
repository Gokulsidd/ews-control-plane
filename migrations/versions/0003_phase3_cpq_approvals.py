"""Phase 3: Enterprise Deals, Activities, Versioned CPQ Quotes & Policy-Driven Parallel Approvals.

Revision ID: 0003_phase3_cpq_approvals
Revises: 0002_phase2_plg_workspaces
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_phase3_cpq_approvals"
down_revision: str | None = "0002_phase2_plg_workspaces"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "deals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("deal_code", sa.String(32), nullable=False, unique=True),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("motion", sa.String(24), nullable=False, server_default="enterprise_slg"),
        sa.Column("stage", sa.String(32), nullable=False, server_default="Intake"),
        sa.Column("requested_residency_zone", sa.String(32), nullable=False),
        sa.Column("requested_cell_code", sa.String(64), nullable=False),
        sa.Column(
            "requested_deployment_model", sa.String(32), nullable=False, server_default="cloud_shared"
        ),
        sa.Column("requested_plan_code", sa.String(64), nullable=False, server_default="gold"),
        sa.Column("requested_seats", sa.Integer(), nullable=False, server_default="10"),
        sa.Column("workspace_slug", sa.String(96), nullable=False),
        sa.Column(
            "owner_admin_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("admin_users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("temporal_workflow_id", sa.String(160), nullable=True, unique=True),
        sa.Column("active_quote_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("provisioned_workspace_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("buyer_message", sa.Text(), nullable=True),
        sa.Column("closed_reason", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_deals_org_stage", "deals", ["organization_id", "stage"])
    op.create_index("ix_deals_stage_created", "deals", ["stage", "created_utc"])

    op.create_table(
        "deal_activities",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "deal_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("deals.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "author_admin_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("admin_users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("activity_type", sa.String(32), nullable=False),
        sa.Column("outcome", sa.String(64), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("is_buyer_visible", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_utc", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "quotes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "deal_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("deals.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("quote_number", sa.String(48), nullable=False, unique=True),
        sa.Column("quote_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="Draft"),
        sa.Column("plan_code", sa.String(64), nullable=False),
        sa.Column("seats", sa.Integer(), nullable=False),
        sa.Column("currency_code", sa.String(3), nullable=False),
        sa.Column("billing_interval", sa.String(32), nullable=False),
        sa.Column("contract_term_months", sa.Integer(), nullable=False),
        sa.Column("payment_terms", sa.String(24), nullable=False, server_default="net_30"),
        sa.Column("discount_bps", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("subtotal_minor", sa.BigInteger(), nullable=False),
        sa.Column("discount_minor", sa.BigInteger(), nullable=False),
        sa.Column("tax_name", sa.String(32), nullable=False),
        sa.Column("tax_rate_bps", sa.Integer(), nullable=False),
        sa.Column("tax_minor", sa.BigInteger(), nullable=False),
        sa.Column("total_minor", sa.BigInteger(), nullable=False),
        sa.Column("terms_version", sa.String(32), nullable=False, server_default="2026-Q1"),
        sa.Column("expires_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "accepted_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("accepted_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("po_number", sa.String(128), nullable=True),
        sa.Column("po_storage_key", sa.String(512), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("deal_id", "quote_version", name="uq_deal_quote_version"),
    )

    op.create_table(
        "quote_line_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "quote_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("quotes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("item_type", sa.String(16), nullable=False),
        sa.Column("item_code", sa.String(64), nullable=False),
        sa.Column("description", sa.String(255), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("duration_months", sa.Integer(), nullable=False),
        sa.Column("unit_price_minor", sa.BigInteger(), nullable=False),
        sa.Column("line_total_minor", sa.BigInteger(), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
    )

    op.create_table(
        "approval_policies",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("code", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("gate_type", sa.String(32), nullable=False),
        sa.Column("condition_jsonb", postgresql.JSONB(), nullable=False),
        sa.Column("required_role_code", sa.String(64), nullable=False),
        sa.Column("sla_warn_hours", sa.Integer(), nullable=False, server_default="24"),
        sa.Column("sla_escalate_hours", sa.Integer(), nullable=False, server_default="48"),
        sa.Column(
            "escalate_to_role_code", sa.String(64), nullable=False, server_default="super_admin"
        ),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "approval_gates",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "deal_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("deals.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "quote_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("quotes.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "policy_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("approval_policies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("gate_type", sa.String(32), nullable=False),
        sa.Column("required_role_code", sa.String(64), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="Pending"),
        sa.Column(
            "assigned_admin_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("admin_users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "decided_by_admin_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("admin_users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("sla_warn_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sla_escalate_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_approval_gates_deal_quote", "approval_gates", ["deal_id", "quote_id"])
    op.create_index(
        "ix_approval_gates_role_status", "approval_gates", ["required_role_code", "status"]
    )


def downgrade() -> None:
    for table in [
        "approval_gates",
        "approval_policies",
        "quote_line_items",
        "quotes",
        "deal_activities",
        "deals",
    ]:
        op.drop_table(table)
