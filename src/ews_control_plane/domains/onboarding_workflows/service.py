"""PLG Self-Serve Signup orchestrator & Idempotent Stripe Webhook processor."""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.config import get_settings
from ews_control_plane.core.db import utc_now
from ews_control_plane.core.errors import BadRequestError, NotFoundError
from ews_control_plane.core.idempotency import IdempotencyService
from ews_control_plane.core.ids import new_uuid7
from ews_control_plane.domains.audit_governance.service import AuditService
from ews_control_plane.domains.catalog_cpq.models import Plan
from ews_control_plane.domains.catalog_cpq.schemas import EstimateRequest
from ews_control_plane.domains.catalog_cpq.service import CatalogService
from ews_control_plane.domains.identity_access.dependencies import CustomerPrincipal
from ews_control_plane.domains.onboarding_workflows.models import WebhookEvent
from ews_control_plane.domains.onboarding_workflows.saga import WorkspaceProvisioningSaga
from ews_control_plane.domains.onboarding_workflows.schemas import (
    PlgSignupRequest,
    PlgSignupResponse,
    WebhookAckResponse,
)
from ews_control_plane.domains.onboarding_workflows.stripe_gateway import (
    StripeCheckoutGateway,
    verify_stripe_signature,
)
from ews_control_plane.domains.onboarding_workflows.temporal_workflows import (
    ProvisioningSagaInput,
    dispatch_temporal_provisioning_workflow,
)
from ews_control_plane.domains.organizations.models import Organization
from ews_control_plane.domains.organizations.service import OrganizationService
from ews_control_plane.domains.subscriptions_entitlements.models import (
    Subscription,
    SubscriptionItem,
)
from ews_control_plane.domains.subscriptions_entitlements.service import EntitlementService
from ews_control_plane.domains.workspaces_fleet.models import ProvisioningStepLog
from ews_control_plane.domains.workspaces_fleet.schemas import ProvisioningStepResponse
from ews_control_plane.domains.workspaces_fleet.service import WorkspaceService


