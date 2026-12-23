"""Subscription Renewal Stacking, Read-Only Grace Period & Dunning Suspension Engine."""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import ensure_utc, utc_now
from ews_control_plane.core.errors import NotFoundError
from ews_control_plane.domains.audit_governance.service import AuditService
from ews_control_plane.domains.catalog_cpq.models import RegionCell
from ews_control_plane.domains.events_outbox.service import OutboxService
from ews_control_plane.domains.identity_access.dependencies import OpsPrincipal
from ews_control_plane.domains.subscriptions_entitlements.models import Subscription
from ews_control_plane.domains.subscriptions_entitlements.schemas import SubscriptionResponse
from ews_control_plane.domains.subscriptions_entitlements.service import EntitlementService
from ews_control_plane.domains.workspaces_fleet.models import Workspace


class SubscriptionLifecycleService:
    """Handles stacked renewals and GraceReadOnly -> Suspended dunning transitions."""

    @classmethod
    async def renew_subscription(
        cls,
        session: AsyncSession,
        *,
        subscription_id: uuid.UUID,
        duration_months: int,
        actor: OpsPrincipal,
    ) -> SubscriptionResponse:
        sub = (
            await session.execute(
                select(Subscription).where(Subscription.id == subscription_id).with_for_update()
            )
        ).scalar_one_or_none()
        if sub is None:
            raise NotFoundError("Subscription not found.", code="SUBSCRIPTION_NOT_FOUND")

        ws = (
            await session.execute(
                select(Workspace).where(Workspace.id == sub.workspace_id).with_for_update()
            )
        ).scalar_one()
        cell = (
            await session.execute(select(RegionCell).where(RegionCell.id == ws.region_cell_id))
        ).scalar_one()

        now = utc_now()
        current_end = ensure_utc(sub.current_period_end_utc)
        # Stacked renewal math: GREATEST(now, current_expiry) + duration
        base_start = max(now, current_end)
        sub.current_period_end_utc = base_start + timedelta(days=30 * duration_months)
        sub.status = "Active"
        sub.grace_ends_utc = None
        sub.version += 1

        ws.status = "Active"
        ws.version += 1

        await EntitlementService.compute_and_issue_snapshot(
            session,
            workspace=ws,
            subscription=sub,
            cell=cell,
            actor_type="admin",
            actor_id=str(actor.admin_id),
        )
        await AuditService.record(
            session,
            actor_type="admin",
            actor_id=str(actor.admin_id),
            actor_email=actor.email,
            actor_role=actor.primary_role,
            action="subscription.renewed_stacked",
            entity_type="subscription",
            entity_id=str(sub.id),
            after={
                "durationMonths": duration_months,
                "newPeriodEndUtc": sub.current_period_end_utc.isoformat(),
            },
        )
        await session.commit()
        return SubscriptionResponse.model_validate(sub)

    @classmethod
    async def run_dunning_sweep(
        cls, session: AsyncSession, *, grace_days: int = 14
    ) -> dict[str, int]:
        """Move expired subs -> GraceReadOnly (Ed25519 push) and expired grace -> Suspended."""
        now = utc_now()
        entered_grace = 0
        suspended = 0

        # 1. Active subscriptions past period end -> GraceReadOnly + read_only_mode Ed25519 push
        active_subs = (
            (await session.execute(select(Subscription).where(Subscription.status == "Active")))
            .scalars()
            .all()
        )
        for sub in active_subs:
            if ensure_utc(sub.current_period_end_utc) <= now:
                ws = (
                    await session.execute(select(Workspace).where(Workspace.id == sub.workspace_id))
                ).scalar_one()
                cell = (
                    await session.execute(
                        select(RegionCell).where(RegionCell.id == ws.region_cell_id)
                    )
                ).scalar_one()
                sub.status = "GraceReadOnly"
                sub.grace_ends_utc = now + timedelta(days=grace_days)
                sub.version += 1
                ws.status = "GraceReadOnly"
                ws.version += 1
                await EntitlementService.compute_and_issue_snapshot(
                    session,
                    workspace=ws,
                    subscription=sub,
                    cell=cell,
                    actor_type="system",
                    actor_id="dunning-sweep",
                )
                entered_grace += 1

        # 2. GraceReadOnly subscriptions past grace_ends_utc -> Suspended
        grace_subs = (
            (
                await session.execute(
                    select(Subscription).where(Subscription.status == "GraceReadOnly")
                )
            )
            .scalars()
            .all()
        )
        for sub in grace_subs:
            if sub.grace_ends_utc is not None and ensure_utc(sub.grace_ends_utc) <= now:
                ws = (
                    await session.execute(select(Workspace).where(Workspace.id == sub.workspace_id))
                ).scalar_one()
                cell = (
                    await session.execute(
                        select(RegionCell).where(RegionCell.id == ws.region_cell_id)
                    )
                ).scalar_one()
                sub.status = "Suspended"
                sub.version += 1
                ws.status = "Suspended"
                ws.version += 1
                await OutboxService.enqueue(
                    session,
                    subject=f"ews.v1.workspaces.{cell.cell_code}.suspended",
                    aggregate_type="workspace",
                    aggregate_id=str(ws.id),
                    event_type="ews.workspace.suspended.v1",
                    data={"workspaceId": str(ws.id), "reason": "Grace period expired"},
                )
                await AuditService.record(
                    session,
                    actor_type="system",
                    actor_id="dunning-sweep",
                    action="workspace.suspended_grace_expired",
                    entity_type="workspace",
                    entity_id=str(ws.id),
                    after={"status": "Suspended"},
                )
                suspended += 1

        if entered_grace > 0 or suspended > 0:
            await session.commit()
        return {"enteredGraceCount": entered_grace, "suspendedCount": suspended}
