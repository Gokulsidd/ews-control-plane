"""Phase 2: Workspaces fleet, memberships, provisioning steps, subscriptions, entitlements, outbox, webhooks.

Revision ID: 0002_phase2_plg_workspaces
Revises: 0001_phase1_core_foundation
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_phase2_plg_workspaces"
down_revision: str | None = "0001_phase1_core_foundation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "workspaces",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_code", sa.String(32), nullable=False, unique=True),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("environment", sa.String(24), nullable=False, server_default="production"),
        sa.Column("deployment_model", sa.String(32), nullable=False, server_default="cloud_shared"),
        sa.Column(
            "region_cell_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("region_cells.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("residency_zone", sa.String(32), nullable=False),
        sa.Column("slug", postgresql.CITEXT(), nullable=False, unique=True),
        sa.Column("workspace_url", sa.String(512), nullable=True),
        sa.Column("external_dp_workspace_id", sa.String(128), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="Queued"),
        sa.Column("temporal_provision_workflow_id", sa.String(160), nullable=True),
        sa.Column("active_seats", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("seat_limit", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("provisioned_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_utc", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_workspaces_org_status", "workspaces", ["organization_id", "status"])
    op.create_index("ix_workspaces_cell_status", "workspaces", ["region_cell_id", "status"])

    op.create_table(
        "workspace_memberships",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("external_dp_user_id", sa.String(128), nullable=True),
        sa.Column("scim_external_id", sa.String(128), nullable=True),
        sa.Column("role", sa.String(32), nullable=False, server_default="member"),
        sa.Column("seat_consuming", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("provisioned_via", sa.String(24), nullable=False, server_default="manual"),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_utc", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_ws_memberships_ws_user", "workspace_memberships", ["workspace_id", "user_id"])
    op.execute(
        "CREATE UNIQUE INDEX uq_ws_memberships_active ON workspace_memberships "
        "(workspace_id, user_id) WHERE deleted_utc IS NULL"
    )

    op.create_table(
        "provisioning_step_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("workflow_id", sa.String(160), nullable=False),
        sa.Column("step_order", sa.Integer(), nullable=False),
        sa.Column("step_code", sa.String(64), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("external_ref", sa.String(255), nullable=True),
        sa.Column("started_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_utc", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_prov_steps_ws_order", "provisioning_step_logs", ["workspace_id", "step_order"])

    op.create_table(
        "subscriptions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_quote_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("billing_engine", sa.String(32), nullable=False),
        sa.Column("stripe_subscription_id", sa.String(128), nullable=True, unique=True),
        sa.Column("stripe_checkout_session_id", sa.String(160), nullable=True, unique=True),
        sa.Column("plan_code", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("billing_interval", sa.String(32), nullable=False),
        sa.Column("currency_code", sa.String(3), nullable=False),
        sa.Column("seat_count", sa.Integer(), nullable=False),
        sa.Column("current_period_start_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("current_period_end_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("grace_ends_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("auto_renew", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("cancel_at_period_end", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_subscriptions_org_id", "subscriptions", ["organization_id"])
    op.create_index("ix_subscriptions_ws_id", "subscriptions", ["workspace_id"])

    op.create_table(
        "subscription_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "subscription_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("subscriptions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("item_type", sa.String(16), nullable=False),
        sa.Column("item_code", sa.String(64), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency_code", sa.String(3), nullable=False),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_utc", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "entitlement_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "subscription_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("subscriptions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("snapshot_version", sa.Integer(), nullable=False),
        sa.Column("seat_limit", sa.Integer(), nullable=False),
        sa.Column("storage_quota_gb", sa.Integer(), nullable=False),
        sa.Column("features_jsonb", postgresql.JSONB(), nullable=False),
        sa.Column("ai_monthly_token_quota", sa.BigInteger(), nullable=False),
        sa.Column("read_only_mode", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("effective_from_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("signing_kid", sa.String(64), nullable=False),
        sa.Column("signed_capability_jwt", sa.Text(), nullable=False),
        sa.Column("synced_to_dp_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("workspace_id", "snapshot_version", name="uq_ws_entitlement_ver"),
    )

    op.create_table(
        "license_artifacts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "entitlement_snapshot_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("entitlement_snapshots.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("masked_code", sa.String(32), nullable=False),
        sa.Column("code_sha256", sa.LargeBinary(32), nullable=False, unique=True),
        sa.Column("external_xt_token_id", sa.String(128), nullable=True),
        sa.Column("signing_kid", sa.String(64), nullable=False),
        sa.Column("signed_bundle_enc", sa.LargeBinary(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="Active"),
        sa.Column("issued_by_actor", sa.String(128), nullable=False),
        sa.Column("issued_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoke_reason", sa.Text(), nullable=True),
    )

    op.create_table(
        "outbox_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("event_id", postgresql.UUID(as_uuid=True), nullable=False, unique=True),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("aggregate_type", sa.String(64), nullable=False),
        sa.Column("aggregate_id", sa.String(128), nullable=False),
        sa.Column("event_type", sa.String(128), nullable=False),
        sa.Column("schema_version", sa.String(16), nullable=False, server_default="1.0"),
        sa.Column("payload_jsonb", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_utc", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_outbox_pending_poll", "outbox_events", ["status", "next_attempt_utc"])
    op.create_index("ix_outbox_aggregate", "outbox_events", ["aggregate_type", "aggregate_id"])

    op.create_table(
        "webhook_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("provider_event_id", sa.String(160), nullable=False),
        sa.Column("event_type", sa.String(128), nullable=False),
        sa.Column("signature_verified", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("payload_jsonb", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="received"),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("received_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_utc", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("provider", "provider_event_id", name="uq_webhook_provider_event"),
    )


def downgrade() -> None:
    for table in [
        "webhook_events",
        "outbox_events",
        "license_artifacts",
        "entitlement_snapshots",
        "subscription_items",
        "subscriptions",
        "provisioning_step_logs",
        "workspace_memberships",
        "workspaces",
    ]:
        op.drop_table(table)
