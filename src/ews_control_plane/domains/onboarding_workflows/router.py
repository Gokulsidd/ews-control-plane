"""FastAPI routes for PLG Self-Serve Signup and Signed Stripe Webhooks."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import get_db_session
from ews_control_plane.domains.identity_access.dependencies import (
    CustomerPrincipal,
    get_current_customer_user,
)
from ews_control_plane.domains.onboarding_workflows.schemas import (
    PlgSignupRequest,
    PlgSignupResponse,
    WebhookAckResponse,
)
from ews_control_plane.domains.onboarding_workflows.service import OnboardingService

plg_router = APIRouter(prefix="/plg", tags=["Public — PLG Self-Serve"])
webhooks_router = APIRouter(prefix="/webhooks", tags=["Webhooks — Billing Providers"])


@plg_router.post("/signup", response_model=PlgSignupResponse, status_code=status.HTTP_201_CREATED)
async def plg_signup(
    req: PlgSignupRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    customer: CustomerPrincipal = Depends(get_current_customer_user),
    session: AsyncSession = Depends(get_db_session),
) -> PlgSignupResponse:
    return await OnboardingService.plg_signup(
        session, req, customer=customer, idempotency_key=idempotency_key
    )


@webhooks_router.post("/stripe", response_model=WebhookAckResponse)
async def stripe_webhook(
    request: Request,
    stripe_signature: str | None = Header(default=None, alias="Stripe-Signature"),
    session: AsyncSession = Depends(get_db_session),
) -> WebhookAckResponse:
    raw_body = await request.body()
    return await OnboardingService.handle_stripe_webhook(
        session, raw_body=raw_body, signature_header=stripe_signature
    )
