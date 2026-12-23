"""FastAPI routes for Workspace Entitlements & Data Plane Tenant Resolution."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import get_db_session
from ews_control_plane.domains.identity_access.dependencies import (
    CustomerPrincipal,
    OpsPrincipal,
    get_current_customer_user,
    require_ops_admin,
)
from ews_control_plane.domains.subscriptions_entitlements.schemas import (
    EntitlementSnapshotResponse,
    TenantResolveRequest,
    TenantResolveResponse,
)
from ews_control_plane.domains.subscriptions_entitlements.service import EntitlementService

console_router = APIRouter(prefix="/console/workspaces", tags=["Customer Console — Entitlements"])
ops_router = APIRouter(prefix="/ops/workspaces", tags=["Ops — Entitlements"])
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


@dp_router.post("/tenant-resolve", response_model=TenantResolveResponse)
async def resolve_dms_tenant(
    req: TenantResolveRequest,
    session: AsyncSession = Depends(get_db_session),
) -> TenantResolveResponse:
    return await EntitlementService.resolve_dms_tenant(session, req)
