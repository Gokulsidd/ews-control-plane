"""Enterprise Deals, Persisted Activities, Versioned CPQ Quotes & Buyer Quote Acceptance."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import ensure_utc, utc_now
from ews_control_plane.core.errors import BadRequestError, ConflictError, NotFoundError
from ews_control_plane.core.idempotency import IdempotencyService
from ews_control_plane.core.ids import new_uuid7
from ews_control_plane.domains.approvals_compliance.models import ApprovalGate
from ews_control_plane.domains.approvals_compliance.schemas import ApprovalGateResponse
from ews_control_plane.domains.approvals_compliance.service import ApprovalService
from ews_control_plane.domains.audit_governance.service import AuditService
from ews_control_plane.domains.catalog_cpq.deals_models import (
    Deal,
    DealActivity,
    Quote,
    QuoteLineItem,
)
from ews_control_plane.domains.catalog_cpq.deals_schemas import (
    DealActivityCreateRequest,
    DealActivityResponse,
    DealActivityUpdateRequest,
    DealResponse,
    EnterpriseIntakeRequest,
    QuoteAcceptRequest,
    QuoteAcceptResponse,
    QuoteCreateRequest,
    QuoteLineItemResponse,
    QuoteResponse,
)
from ews_control_plane.domains.catalog_cpq.models import RegionCell
from ews_control_plane.domains.catalog_cpq.schemas import EstimateRequest
from ews_control_plane.domains.catalog_cpq.service import CatalogService
from ews_control_plane.domains.events_outbox.service import OutboxService
from ews_control_plane.domains.identity_access.dependencies import CustomerPrincipal, OpsPrincipal
from ews_control_plane.domains.onboarding_workflows.saga import WorkspaceProvisioningSaga
from ews_control_plane.domains.organizations.models import Organization
from ews_control_plane.domains.organizations.service import OrganizationService
from ews_control_plane.domains.subscriptions_entitlements.models import (
    Subscription,
    SubscriptionItem,
)
from ews_control_plane.domains.workspaces_fleet.service import WorkspaceService

POSTPAY_OR_TRIAL_TERMS = frozenset({"net_15", "net_30", "net_60", "free_trial", "waived"})


class DealsCpqService:
    """Manages Enterprise Quote-to-Cash Deals, Activities, Versioned Quotes & Buyer Acceptance."""

    @staticmethod
    def _generate_deal_code() -> str:
        year = datetime.now(UTC).year
        return f"DEAL-{year}-{secrets.token_hex(3).upper()}"

    @classmethod
    async def _hydrate_quote(
        cls, session: AsyncSession, quote: Quote, *, include_gates: bool = True
    ) -> QuoteResponse:
        lines = (
            (
                await session.execute(
                    select(QuoteLineItem)
                    .where(QuoteLineItem.quote_id == quote.id)
                    .order_by(QuoteLineItem.sort_order.asc())
                )
            )
            .scalars()
            .all()
        )
        gates: list[ApprovalGateResponse] = []
        if include_gates:
            gate_rows = (
                (
                    await session.execute(
                        select(ApprovalGate)
                        .where(ApprovalGate.quote_id == quote.id)
                        .order_by(ApprovalGate.created_utc.asc())
                    )
                )
                .scalars()
                .all()
            )
            gates = [
                await ApprovalService._hydrate_gate(session, g, quote=quote) for g in gate_rows
            ]

        return QuoteResponse(
            id=quote.id,
            deal_id=quote.deal_id,
            organization_id=quote.organization_id,
            quote_number=quote.quote_number,
            quote_version=quote.quote_version,
            status=quote.status,
            plan_code=quote.plan_code,
            seats=quote.seats,
            currency_code=quote.currency_code,
            billing_interval=quote.billing_interval,
            contract_term_months=quote.contract_term_months,
            payment_terms=quote.payment_terms,
            discount_bps=quote.discount_bps,
            subtotal_minor=quote.subtotal_minor,
            discount_minor=quote.discount_minor,
            tax_name=quote.tax_name,
            tax_rate_bps=quote.tax_rate_bps,
            tax_minor=quote.tax_minor,
            total_minor=quote.total_minor,
            expires_utc=quote.expires_utc,
            accepted_utc=quote.accepted_utc,
            po_number=quote.po_number,
            version=quote.version,
            created_utc=quote.created_utc,
            line_items=[QuoteLineItemResponse.model_validate(line) for line in lines],
            approval_gates=gates,
        )

    @classmethod
    async def _hydrate_deal(
        cls, session: AsyncSession, deal: Deal, *, include_children: bool = True
    ) -> DealResponse:
        org = (
            await session.execute(
                select(Organization).where(Organization.id == deal.organization_id)
            )
        ).scalar_one()

        quotes: list[QuoteResponse] = []
        activities: list[DealActivityResponse] = []
        gates: list[ApprovalGateResponse] = []
        if include_children:
            q_rows = (
                (
                    await session.execute(
                        select(Quote)
                        .where(Quote.deal_id == deal.id)
                        .order_by(Quote.quote_version.desc())
                    )
                )
                .scalars()
                .all()
            )
            quotes = [await cls._hydrate_quote(session, q, include_gates=True) for q in q_rows]

            act_rows = (
                (
                    await session.execute(
                        select(DealActivity)
                        .where(DealActivity.deal_id == deal.id, DealActivity.deleted_utc.is_(None))
                        .order_by(DealActivity.created_utc.desc())
                    )
                )
                .scalars()
                .all()
            )
            activities = [DealActivityResponse.model_validate(a) for a in act_rows]

            gate_rows = (
                (
                    await session.execute(
                        select(ApprovalGate)
                        .where(ApprovalGate.deal_id == deal.id)
                        .order_by(ApprovalGate.created_utc.asc())
                    )
                )
                .scalars()
                .all()
            )
            gates = [
                await ApprovalService._hydrate_gate(session, g, deal=deal, org=org)
                for g in gate_rows
            ]

        return DealResponse(
            id=deal.id,
            deal_code=deal.deal_code,
            organization_id=deal.organization_id,
            organization_name=org.display_name,
            country_code=org.country_code,
            motion=deal.motion,
            stage=deal.stage,
            requested_residency_zone=deal.requested_residency_zone,
            requested_cell_code=deal.requested_cell_code,
            requested_deployment_model=deal.requested_deployment_model,
            requested_plan_code=deal.requested_plan_code,
            requested_seats=deal.requested_seats,
            workspace_slug=deal.workspace_slug,
            active_quote_id=deal.active_quote_id,
            provisioned_workspace_id=deal.provisioned_workspace_id,
            buyer_message=deal.buyer_message,
            closed_reason=deal.closed_reason,
            version=deal.version,
            created_utc=deal.created_utc,
            updated_utc=deal.updated_utc,
            quotes=quotes,
            activities=activities,
            approval_gates=gates,
        )

    @classmethod
    async def submit_enterprise_intake(
        cls,
        session: AsyncSession,
        req: EnterpriseIntakeRequest,
        *,
        customer: CustomerPrincipal,
        idempotency_key: str | None = None,
    ) -> DealResponse:
        idem = IdempotencyService()
        payload_dict = req.model_dump(mode="json")
        if idempotency_key:
            cached = await idem.lookup(
                session,
                idempotency_key=idempotency_key,
                route_key="POST:/enterprise/intake",
                actor_fingerprint=f"customer:{customer.user_id}",
                payload=payload_dict,
            )
            if cached is not None:
                return DealResponse.model_validate(cached[1])

        cell = (
            await session.execute(
                select(RegionCell).where(RegionCell.cell_code == req.cell_code.strip().lower())
            )
        ).scalar_one_or_none()
        if cell is None:
            raise NotFoundError(f"Region cell '{req.cell_code}' not found.", code="CELL_NOT_FOUND")
        if cell.residency_zone.upper() != req.residency_zone.strip().upper():
            raise BadRequestError(
                f"Cell '{cell.cell_code}' residency is '{cell.residency_zone}', not "
                f"'{req.residency_zone}'.",
                code="RESIDENCY_ZONE_MISMATCH",
            )

        org: Organization | None = None
        if req.organization_id is not None:
            org = (
                await session.execute(
                    select(Organization).where(Organization.id == req.organization_id)
                )
            ).scalar_one_or_none()
        if org is None:
            org = Organization(
                id=new_uuid7(),
                org_code=OrganizationService._generate_org_code(),
                account_segment="enterprise_slg",
                legal_name=req.organization_name,
                display_name=req.organization_name,
                country_code=req.country_code.upper(),
                tax_id=req.tax_id,
                billing_email=customer.email,
                primary_contact_user_id=customer.user_id,
                status="Onboarding",
            )
            session.add(org)
            await session.flush()

        deal = Deal(
            id=new_uuid7(),
            deal_code=cls._generate_deal_code(),
            organization_id=org.id,
            motion="enterprise_slg",
            stage="DiscoveryKYC",
            requested_residency_zone=cell.residency_zone,
            requested_cell_code=cell.cell_code,
            requested_deployment_model=req.deployment_model,
            requested_plan_code=req.requested_plan_code,
            requested_seats=req.requested_seats,
            workspace_slug=req.workspace_slug.strip().lower(),
            temporal_workflow_id=f"q2c-{new_uuid7()}",
            buyer_message=req.buyer_message,
        )
        session.add(deal)
        await session.flush()

        session.add(
            DealActivity(
                id=new_uuid7(),
                deal_id=deal.id,
                activity_type="system_event",
                outcome="IntakeSubmitted",
                body=(
                    f"Enterprise deal submitted by {customer.email} for {req.requested_seats} "
                    f"seats ({req.requested_plan_code}, {req.deployment_model}, "
                    f"{cell.residency_zone})."
                ),
                is_buyer_visible=True,
            )
        )
        await OutboxService.enqueue(
            session,
            subject=f"ews.v1.deals.{org.country_code.lower()}.created",
            aggregate_type="deal",
            aggregate_id=str(deal.id),
            event_type="ews.deal.intake_created.v1",
            data={
                "dealId": str(deal.id),
                "dealCode": deal.deal_code,
                "organizationId": str(org.id),
                "countryCode": org.country_code,
                "requestedSeats": deal.requested_seats,
            },
        )
        await AuditService.record(
            session,
            actor_type="customer",
            actor_id=str(customer.user_id),
            actor_email=customer.email,
            action="deal.intake_created",
            entity_type="deal",
            entity_id=str(deal.id),
            after={"dealCode": deal.deal_code, "stage": deal.stage},
        )

        resp = await cls._hydrate_deal(session, deal, include_children=True)
        if idempotency_key:
            await idem.store(
                session,
                idempotency_key=idempotency_key,
                route_key="POST:/enterprise/intake",
                actor_fingerprint=f"customer:{customer.user_id}",
                payload=payload_dict,
                status_code=201,
                response_body=resp.model_dump(mode="json", by_alias=True),
            )
        await session.commit()
        return resp

    @classmethod
    async def list_deals_for_ops(
        cls,
        session: AsyncSession,
        *,
        principal: OpsPrincipal,
        stage: str | None = None,
    ) -> list[DealResponse]:
        stmt = (
            select(Deal)
            .join(Organization, Organization.id == Deal.organization_id)
            .order_by(Deal.created_utc.desc())
        )
        if not principal.is_global:
            stmt = stmt.where(Organization.country_code.in_(principal.allowed_countries))
        if stage:
            stmt = stmt.where(Deal.stage == stage)
        rows = (await session.execute(stmt)).scalars().all()
        return [await cls._hydrate_deal(session, d, include_children=False) for d in rows]

    @classmethod
    async def get_deal_for_ops(
        cls, session: AsyncSession, *, deal_id: uuid.UUID, principal: OpsPrincipal
    ) -> DealResponse:
        deal = (await session.execute(select(Deal).where(Deal.id == deal_id))).scalar_one_or_none()
        if deal is None:
            raise NotFoundError("Deal not found.", code="DEAL_NOT_FOUND")
        org = (
            await session.execute(
                select(Organization).where(Organization.id == deal.organization_id)
            )
        ).scalar_one()
        principal.assert_country_access(org.country_code)
        return await cls._hydrate_deal(session, deal, include_children=True)

    @classmethod
    async def create_quote_version(
        cls,
        session: AsyncSession,
        *,
        deal_id: uuid.UUID,
        req: QuoteCreateRequest,
        principal: OpsPrincipal,
    ) -> QuoteResponse:
        deal = (
            await session.execute(select(Deal).where(Deal.id == deal_id).with_for_update())
        ).scalar_one_or_none()
        if deal is None:
            raise NotFoundError("Deal not found.", code="DEAL_NOT_FOUND")
        if deal.stage in ("ClosedWon", "ClosedLost"):
            raise ConflictError("Cannot quote a closed deal.", code="DEAL_CLOSED")

        org = (
            await session.execute(
                select(Organization).where(Organization.id == deal.organization_id)
            )
        ).scalar_one()
        principal.assert_country_access(org.country_code)

        # Authoritative integer minor-unit CPQ calculation via CatalogService
        estimate = await CatalogService.estimate(
            session,
            EstimateRequest(
                plan_code=req.plan_code,
                seats=req.seats,
                billing_interval=req.billing_interval,
                duration_months=req.contract_term_months,
                currency_code=req.currency_code,
                country_code=org.country_code,
                is_b2b_with_valid_tax_id=req.is_b2b_with_valid_tax_id,
                discount_bps=req.discount_bps,
                addons=req.addons,
            ),
        )

        # Supersede any prior Draft or IssuedToBuyer quote cleanly
        prior_quotes = (
            (
                await session.execute(
                    select(Quote).where(
                        Quote.deal_id == deal.id,
                        Quote.status.in_(["Draft", "PendingInternalApproval", "IssuedToBuyer"]),
                    )
                )
            )
            .scalars()
            .all()
        )
        for pq in prior_quotes:
            pq.status = "Superseded"
            pq.version += 1

        max_ver = (
            await session.execute(
                select(func.coalesce(func.max(Quote.quote_version), 0)).where(
                    Quote.deal_id == deal.id
                )
            )
        ).scalar_one()
        next_ver = int(max_ver) + 1
        quote_number = f"Q-{deal.deal_code}-v{next_ver}"

        quote = Quote(
            id=new_uuid7(),
            deal_id=deal.id,
            organization_id=org.id,
            quote_number=quote_number,
            quote_version=next_ver,
            status="Draft",
            plan_code=req.plan_code.lower(),
            seats=req.seats,
            currency_code=estimate.currency_code,
            billing_interval=estimate.billing_interval,
            contract_term_months=estimate.duration_months,
            payment_terms=req.payment_terms,
            discount_bps=req.discount_bps,
            subtotal_minor=estimate.subtotal_minor,
            discount_minor=estimate.discount_minor,
            tax_name=estimate.tax_name,
            tax_rate_bps=estimate.tax_rate_bps,
            tax_minor=estimate.tax_minor,
            total_minor=estimate.total_minor,
            expires_utc=utc_now() + timedelta(days=req.valid_days),
        )
        session.add(quote)
        await session.flush()

        for idx, line in enumerate(estimate.lines, start=1):
            session.add(
                QuoteLineItem(
                    id=new_uuid7(),
                    quote_id=quote.id,
                    item_type=line.item_type,
                    item_code=line.code,
                    description=line.description,
                    quantity=line.quantity,
                    duration_months=line.duration_months,
                    unit_price_minor=line.unit_amount_minor,
                    line_total_minor=line.line_total_minor,
                    sort_order=idx,
                )
            )

        deal.active_quote_id = quote.id
        deal.stage = "Quoting"
        deal.version += 1

        await AuditService.record(
            session,
            actor_type="admin",
            actor_id=str(principal.admin_id),
            actor_email=principal.email,
            actor_role=principal.primary_role,
            action="quote.created",
            entity_type="quote",
            entity_id=str(quote.id),
            after={
                "quoteNumber": quote.quote_number,
                "totalMinor": quote.total_minor,
                "currency": quote.currency_code,
                "discountBps": quote.discount_bps,
                "paymentTerms": quote.payment_terms,
            },
        )
        await session.commit()
        return await cls._hydrate_quote(session, quote, include_gates=True)

    @classmethod
    async def submit_quote_for_approval(
        cls, session: AsyncSession, *, quote_id: uuid.UUID, principal: OpsPrincipal
    ) -> QuoteResponse:
        quote = (
            await session.execute(select(Quote).where(Quote.id == quote_id).with_for_update())
        ).scalar_one_or_none()
        if quote is None:
            raise NotFoundError("Quote not found.", code="QUOTE_NOT_FOUND")
        if quote.status != "Draft":
            raise ConflictError(
                f"Only Draft quotes can be submitted (current: '{quote.status}').",
                code="INVALID_QUOTE_STATE",
            )

        deal = (
            await session.execute(select(Deal).where(Deal.id == quote.deal_id).with_for_update())
        ).scalar_one()
        org = (
            await session.execute(
                select(Organization).where(Organization.id == deal.organization_id)
            )
        ).scalar_one()
        principal.assert_country_access(org.country_code)

        gates = await ApprovalService.spawn_gates_for_quote(session, deal=deal, quote=quote)
        if not gates:
            quote.status = "IssuedToBuyer"
            deal.stage = "AwaitingSignatureOrPayment"
        else:
            quote.status = "PendingInternalApproval"
            deal.stage = "InApproval"
        quote.version += 1
        deal.version += 1

        await AuditService.record(
            session,
            actor_type="admin",
            actor_id=str(principal.admin_id),
            actor_email=principal.email,
            actor_role=principal.primary_role,
            action="quote.submitted_for_approval",
            entity_type="quote",
            entity_id=str(quote.id),
            after={
                "quoteStatus": quote.status,
                "dealStage": deal.stage,
                "gatesSpawned": [g.gate_type for g in gates],
            },
        )
        await session.commit()
        return await cls._hydrate_quote(session, quote, include_gates=True)

    @classmethod
    async def list_org_quotes_for_customer(
        cls, session: AsyncSession, *, org_id: uuid.UUID
    ) -> list[QuoteResponse]:
        rows = (
            (
                await session.execute(
                    select(Quote)
                    .where(
                        Quote.organization_id == org_id,
                        Quote.status.in_(["IssuedToBuyer", "Accepted", "Expired"]),
                    )
                    .order_by(Quote.created_utc.desc())
                )
            )
            .scalars()
            .all()
        )
        return [await cls._hydrate_quote(session, q, include_gates=False) for q in rows]

    @classmethod
    async def accept_quote_as_customer(
        cls,
        session: AsyncSession,
        *,
        org_id: uuid.UUID,
        quote_id: uuid.UUID,
        req: QuoteAcceptRequest,
        customer: CustomerPrincipal,
    ) -> QuoteAcceptResponse:
        if not req.accept_terms:
            raise BadRequestError("Terms must be accepted to sign a quote.", code="TERMS_REQUIRED")

        quote = (
            await session.execute(
                select(Quote)
                .where(Quote.id == quote_id, Quote.organization_id == org_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if quote is None:
            raise NotFoundError("Quote not found.", code="QUOTE_NOT_FOUND")
        if quote.status != "IssuedToBuyer":
            raise ConflictError(
                f"Quote cannot be accepted in status '{quote.status}'.",
                code="QUOTE_NOT_ISSUED",
            )
        if ensure_utc(quote.expires_utc) < utc_now():
            quote.status = "Expired"
            await session.commit()
            raise ConflictError("Quote has expired. Request a revised quote.", code="QUOTE_EXPIRED")

        deal = (
            await session.execute(select(Deal).where(Deal.id == quote.deal_id).with_for_update())
        ).scalar_one()

        quote.status = "Accepted"
        quote.accepted_by_user_id = customer.user_id
        quote.accepted_utc = utc_now()
        quote.po_number = req.po_number
        quote.po_storage_key = req.po_storage_key
        quote.version += 1

        await AuditService.record(
            session,
            actor_type="customer",
            actor_id=str(customer.user_id),
            actor_email=customer.email,
            action="quote.accepted_by_buyer",
            entity_type="quote",
            entity_id=str(quote.id),
            after={"poNumber": req.po_number, "paymentTerms": quote.payment_terms},
        )

        # If Finance already approved Net-15/30/60, Trial, or Waiver -> provision Enterprise WS now!
        if quote.payment_terms in POSTPAY_OR_TRIAL_TERMS:
            ws, _cell = await WorkspaceService.create_workspace_record(
                session,
                org_id=org_id,
                slug=deal.workspace_slug,
                cell_code=deal.requested_cell_code,
                residency_zone=deal.requested_residency_zone,
                environment="production",
                deployment_model=deal.requested_deployment_model,
                seat_limit=quote.seats,
                actor_type="customer",
                actor_id=str(customer.user_id),
                actor_email=customer.email,
            )
            now = utc_now()
            sub = Subscription(
                id=new_uuid7(),
                organization_id=org_id,
                workspace_id=ws.id,
                source_quote_id=quote.id,
                billing_engine="enterprise_contract",
                plan_code=quote.plan_code,
                status="Trialing" if quote.payment_terms == "free_trial" else "Active",
                billing_interval=quote.billing_interval,
                currency_code=quote.currency_code,
                seat_count=quote.seats,
                current_period_start_utc=now,
                current_period_end_utc=now + timedelta(days=30 * quote.contract_term_months),
                auto_renew=True,
            )
            session.add(sub)
            await session.flush()

            lines = (
                (
                    await session.execute(
                        select(QuoteLineItem).where(QuoteLineItem.quote_id == quote.id)
                    )
                )
                .scalars()
                .all()
            )
            for line in lines:
                session.add(
                    SubscriptionItem(
                        id=new_uuid7(),
                        subscription_id=sub.id,
                        item_type=line.item_type,
                        item_code=line.item_code,
                        quantity=line.quantity,
                        unit_amount_minor=line.unit_price_minor,
                        currency_code=quote.currency_code,
                    )
                )
            await session.flush()

            ws = await WorkspaceProvisioningSaga.execute(
                session,
                workspace_id=ws.id,
                subscription_id=sub.id,
                owner_user_id=customer.user_id,
                actor_type="system",
                actor_id=f"enterprise-quote:{quote.quote_number}",
            )
            deal.provisioned_workspace_id = ws.id
            deal.stage = "ClosedWon"
            deal.version += 1
            await session.commit()
            return QuoteAcceptResponse(
                quote=await cls._hydrate_quote(session, quote, include_gates=False),
                deal_stage=deal.stage,
                workspace_id=ws.id,
                workspace_url=ws.workspace_url,
                workspace_status=ws.status,
                next_action="Enterprise workspace provisioned and active.",
            )

        await session.commit()
        return QuoteAcceptResponse(
            quote=await cls._hydrate_quote(session, quote, include_gates=False),
            deal_stage=deal.stage,
            next_action="Quote accepted. Awaiting immediate invoice payment reconciliation.",
        )

    @classmethod
    async def add_activity(
        cls,
        session: AsyncSession,
        *,
        deal_id: uuid.UUID,
        req: DealActivityCreateRequest,
        principal: OpsPrincipal,
    ) -> DealActivityResponse:
        deal = (await session.execute(select(Deal).where(Deal.id == deal_id))).scalar_one_or_none()
        if deal is None:
            raise NotFoundError("Deal not found.", code="DEAL_NOT_FOUND")
        org = (
            await session.execute(
                select(Organization).where(Organization.id == deal.organization_id)
            )
        ).scalar_one()
        principal.assert_country_access(org.country_code)

        act = DealActivity(
            id=new_uuid7(),
            deal_id=deal.id,
            author_admin_id=principal.admin_id,
            activity_type=req.activity_type,
            outcome=req.outcome,
            body=req.body,
            is_buyer_visible=req.is_buyer_visible,
        )
        session.add(act)
        await session.commit()
        return DealActivityResponse.model_validate(act)

    @classmethod
    async def update_activity(
        cls,
        session: AsyncSession,
        *,
        deal_id: uuid.UUID,
        activity_id: uuid.UUID,
        req: DealActivityUpdateRequest,
        principal: OpsPrincipal,
    ) -> DealActivityResponse:
        act = (
            await session.execute(
                select(DealActivity).where(
                    DealActivity.id == activity_id,
                    DealActivity.deal_id == deal_id,
                    DealActivity.deleted_utc.is_(None),
                )
            )
        ).scalar_one_or_none()
        if act is None:
            raise NotFoundError("Deal activity not found.", code="ACTIVITY_NOT_FOUND")
        act.body = req.body
        if req.outcome is not None:
            act.outcome = req.outcome
        await AuditService.record(
            session,
            actor_type="admin",
            actor_id=str(principal.admin_id),
            actor_email=principal.email,
            actor_role=principal.primary_role,
            action="deal_activity.updated",
            entity_type="deal_activity",
            entity_id=str(act.id),
            after={"outcome": act.outcome},
        )
        await session.commit()
        await session.refresh(act)
        return DealActivityResponse.model_validate(act)

    @classmethod
    async def delete_activity(
        cls,
        session: AsyncSession,
        *,
        deal_id: uuid.UUID,
        activity_id: uuid.UUID,
        principal: OpsPrincipal,
    ) -> None:
        act = (
            await session.execute(
                select(DealActivity).where(
                    DealActivity.id == activity_id,
                    DealActivity.deal_id == deal_id,
                    DealActivity.deleted_utc.is_(None),
                )
            )
        ).scalar_one_or_none()
        if act is None:
            raise NotFoundError("Deal activity not found.", code="ACTIVITY_NOT_FOUND")
        act.deleted_utc = utc_now()
        await AuditService.record(
            session,
            actor_type="admin",
            actor_id=str(principal.admin_id),
            actor_email=principal.email,
            actor_role=principal.primary_role,
            action="deal_activity.deleted",
            entity_type="deal_activity",
            entity_id=str(act.id),
        )
        await session.commit()
