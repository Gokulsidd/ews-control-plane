"""FastAPI Ops routes for inspecting and relaying Outbox events."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import get_db_session
from ews_control_plane.domains.events_outbox.service import OutboxEventResponse, OutboxService
from ews_control_plane.domains.identity_access.dependencies import OpsPrincipal, require_ops_admin

router = APIRouter(prefix="/ops/outbox", tags=["Ops — Events & Outbox"])


@router.get("/events", response_model=list[OutboxEventResponse])
async def list_outbox_events(
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _principal: OpsPrincipal = Depends(require_ops_admin("audit:read")),
    session: AsyncSession = Depends(get_db_session),
) -> list[OutboxEventResponse]:
    return await OutboxService.list_events(session, status_filter=status, limit=limit)


@router.post("/relay")
async def trigger_outbox_relay(
    _principal: OpsPrincipal = Depends(require_ops_admin("workspaces:override")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, int]:
    count = await OutboxService.relay_pending_batch(session)
    return {"publishedCount": count}
