"""FastAPI routes for Audit & Governance."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import get_db_session
from ews_control_plane.core.pagination import PageParams, PaginatedResponse
from ews_control_plane.domains.audit_governance.schemas import (
    AuditChainVerificationResponse,
    AuditLogResponse,
)
from ews_control_plane.domains.audit_governance.service import AuditService
from ews_control_plane.domains.identity_access.dependencies import (
    OpsPrincipal,
    require_ops_admin,
)

router = APIRouter(prefix="/ops/audit-logs", tags=["Ops — Audit & Governance"])


@router.get("", response_model=PaginatedResponse[AuditLogResponse])
async def list_audit_logs(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    entity_type: str | None = Query(default=None),
    action: str | None = Query(default=None),
    _principal: OpsPrincipal = Depends(require_ops_admin("audit:read")),
    session: AsyncSession = Depends(get_db_session),
) -> PaginatedResponse[AuditLogResponse]:
    return await AuditService.list_logs(
        session,
        page_params=PageParams(page=page, page_size=page_size),
        entity_type=entity_type,
        action=action,
    )


@router.post("/verify-chain", response_model=AuditChainVerificationResponse)
async def verify_audit_chain(
    _principal: OpsPrincipal = Depends(require_ops_admin("audit:verify")),
    session: AsyncSession = Depends(get_db_session),
) -> AuditChainVerificationResponse:
    return await AuditService.verify_chain(session)
