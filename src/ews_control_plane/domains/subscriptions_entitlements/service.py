"""Entitlement calculation, Ed25519 signing, offline artifacts & DMS tenant resolution."""

from __future__ import annotations

import secrets
import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import ensure_utc, utc_now
from ews_control_plane.core.errors import ForbiddenError, NotFoundError
from ews_control_plane.core.ids import new_uuid7
from ews_control_plane.core.security import (
    get_ed25519_manager,
    get_envelope_cipher,
    normalize_email,
    sha256_bytes,
)
from ews_control_plane.domains.audit_governance.service import AuditService
from ews_control_plane.domains.catalog_cpq.models import Plan, RegionCell
from ews_control_plane.domains.events_outbox.service import OutboxService
from ews_control_plane.domains.identity_access.models import User
from ews_control_plane.domains.subscriptions_entitlements.models import (
    EntitlementSnapshot,
    LicenseArtifact,
    Subscription,
    SubscriptionItem,
)
from ews_control_plane.domains.subscriptions_entitlements.schemas import (
    EntitlementSnapshotResponse,
    TenantResolveRequest,
    TenantResolveResponse,
)
from ews_control_plane.domains.workspaces_fleet.models import Workspace, WorkspaceMembership

CROCKFORD_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def _generate_license_code() -> tuple[str, str]:
    groups = ["".join(secrets.choice(CROCKFORD_ALPHABET) for _ in range(4)) for _ in range(3)]
    raw = f"EWS-{groups[0]}-{groups[1]}-{groups[2]}"
    masked = f"EWS-****-{groups[2]}"
    return raw, masked


