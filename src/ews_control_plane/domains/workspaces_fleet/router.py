"""FastAPI routes for Customer Console Workspaces/Members and Ops Fleet."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import get_db_session
from ews_control_plane.core.errors import NotFoundError
from ews_control_plane.domains.identity_access.dependencies import (
    CustomerPrincipal,
    OpsPrincipal,
    get_current_customer_user,
    require_ops_admin,
)
from ews_control_plane.domains.workspaces_fleet.models import Workspace
from ews_control_plane.domains.workspaces_fleet.schemas import (
    MemberAddRequest,
    WorkspaceMemberResponse,
    WorkspaceResponse,
)
from ews_control_plane.domains.workspaces_fleet.service import WorkspaceService

console_router = APIRouter(prefix="/console", tags=["Customer Console — Workspaces & Members"])
ops_router = APIRouter(prefix="/ops/workspaces", tags=["Ops — Multi-Region Fleet"])


@console_router.get("/orgs/{org_id}/workspaces", response_model=list[WorkspaceResponse])
async def list_console_workspaces(
    org_id: uuid.UUID,
    _customer: CustomerPrincipal = Depends(get_current_customer_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[WorkspaceResponse]:
    return await WorkspaceService.list_org_workspaces(session, org_id=org_id)


@console_router.get("/workspaces/{workspace_id}", response_model=WorkspaceResponse)
async def get_console_workspace(
    workspace_id: uuid.UUID,
    _customer: CustomerPrincipal = Depends(get_current_customer_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkspaceResponse:
    ws = (
        await session.execute(
            select(Workspace).where(Workspace.id == workspace_id, Workspace.deleted_utc.is_(None))
        )
    ).scalar_one_or_none()
    if ws is None:
        raise NotFoundError("Workspace not found.", code="WORKSPACE_NOT_FOUND")
    return await WorkspaceService.to_response(session, ws, include_steps=True)


@console_router.get(
    "/workspaces/{workspace_id}/members", response_model=list[WorkspaceMemberResponse]
)
async def list_workspace_members(
    workspace_id: uuid.UUID,
    _customer: CustomerPrincipal = Depends(get_current_customer_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[WorkspaceMemberResponse]:
    return await WorkspaceService.list_members(session, workspace_id=workspace_id)


@console_router.post(
    "/workspaces/{workspace_id}/members",
    response_model=WorkspaceMemberResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_workspace_member(
    workspace_id: uuid.UUID,
    req: MemberAddRequest,
    customer: CustomerPrincipal = Depends(get_current_customer_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkspaceMemberResponse:
    return await WorkspaceService.add_member(
        session,
        workspace_id=workspace_id,
        req=req,
        actor_type="customer",
        actor_id=str(customer.user_id),
        actor_email=customer.email,
    )


@ops_router.get("", response_model=list[WorkspaceResponse])
async def list_ops_fleet_workspaces(
    principal: OpsPrincipal = Depends(require_ops_admin("workspaces:read")),
    session: AsyncSession = Depends(get_db_session),
) -> list[WorkspaceResponse]:
    return await WorkspaceService.list_fleet_for_ops(session, principal=principal)
