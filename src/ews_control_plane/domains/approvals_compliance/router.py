"""FastAPI Ops routes for Parallel Approval Inbox, Gate Decisions, SLA Sweep & Policies."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import get_db_session
from ews_control_plane.domains.approvals_compliance.schemas import (
    ApprovalDecisionRequest,
    ApprovalDecisionResponse,
    ApprovalGateResponse,
    ApprovalPolicyCreateRequest,
    ApprovalPolicyResponse,
)
from ews_control_plane.domains.approvals_compliance.service import ApprovalService
from ews_control_plane.domains.identity_access.dependencies import OpsPrincipal, require_ops_admin

approvals_router = APIRouter(prefix="/ops/approvals", tags=["Ops — Parallel Approvals"])
policies_router = APIRouter(prefix="/ops/policies/approvals", tags=["Ops — Approval Policies"])


@approvals_router.get("/inbox", response_model=list[ApprovalGateResponse])
async def list_approval_inbox(
    status: str | None = Query(default="Open"),
    principal: OpsPrincipal = Depends(require_ops_admin("deals:read")),
    session: AsyncSession = Depends(get_db_session),
) -> list[ApprovalGateResponse]:
    return await ApprovalService.list_inbox(session, principal=principal, status_filter=status)


@approvals_router.post("/{gate_id}/decide", response_model=ApprovalDecisionResponse)
async def decide_approval_gate(
    gate_id: uuid.UUID,
    req: ApprovalDecisionRequest,
    principal: OpsPrincipal = Depends(require_ops_admin("deals:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApprovalDecisionResponse:
    return await ApprovalService.decide_gate(session, gate_id=gate_id, req=req, principal=principal)


@approvals_router.post("/sweep-sla")
async def sweep_approval_slas(
    _principal: OpsPrincipal = Depends(require_ops_admin("policies:manage")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, int]:
    count = await ApprovalService.sweep_sla_escalations(session)
    return {"escalatedCount": count}


@policies_router.get("", response_model=list[ApprovalPolicyResponse])
async def list_approval_policies(
    _principal: OpsPrincipal = Depends(require_ops_admin("deals:read")),
    session: AsyncSession = Depends(get_db_session),
) -> list[ApprovalPolicyResponse]:
    return await ApprovalService.list_policies(session)


@policies_router.post(
    "", response_model=ApprovalPolicyResponse, status_code=status.HTTP_201_CREATED
)
async def create_approval_policy(
    req: ApprovalPolicyCreateRequest,
    principal: OpsPrincipal = Depends(require_ops_admin("policies:manage")),
    session: AsyncSession = Depends(get_db_session),
) -> ApprovalPolicyResponse:
    return await ApprovalService.create_policy(session, req, actor=principal)