class OnboardingService:
    """Orchestrates PLG Self-Serve Signup (Free instant & Stripe Paid) and Webhooks."""

    @classmethod
    async def plg_signup(
        cls,
        session: AsyncSession,
        req: PlgSignupRequest,
        *,
        customer: CustomerPrincipal,
        idempotency_key: str | None = None,
    ) -> PlgSignupResponse:
        idem = IdempotencyService()
        payload_dict = req.model_dump(mode="json")
        if idempotency_key:
            cached = await idem.lookup(
                session,
                idempotency_key=idempotency_key,
                route_key="POST:/plg/signup",
                actor_fingerprint=f"customer:{customer.user_id}",
                payload=payload_dict,
            )
            if cached is not None:
                return PlgSignupResponse.model_validate(cached[1])

        # 1. Verify plan is eligible for PLG self-serve
        plan = (
            await session.execute(
                select(Plan).where(Plan.code == req.plan_code, Plan.is_active.is_(True))
            )
        ).scalar_one_or_none()
        if plan is None:
            raise NotFoundError(f"Plan '{req.plan_code}' not found.", code="PLAN_NOT_FOUND")
        if not plan.is_self_serve_eligible:
            raise BadRequestError(
                f"Plan '{plan.code}' requires Enterprise Quote-to-Cash onboarding.",
                code="ENTERPRISE_QUOTE_REQUIRED",
            )

        estimate = await CatalogService.estimate(
            session,
            EstimateRequest(
                plan_code=req.plan_code,
                seats=req.seats,
                billing_interval=req.billing_interval,
                currency_code=req.currency_code,
                country_code=req.country_code,
            ),
        )

        # 2. Create Organization + Residency-Pinned Workspace
        org = Organization(
            id=new_uuid7(),
            org_code=OrganizationService._generate_org_code(),
            account_segment=req.account_segment,
            legal_name=req.organization_name,
            display_name=req.organization_name,
            country_code=req.country_code.upper(),
            billing_email=customer.email,
            primary_contact_user_id=customer.user_id,
            status="Onboarding",
        )
        session.add(org)
        await session.flush()

        ws, _cell = await WorkspaceService.create_workspace_record(
            session,
            org_id=org.id,
            slug=req.workspace_slug,
            cell_code=req.cell_code,
            residency_zone=req.residency_zone,
            environment="production",
            deployment_model="cloud_shared",
            seat_limit=req.seats,
            actor_type="customer",
            actor_id=str(customer.user_id),
            actor_email=customer.email,
        )

        now = utc_now()
        period_end = now + EntitlementService.period_end_for_interval(req.billing_interval)
        is_free = plan.code == "free" or estimate.total_minor == 0

        sub = Subscription(
            id=new_uuid7(),
            organization_id=org.id,
            workspace_id=ws.id,
            billing_engine="system_free" if is_free else "stripe_billing",
            plan_code=plan.code,
            status="Active" if is_free else "PendingPayment",
            billing_interval=req.billing_interval,
            currency_code=req.currency_code,
            seat_count=req.seats,
            current_period_start_utc=now,
            current_period_end_utc=period_end,
            auto_renew=not is_free,
        )
        session.add(sub)
        await session.flush()

        session.add(
            SubscriptionItem(
                id=new_uuid7(),
                subscription_id=sub.id,
                item_type="plan",
                item_code=plan.code,
                quantity=req.seats,
                unit_amount_minor=estimate.lines[0].unit_amount_minor,
                currency_code=req.currency_code,
            )
        )
        await session.flush()

        # 3A. Free tier -> Instant Provisioning Saga
        if is_free:
            if get_settings().temporal_enabled:
                wf_id = await dispatch_temporal_provisioning_workflow(
                    ProvisioningSagaInput(
                        workspace_id=str(ws.id),
                        subscription_id=str(sub.id),
                        owner_user_id=str(customer.user_id),
                        actor_type="system",
                        actor_id="plg-free-auto",
                    )
                )
                ws.temporal_provision_workflow_id = wf_id
                ws.status = "Provisioning"
                await session.commit()
                resp = PlgSignupResponse(
                    organization_id=org.id,
                    workspace_id=ws.id,
                    subscription_id=sub.id,
                    status="Provisioning",
                )
            else:
                ws = await WorkspaceProvisioningSaga.execute(
                    session,
                    workspace_id=ws.id,
                    subscription_id=sub.id,
                    owner_user_id=customer.user_id,
                    actor_type="system",
                    actor_id="plg-free-auto",
                )
                snap = await EntitlementService.get_latest_snapshot(session, workspace_id=ws.id)
                steps = (
                    (
                        await session.execute(
                            select(ProvisioningStepLog)
                            .where(ProvisioningStepLog.workspace_id == ws.id)
                            .order_by(ProvisioningStepLog.step_order.asc())
                        )
                    )
                    .scalars()
                    .all()
                )
                resp = PlgSignupResponse(
                    organization_id=org.id,
                    workspace_id=ws.id,
                    subscription_id=sub.id,
                    status="Active",
                    workspace_url=ws.workspace_url,
                    capability_token=snap.signed_capability_jwt,
                    provisioning_steps=[ProvisioningStepResponse.model_validate(s) for s in steps],
                )
        else:
            # 3B. Paid PLG tier -> Create Stripe Checkout Session & await webhook
            checkout = await StripeCheckoutGateway.create_checkout_session(
                subscription_id=str(sub.id),
                workspace_id=str(ws.id),
                customer_email=customer.email,
                plan_code=plan.code,
                seats=req.seats,
                currency_code=req.currency_code,
                total_minor=estimate.total_minor,
                billing_interval=req.billing_interval,
            )
            sub.stripe_checkout_session_id = checkout.session_id
            await AuditService.record(
                session,
                actor_type="customer",
                actor_id=str(customer.user_id),
                actor_email=customer.email,
                action="plg.checkout_initiated",
                entity_type="subscription",
                entity_id=str(sub.id),
                after={
                    "stripeSessionId": checkout.session_id,
                    "totalMinor": estimate.total_minor,
                    "currency": req.currency_code,
                },
            )
            await session.commit()
            resp = PlgSignupResponse(
                organization_id=org.id,
                workspace_id=ws.id,
                subscription_id=sub.id,
                status="AwaitingPayment",
                checkout_url=checkout.checkout_url,
                stripe_session_id=checkout.session_id,
            )

        if idempotency_key:
            await idem.store(
                session,
                idempotency_key=idempotency_key,
                route_key="POST:/plg/signup",
                actor_fingerprint=f"customer:{customer.user_id}",
                payload=payload_dict,
                status_code=201,
                response_body=resp.model_dump(mode="json", by_alias=True),
            )
            await session.commit()

        return resp

    @classmethod
    async def handle_stripe_webhook(
        cls,
        session: AsyncSession,
        *,
        raw_body: bytes,
        signature_header: str | None,
    ) -> WebhookAckResponse:
        settings = get_settings()
        verify_stripe_signature(raw_body, signature_header, settings.stripe_webhook_secret)

        payload: dict[str, Any] = json.loads(raw_body.decode("utf-8"))
        event_id = str(payload.get("id") or "")
        event_type = str(payload.get("type") or "")
        if not event_id or not event_type:
            raise BadRequestError("Webhook payload missing id or type.", code="INVALID_WEBHOOK")

        # Deduplicate strictly on (provider, provider_event_id)
        existing = (
            await session.execute(
                select(WebhookEvent).where(
                    WebhookEvent.provider == "stripe",
                    WebhookEvent.provider_event_id == event_id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return WebhookAckResponse(deduplicated=True, event_id=event_id, status=existing.status)

        wh = WebhookEvent(
            id=new_uuid7(),
            provider="stripe",
            provider_event_id=event_id,
            event_type=event_type,
            signature_verified=True,
            payload_jsonb=payload,
            status="received",
        )
        session.add(wh)
        await session.flush()

        if event_type == "checkout.session.completed":
            obj = payload.get("data", {}).get("object", {})
            checkout_session_id = obj.get("id")
            sub_id_meta = obj.get("metadata", {}).get("subscription_id") or obj.get(
                "client_reference_id"
            )
            stripe_sub_id = obj.get("subscription")

            sub: Subscription | None = None
            if checkout_session_id:
                sub = (
                    await session.execute(
                        select(Subscription).where(
                            Subscription.stripe_checkout_session_id == str(checkout_session_id)
                        )
                    )
                ).scalar_one_or_none()
            if sub is None and sub_id_meta:
                sub = (
                    await session.execute(
                        select(Subscription).where(Subscription.id == uuid.UUID(str(sub_id_meta)))
                    )
                ).scalar_one_or_none()

            if sub is None:
                wh.status = "ignored"
                wh.error_detail = "Matching subscription not found."
                wh.processed_utc = utc_now()
                await session.commit()
                return WebhookAckResponse(event_id=event_id, status="ignored")

            org = (
                await session.execute(
                    select(Organization).where(Organization.id == sub.organization_id)
                )
            ).scalar_one()

            sub.status = "Active"
            if stripe_sub_id:
                sub.stripe_subscription_id = str(stripe_sub_id)
            sub.version += 1

            await AuditService.record(
                session,
                actor_type="webhook",
                actor_id=f"stripe:{event_id}",
                action="subscription.activated_via_stripe",
                entity_type="subscription",
                entity_id=str(sub.id),
                after={"status": "Active", "stripeSubscriptionId": sub.stripe_subscription_id},
            )
            await session.flush()

            if org.primary_contact_user_id is not None:
                await WorkspaceProvisioningSaga.execute(
                    session,
                    workspace_id=sub.workspace_id,
                    subscription_id=sub.id,
                    owner_user_id=org.primary_contact_user_id,
                    actor_type="webhook",
                    actor_id=f"stripe:{event_id}",
                )

            wh.status = "processed"
            wh.processed_utc = utc_now()
            await session.commit()
            return WebhookAckResponse(event_id=event_id, status="processed")

        wh.status = "ignored"
        wh.processed_utc = utc_now()
        await session.commit()
        return WebhookAckResponse(event_id=event_id, status="ignored")
