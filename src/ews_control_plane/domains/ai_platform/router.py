"""FastAPI routes for Portal Hybrid-RAG Chatbot and HITL Enterprise Ops Copilot."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import get_db_session
from ews_control_plane.domains.ai_platform.schemas import (
    KbDocumentIngestRequest,
    OpsCopilotAssessmentResponse,
    PortalChatRequest,
    PortalChatResponse,
    PortalEscalateRequest,
    PortalEscalateResponse,
    PortalFeedbackRequest,
)
from ews_control_plane.domains.ai_platform.service import AiPlatformService
from ews_control_plane.domains.identity_access.dependencies import OpsPrincipal, require_ops_admin

portal_ai_router = APIRouter(prefix="/ai/portal", tags=["AI — Portal Hybrid-RAG Chatbot"])
ops_ai_router = APIRouter(prefix="/ai/ops", tags=["AI — Enterprise Ops Copilot"])


@portal_ai_router.post("/chat", response_model=PortalChatResponse)
async def portal_chat(
    req: PortalChatRequest,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> PortalChatResponse:
    client_ip = request.client.host if request.client else "unknown"
    return await AiPlatformService.portal_chat(session, req, client_ip=client_ip)


@portal_ai_router.post(
    "/escalate", response_model=PortalEscalateResponse, status_code=status.HTTP_201_CREATED
)
async def portal_escalate(
    req: PortalEscalateRequest,
    session: AsyncSession = Depends(get_db_session),
) -> PortalEscalateResponse:
    return await AiPlatformService.escalate_lead(session, req)


@portal_ai_router.post("/feedback")
async def portal_feedback(
    req: PortalFeedbackRequest,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    return await AiPlatformService.record_feedback(
        session, message_id=req.message_id, score=req.score
    )


@ops_ai_router.post("/kb/ingest", status_code=status.HTTP_201_CREATED)
async def ingest_kb_document(
    req: KbDocumentIngestRequest,
    _principal: OpsPrincipal = Depends(require_ops_admin("policies:manage")),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    chunks = await AiPlatformService.ingest_kb_document(session, req)
    return {"slug": req.slug, "chunksIndexed": chunks}


@ops_ai_router.post("/deals/{deal_id}/risk-assessment", response_model=OpsCopilotAssessmentResponse)
async def run_deal_risk_assessment(
    deal_id: uuid.UUID,
    principal: OpsPrincipal = Depends(require_ops_admin("deals:read")),
    session: AsyncSession = Depends(get_db_session),
) -> OpsCopilotAssessmentResponse:
    return await AiPlatformService.run_deal_kyc_risk_scan(
        session, deal_id=deal_id, principal=principal
    )


@ops_ai_router.post(
    "/deals/{deal_id}/summarize-activities", response_model=OpsCopilotAssessmentResponse
)
async def summarize_deal_activities(
    deal_id: uuid.UUID,
    principal: OpsPrincipal = Depends(require_ops_admin("deals:read")),
    session: AsyncSession = Depends(get_db_session),
) -> OpsCopilotAssessmentResponse:
    return await AiPlatformService.summarize_deal_activities(
        session, deal_id=deal_id, principal=principal
    )


@ops_ai_router.post("/deals/{deal_id}/draft-reply", response_model=OpsCopilotAssessmentResponse)
async def draft_buyer_reply(
    deal_id: uuid.UUID,
    locale: Literal["en", "th"] = Query(default="en"),
    principal: OpsPrincipal = Depends(require_ops_admin("deals:read")),
    session: AsyncSession = Depends(get_db_session),
) -> OpsCopilotAssessmentResponse:
    return await AiPlatformService.draft_buyer_reply(
        session, deal_id=deal_id, locale=locale, principal=principal
    )
