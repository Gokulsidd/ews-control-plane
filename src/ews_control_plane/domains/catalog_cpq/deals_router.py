"""FastAPI routes for Enterprise Intake, Ops Deals/CPQ Quotes/Activities & Customer Quotes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import get_db_session
from ews_control_plane.domains.catalog_cpq.deals_schemas import (
    DealActivityCreateRequest,
    DealActivityResponse,
    DealActivityUpdateRequest,
    DealResponse,
    EnterpriseIntakeRequest,
    QuoteAcceptRequest,
    QuoteAcceptResponse,
    QuoteCreateRequest,
    QuoteResponse,
)
from ews_control_plane.domains.catalog_cpq.deals_service import DealsCpqService
from ews_control_plane.domains.identity_access.dependencies import (
    CustomerPrincipal,
    OpsPrincipal,
    get_current_customer_user,
    require_ops_admin,
)

enterprise_router = APIRouter(prefix="/enterprise", tags=["Public — Enterprise Intake"])
console_quotes_router = APIRouter(prefix="/console/orgs", tags=["Customer Console — Quotes & POs"])
ops_deals_router = APIRouter(prefix="/ops", tags=["Ops — Deals & CPQ Quotes"])


@enterprise_router.post("/intake", response_model=DealResponse, status_code=status.HTTP_201_CREATED)
async def submit_enterprise_intake(
    req: EnterpriseIntakeRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    customer: CustomerPrincipal = Depends(get_current_customer_user),
    session: AsyncSession = Depends(get_db_session),
) -> DealResponse:
    return await DealsCpqService.submit_enterprise_intake(
        session, req, customer=customer, idempotency_key=idempotency_key
    )


@console_quotes_router.get("/{org_id}/quotes", response_model=list[QuoteResponse])
async def list_console_quotes(
    org_id: uuid.UUID,
    _customer: CustomerPrincipal = Depends(get_current_customer_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[QuoteResponse]:
    return await DealsCpqService.list_org_quotes_for_customer(session, org_id=org_id)


@console_quotes_router.post(
    "/{org_id}/quotes/{quote_id}/accept", response_model=QuoteAcceptResponse
)
async def accept_console_quote(
    org_id: uuid.UUID,
    quote_id: uuid.UUID,
    req: QuoteAcceptRequest,
    customer: CustomerPrincipal = Depends(get_current_customer_user),
    session: AsyncSession = Depends(get_db_session),
) -> QuoteAcceptResponse:
    return await DealsCpqService.accept_quote_as_customer(
        session, org_id=org_id, quote_id=quote_id, req=req, customer=customer
    )


@ops_deals_router.get("/deals", response_model=list[DealResponse])
async def list_ops_deals(
    stage: str | None = Query(default=None),
    principal: OpsPrincipal = Depends(require_ops_admin("deals:read")),
    session: AsyncSession = Depends(get_db_session),
) -> list[DealResponse]:
    return await DealsCpqService.list_deals_for_ops(session, principal=principal, stage=stage)


@ops_deals_router.get("/deals/{deal_id}", response_model=DealResponse)
async def get_ops_deal(
    deal_id: uuid.UUID,
    principal: OpsPrincipal = Depends(require_ops_admin("deals:read")),
    session: AsyncSession = Depends(get_db_session),
) -> DealResponse:
    return await DealsCpqService.get_deal_for_ops(session, deal_id=deal_id, principal=principal)


@ops_deals_router.post(
    "/deals/{deal_id}/quotes", response_model=QuoteResponse, status_code=status.HTTP_201_CREATED
)
async def create_deal_quote(
    deal_id: uuid.UUID,
    req: QuoteCreateRequest,
    principal: OpsPrincipal = Depends(require_ops_admin("quotes:create")),
    session: AsyncSession = Depends(get_db_session),
) -> QuoteResponse:
    return await DealsCpqService.create_quote_version(
        session, deal_id=deal_id, req=req, principal=principal
    )


@ops_deals_router.post("/quotes/{quote_id}/submit-for-approval", response_model=QuoteResponse)
async def submit_quote_for_approval(
    quote_id: uuid.UUID,
    principal: OpsPrincipal = Depends(require_ops_admin("quotes:submit")),
    session: AsyncSession = Depends(get_db_session),
) -> QuoteResponse:
    return await DealsCpqService.submit_quote_for_approval(
        session, quote_id=quote_id, principal=principal
    )


@ops_deals_router.post(
    "/deals/{deal_id}/activities",
    response_model=DealActivityResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_deal_activity(
    deal_id: uuid.UUID,
    req: DealActivityCreateRequest,
    principal: OpsPrincipal = Depends(require_ops_admin("deals:write")),
    session: AsyncSession = Depends(get_db_session),
) -> DealActivityResponse:
    return await DealsCpqService.add_activity(
        session, deal_id=deal_id, req=req, principal=principal
    )


@ops_deals_router.patch(
    "/deals/{deal_id}/activities/{activity_id}", response_model=DealActivityResponse
)
async def update_deal_activity(
    deal_id: uuid.UUID,
    activity_id: uuid.UUID,
    req: DealActivityUpdateRequest,
    principal: OpsPrincipal = Depends(require_ops_admin("deals:write")),
    session: AsyncSession = Depends(get_db_session),
) -> DealActivityResponse:
    return await DealsCpqService.update_activity(
        session, deal_id=deal_id, activity_id=activity_id, req=req, principal=principal
    )


@ops_deals_router.delete(
    "/deals/{deal_id}/activities/{activity_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_deal_activity(
    deal_id: uuid.UUID,
    activity_id: uuid.UUID,
    principal: OpsPrincipal = Depends(require_ops_admin("deals:write")),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    await DealsCpqService.delete_activity(
        session, deal_id=deal_id, activity_id=activity_id, principal=principal
    )
