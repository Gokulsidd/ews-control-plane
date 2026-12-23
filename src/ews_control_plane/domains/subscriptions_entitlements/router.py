"""FastAPI routes for Workspace Entitlements & Data Plane Tenant Resolution."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import get_db_session
from ews_control_plane.domains.identity_access.dependencies import (
    CustomerPrincipal,
    OpsPrincipal,
    get_current_customer_user,
    require_ops_admin,
)
from ews_control_plane.domains.subscriptions_entitlements.lifecycle_service import (
    SubscriptionLifecycleService,
)
from ews_control_plane.domains.subscriptions_entitlements.schemas import (
    EntitlementSnapshotResponse,
    SubscriptionResponse,
    TenantResolveRequest,
    TenantResolveResponse,
)
from ews_control_plane.domains.subscriptions_entitlements.service import EntitlementService

console_router = APIRouter(prefix="/console/workspaces", tags=["Customer Console — Entitlements"])
ops_router = APIRouter(prefix="/ops/workspaces", tags=["Ops — Entitlements"])
ops_subs_router = APIRouter(prefix="/ops/subscriptions", tags=["Ops — Subscriptions & Dunning"])
dp_router = APIRouter(prefix="/dp/auth", tags=["Data Plane — DMS Integration"])


@console_router.get("/{workspace_id}/entitlements", response_model=EntitlementSnapshotResponse)
async def get_console_entitlements(
    workspace_id: uuid.UUID,
    _customer: CustomerPrincipal = Depends(get_current_customer_user),
    session: AsyncSession = Depends(get_db_session),
) -> EntitlementSnapshotResponse:
    return await EntitlementService.get_latest_snapshot(session, workspace_id=workspace_id)


@ops_router.get("/{workspace_id}/entitlements", response_model=EntitlementSnapshotResponse)
async def get_ops_entitlements(
    workspace_id: uuid.UUID,
    _principal: OpsPrincipal = Depends(require_ops_admin("workspaces:read")),
    session: AsyncSession = Depends(get_db_session),
) -> EntitlementSnapshotResponse:
    return await EntitlementService.get_latest_snapshot(session, workspace_id=workspace_id)


@ops_subs_router.post("/{subscription_id}/renew", response_model=SubscriptionResponse)
async def renew_subscription(
    subscription_id: uuid.UUID,
    duration_months: int = Query(default=12, ge=1, le=60),
    principal: OpsPrincipal = Depends(require_ops_admin("invoices:manage")),
    session: AsyncSession = Depends(get_db_session),
) -> SubscriptionResponse:
    return await SubscriptionLifecycleService.renew_subscription(
        session, subscription_id=subscription_id, duration_months=duration_months, actor=principal
    )


@ops_subs_router.post("/dunning-sweep")
async def trigger_dunning_sweep(
    grace_days: int = Query(default=14, ge=1, le=60),
    _principal: OpsPrincipal = Depends(require_ops_admin("invoices:manage")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, int]:
    return await SubscriptionLifecycleService.run_dunning_sweep(session, grace_days=grace_days)


@dp_router.post("/tenant-resolve", response_model=TenantResolveResponse)
async def resolve_dms_tenant(
    req: TenantResolveRequest,
    session: AsyncSession = Depends(get_db_session),
) -> TenantResolveResponse:
    return await EntitlementService.resolve_dms_tenant(session, req)
