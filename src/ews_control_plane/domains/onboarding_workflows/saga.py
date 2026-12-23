"""6-Step WorkspaceProvisioningSaga with reverse-order compensating rollbacks."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import utc_now
from ews_control_plane.core.ids import new_uuid7
from ews_control_plane.domains.audit_governance.service import AuditService
from ews_control_plane.domains.catalog_cpq.models import RegionCell
from ews_control_plane.domains.events_outbox.service import OutboxService
from ews_control_plane.domains.identity_access.models import User
from ews_control_plane.domains.organizations.models import Organization
from ews_control_plane.domains.subscriptions_entitlements.models import Subscription
from ews_control_plane.domains.subscriptions_entitlements.service import EntitlementService
from ews_control_plane.domains.workspaces_fleet.adapters import resolve_data_plane_adapter
from ews_control_plane.domains.workspaces_fleet.models import ProvisioningStepLog, Workspace
from ews_control_plane.domains.workspaces_fleet.schemas import MemberAddRequest
from ews_control_plane.domains.workspaces_fleet.service import WorkspaceService


class WorkspaceProvisioningSaga:
    """Executes deterministic 6-step workspace provisioning with automatic saga rollback."""

    @staticmethod
    async def _log_step(
        session: AsyncSession,
        *,
        workspace_id: uuid.UUID,
        workflow_id: str,
        order: int,
        code: str,
        status: str,
        detail: str | None = None,
        external_ref: str | None = None,
    ) -> ProvisioningStepLog:
        now = utc_now()
        step = ProvisioningStepLog(
            id=new_uuid7(),
            workspace_id=workspace_id,
            workflow_id=workflow_id,
            step_order=order,
            step_code=code,
            status=status,
            detail=detail,
            external_ref=external_ref,
            started_utc=now,
            completed_utc=now if status in ("completed", "failed", "compensated") else None,
        )
        session.add(step)
        await session.flush()
        return step

    @classmethod
    async def execute(
        cls,
        session: AsyncSession,
        *,
        workspace_id: uuid.UUID,
        subscription_id: uuid.UUID,
        owner_user_id: uuid.UUID,
        actor_type: str = "system",
        actor_id: str = "provisioning-saga",
        workflow_id: str | None = None,
    ) -> Workspace:
        """Run all 6 provisioning steps; compensate in reverse order on any unrecoverable error."""
        wf_id = workflow_id or f"saga-prov-{workspace_id}"

        ws = (
            await session.execute(select(Workspace).where(Workspace.id == workspace_id))
        ).scalar_one()
        org = (
            await session.execute(select(Organization).where(Organization.id == ws.organization_id))
        ).scalar_one()
        cell = (
            await session.execute(select(RegionCell).where(RegionCell.id == ws.region_cell_id))
        ).scalar_one()
        sub = (
            await session.execute(select(Subscription).where(Subscription.id == subscription_id))
        ).scalar_one()
        owner = (await session.execute(select(User).where(User.id == owner_user_id))).scalar_one()

        adapter = resolve_data_plane_adapter(cell)
        ws.status = "Provisioning"
        ws.temporal_provision_workflow_id = wf_id
        await session.flush()

        compensations: list[tuple[int, str, Callable[[], Awaitable[None]]]] = []
        created_ext_ws_id: str | None = None

        try:
            # Step 1: Reserve cell capacity
            cell.active_workspaces += 1
            await cls._log_step(
                session,
                workspace_id=ws.id,
                workflow_id=wf_id,
                order=1,
                code="reserve_cell_capacity",
                status="completed",
                detail=f"Reserved slot on cell {cell.cell_code} ({cell.residency_zone})",
            )

            async def _release_capacity() -> None:
                cell.active_workspaces = max(0, cell.active_workspaces - 1)

            compensations.append((1, "release_cell_capacity", _release_capacity))

            # Step 2: Create Data Plane workspace
            dp_ref = await adapter.create_workspace(
                workspace_id=str(ws.id),
                org_name=org.display_name,
                slug=ws.slug,
                residency_zone=ws.residency_zone,
                idempotency_key=f"{wf_id}:create_dp_workspace",
            )
            created_ext_ws_id = dp_ref.external_workspace_id
            ws.external_dp_workspace_id = dp_ref.external_workspace_id
            ws.workspace_url = dp_ref.workspace_url
            await cls._log_step(
                session,
                workspace_id=ws.id,
                workflow_id=wf_id,
                order=2,
                code="create_dp_workspace",
                status="completed",
                detail=f"Provisioned remote workspace at {dp_ref.workspace_url}",
                external_ref=dp_ref.external_workspace_id,
            )

            async def _deprovision_dp() -> None:
                if created_ext_ws_id is not None:
                    await adapter.deprovision_workspace(
                        external_workspace_id=created_ext_ws_id,
                        idempotency_key=f"{wf_id}:compensate_dp_workspace",
                    )
                ws.external_dp_workspace_id = None
                ws.workspace_url = None

            compensations.append((2, "deprovision_dp_workspace", _deprovision_dp))

            # Step 3: Compute & push signed Ed25519 EntitlementSnapshot
            snapshot = await EntitlementService.compute_and_issue_snapshot(
                session,
                workspace=ws,
                subscription=sub,
                cell=cell,
                actor_type=actor_type,
                actor_id=actor_id,
            )
            await adapter.push_entitlements(
                external_workspace_id=dp_ref.external_workspace_id,
                capability_jwt=snapshot.signed_capability_jwt,
                snapshot_summary={
                    "seatLimit": snapshot.seat_limit,
                    "storageQuotaGb": snapshot.storage_quota_gb,
                    "features": snapshot.features_jsonb,
                    "readOnlyMode": snapshot.read_only_mode,
                },
                idempotency_key=f"{wf_id}:push_entitlements:v{snapshot.snapshot_version}",
            )
            snapshot.synced_to_dp_utc = utc_now()
            await cls._log_step(
                session,
                workspace_id=ws.id,
                workflow_id=wf_id,
                order=3,
                code="push_entitlement_snapshot",
                status="completed",
                detail=f"Pushed Ed25519 capability token v{snapshot.snapshot_version}",
                external_ref=str(snapshot.id),
            )

            # Step 4: Bootstrap founding org_owner member & sync to Data Plane
            member = await WorkspaceService.add_member(
                session,
                workspace_id=ws.id,
                req=MemberAddRequest(
                    email=owner.email,
                    full_name=owner.full_name,
                    role="org_owner",
                    seat_consuming=True,
                ),
                actor_type=actor_type,
                actor_id=actor_id,
                provisioned_via="plg_bootstrap",
                commit=False,
            )
            synced_member = await adapter.sync_member(
                external_workspace_id=dp_ref.external_workspace_id,
                email=owner.email,
                full_name=owner.full_name,
                role="org_owner",
                is_active=True,
                idempotency_key=f"{wf_id}:bootstrap_admin",
            )
            await cls._log_step(
                session,
                workspace_id=ws.id,
                workflow_id=wf_id,
                order=4,
                code="bootstrap_org_admin",
                status="completed",
                detail=f"Bootstrapped org_owner {owner.email}",
                external_ref=synced_member.external_user_id or str(member.id),
            )

            # Step 5: Smoke-check workspace health
            healthy = await adapter.verify_health(
                external_workspace_id=dp_ref.external_workspace_id,
                workspace_url=dp_ref.workspace_url,
            )
            if not healthy:
                raise RuntimeError("Workspace health verification returned unhealthy.")
            await cls._log_step(
                session,
                workspace_id=ws.id,
                workflow_id=wf_id,
                order=5,
                code="verify_workspace_health",
                status="completed",
                detail="Workspace health probe succeeded",
            )

            # Step 6: Mark Active, publish NATS Outbox event & Audit
            ws.status = "Active"
            ws.provisioned_utc = utc_now()
            ws.version += 1
            org.status = "Active"
            org.version += 1

            await OutboxService.enqueue(
                session,
                subject=f"ews.v1.workspaces.{cell.cell_code}.provisioned",
                aggregate_type="workspace",
                aggregate_id=str(ws.id),
                event_type="ews.workspace.provisioned.v1",
                data={
                    "workspaceId": str(ws.id),
                    "organizationId": str(org.id),
                    "slug": ws.slug,
                    "workspaceUrl": ws.workspace_url,
                    "externalWorkspaceId": ws.external_dp_workspace_id,
                    "residencyZone": ws.residency_zone,
                },
            )
            await AuditService.record(
                session,
                actor_type=actor_type,
                actor_id=actor_id,
                action="workspace.provisioned",
                entity_type="workspace",
                entity_id=str(ws.id),
                after={
                    "status": "Active",
                    "workspaceUrl": ws.workspace_url,
                    "cellCode": cell.cell_code,
                },
            )
            await cls._log_step(
                session,
                workspace_id=ws.id,
                workflow_id=wf_id,
                order=6,
                code="finalize_active_and_notify",
                status="completed",
                detail="Workspace Active and CloudEvent enqueued to Outbox",
            )
            await session.commit()
            return ws

        except Exception as exc:
            # Record failure and execute registered compensations in strict reverse order!
            await cls._log_step(
                session,
                workspace_id=ws.id,
                workflow_id=wf_id,
                order=90,
                code="saga_failure_detected",
                status="failed",
                detail=str(exc),
            )
            for idx, (orig_order, comp_code, comp_fn) in enumerate(
                reversed(compensations), start=1
            ):
                await comp_fn()
                await cls._log_step(
                    session,
                    workspace_id=ws.id,
                    workflow_id=wf_id,
                    order=90 + idx,
                    code=comp_code,
                    status="compensated",
                    detail=f"Compensated forward step #{orig_order} after failure",
                )
            ws.status = "Failed"
            ws.version += 1
            await AuditService.record(
                session,
                actor_type=actor_type,
                actor_id=actor_id,
                action="workspace.provisioning_compensated",
                entity_type="workspace",
                entity_id=str(ws.id),
                after={"status": "Failed", "error": str(exc)},
            )
            await session.commit()
            raise