class EntitlementService:
    """Computes authoritative EntitlementSnapshots and issues signed Ed25519 capability tokens."""

    @classmethod
    async def compute_and_issue_snapshot(
        cls,
        session: AsyncSession,
        *,
        workspace: Workspace,
        subscription: Subscription,
        cell: RegionCell,
        actor_type: str,
        actor_id: str,
    ) -> EntitlementSnapshot:
        plan = (
            await session.execute(select(Plan).where(Plan.code == subscription.plan_code))
        ).scalar_one()

        items = (
            (
                await session.execute(
                    select(SubscriptionItem).where(
                        SubscriptionItem.subscription_id == subscription.id
                    )
                )
            )
            .scalars()
            .all()
        )

        storage_gb = plan.included_storage_gb
        features = dict(plan.default_features_jsonb)
        ai_quota = 250_000 if features.get("ai_classification") else 25_000

        for item in items:
            if item.item_type == "addon" and item.item_code == "storage_1tb":
                storage_gb += item.quantity * 1024
            elif item.item_type == "addon" and item.item_code == "ai_copilot_pack":
                features["ai_classification"] = True
                ai_quota += item.quantity * 500_000

        read_only = subscription.status == "GraceReadOnly"
        features["read_only_mode"] = read_only

        max_ver = (
            await session.execute(
                select(func.coalesce(func.max(EntitlementSnapshot.snapshot_version), 0)).where(
                    EntitlementSnapshot.workspace_id == workspace.id
                )
            )
        ).scalar_one()
        next_ver = int(max_ver) + 1

        now = utc_now()
        expires_utc = ensure_utc(subscription.current_period_end_utc)
        ttl_seconds = max(3600, int((expires_utc - now).total_seconds()))
        # Capability JWT expires after max 24h so DMS nodes refresh periodically while zero-SPOF
        jwt_ttl = min(ttl_seconds, 86_400)

        key_mgr = get_ed25519_manager()
        capability_jwt = key_mgr.sign_capability_token(
            {
                "workspace_id": str(workspace.id),
                "org_id": str(workspace.organization_id),
                "ext_dp_id": workspace.external_dp_workspace_id,
                "plan": subscription.plan_code,
                "snapshot_version": next_ver,
                "seat_limit": subscription.seat_count,
                "storage_gb": storage_gb,
                "features": features,
                "read_only_mode": read_only,
                "residency_zone": workspace.residency_zone,
            },
            ttl_seconds=jwt_ttl,
        )

        snapshot = EntitlementSnapshot(
            id=new_uuid7(),
            workspace_id=workspace.id,
            subscription_id=subscription.id,
            snapshot_version=next_ver,
            seat_limit=subscription.seat_count,
            storage_quota_gb=storage_gb,
            features_jsonb=features,
            ai_monthly_token_quota=ai_quota,
            read_only_mode=read_only,
            effective_from_utc=now,
            expires_utc=expires_utc,
            signing_kid=key_mgr.kid,
            signed_capability_jwt=capability_jwt,
        )
        session.add(snapshot)
        workspace.seat_limit = subscription.seat_count
        workspace.version += 1
        await session.flush()

        # Derive offline Ed25519 LicenseArtifact ONLY for on-premises or legacy XT cells
        if workspace.deployment_model == "on_premises" or cell.adapter_type == "xt_onedrive_shim":
            raw_code, masked = _generate_license_code()
            encrypted_bundle = get_envelope_cipher().encrypt_json(
                {
                    "code": raw_code,
                    "capabilityJwt": capability_jwt,
                    "workspaceId": str(workspace.id),
                }
            )
            session.add(
                LicenseArtifact(
                    id=new_uuid7(),
                    workspace_id=workspace.id,
                    entitlement_snapshot_id=snapshot.id,
                    masked_code=masked,
                    code_sha256=sha256_bytes(raw_code),
                    signing_kid=key_mgr.kid,
                    signed_bundle_enc=encrypted_bundle,
                    status="Active",
                    issued_by_actor=f"{actor_type}:{actor_id}",
                    expires_utc=expires_utc,
                )
            )

        await OutboxService.enqueue(
            session,
            subject=f"ews.v1.entitlements.{cell.cell_code}.updated",
            aggregate_type="entitlement_snapshot",
            aggregate_id=str(snapshot.id),
            event_type="ews.entitlement.updated.v1",
            data={
                "workspaceId": str(workspace.id),
                "externalWorkspaceId": workspace.external_dp_workspace_id,
                "snapshotVersion": next_ver,
                "seatLimit": snapshot.seat_limit,
                "storageQuotaGb": snapshot.storage_quota_gb,
                "readOnlyMode": read_only,
                "capabilityToken": capability_jwt,
            },
        )
        await AuditService.record(
            session,
            actor_type=actor_type,
            actor_id=actor_id,
            action="entitlement.snapshot_issued",
            entity_type="entitlement_snapshot",
            entity_id=str(snapshot.id),
            after={
                "workspaceId": str(workspace.id),
                "snapshotVersion": next_ver,
                "seatLimit": snapshot.seat_limit,
                "planCode": subscription.plan_code,
            },
        )
        return snapshot

    @classmethod
    async def get_latest_snapshot(
        cls, session: AsyncSession, *, workspace_id: uuid.UUID
    ) -> EntitlementSnapshotResponse:
        snap = (
            await session.execute(
                select(EntitlementSnapshot)
                .where(EntitlementSnapshot.workspace_id == workspace_id)
                .order_by(EntitlementSnapshot.snapshot_version.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if snap is None:
            raise NotFoundError(
                "No entitlement snapshot found for workspace.", code="NO_ENTITLEMENT"
            )
        return EntitlementSnapshotResponse.model_validate(snap)

    @classmethod
    async def resolve_dms_tenant(
        cls, session: AsyncSession, req: TenantResolveRequest
    ) -> TenantResolveResponse:
        """Called by DocumentWorkspace on SSO login to verify active membership & capabilities."""
        ws = (
            await session.execute(
                select(Workspace).where(
                    Workspace.slug == req.workspace_slug.strip().lower(),
                    Workspace.deleted_utc.is_(None),
                )
            )
        ).scalar_one_or_none()
        if ws is None:
            raise NotFoundError("Workspace not found.", code="WORKSPACE_NOT_FOUND")
        if ws.status not in ("Active", "GraceReadOnly"):
            raise ForbiddenError(
                f"Workspace is currently '{ws.status}' and cannot accept sign-ins.",
                code="WORKSPACE_SUSPENDED_OR_INACTIVE",
            )

        email = normalize_email(str(req.email))
        row = (
            await session.execute(
                select(WorkspaceMembership, User)
                .join(User, User.id == WorkspaceMembership.user_id)
                .where(
                    WorkspaceMembership.workspace_id == ws.id,
                    User.email == email,
                    WorkspaceMembership.deleted_utc.is_(None),
                )
            )
        ).first()
        if row is None:
            raise ForbiddenError(
                "User is not a member of this workspace.", code="WORKSPACE_ACCESS_DENIED"
            )
        membership, user = row
        if not membership.is_active or user.status != "Active":
            raise ForbiddenError("User membership is deactivated.", code="MEMBERSHIP_INACTIVE")

        snap = await cls.get_latest_snapshot(session, workspace_id=ws.id)
        return TenantResolveResponse(
            allowed=True,
            workspace_id=ws.id,
            external_dp_workspace_id=ws.external_dp_workspace_id,
            workspace_url=ws.workspace_url,
            residency_zone=ws.residency_zone,
            member_role=membership.role,
            read_only_mode=snap.read_only_mode or ws.status == "GraceReadOnly",
            capability_token=snap.signed_capability_jwt,
        )

    @staticmethod
    def period_end_for_interval(interval: str) -> timedelta:
        days = {"monthly": 30, "quarterly": 90, "annual": 365, "multi_year": 1095}
        return timedelta(days=days.get(interval, 30))
