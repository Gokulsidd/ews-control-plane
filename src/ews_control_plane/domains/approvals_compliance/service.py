"""Policy-Driven Parallel Approval Service, Gate Join, and SLA Escalation Sweep."""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import ensure_utc, utc_now
from ews_control_plane.core.errors import ConflictError, ForbiddenError, NotFoundError
from ews_control_plane.core.ids import new_uuid7
from ews_control_plane.domains.approvals_compliance.models import ApprovalGate, ApprovalPolicy
from ews_control_plane.domains.approvals_compliance.policy_engine import evaluate_policy_condition
from ews_control_plane.domains.approvals_compliance.schemas import (
    ApprovalDecisionRequest,
    ApprovalDecisionResponse,
    ApprovalGateResponse,
    ApprovalPolicyCreateRequest,
    ApprovalPolicyResponse,
)
from ews_control_plane.domains.audit_governance.service import AuditService
from ews_control_plane.domains.catalog_cpq.deals_models import Deal, Quote
from ews_control_plane.domains.events_outbox.service import OutboxService
from ews_control_plane.domains.identity_access.dependencies import OpsPrincipal
from ews_control_plane.domains.organizations.models import Organization

GATE_TYPE_PERMISSION: dict[str, str] = {
    "compliance_kyc": "approvals:decide_compliance",
    "finance_credit": "approvals:decide_finance",
    "executive_discount": "approvals:decide_finance",
    "tech_readiness": "approvals:decide_tech",
}


class ApprovalService:
    """Evaluates approval policies, manages parallel gates, and enforces SLA escalations."""

    @classmethod
    async def list_policies(cls, session: AsyncSession) -> list[ApprovalPolicyResponse]:
        rows = (
            (await session.execute(select(ApprovalPolicy).order_by(ApprovalPolicy.priority.asc())))
            .scalars()
            .all()
        )
        return [ApprovalPolicyResponse.model_validate(r) for r in rows]

    @classmethod
    async def create_policy(
        cls, session: AsyncSession, req: ApprovalPolicyCreateRequest, *, actor: OpsPrincipal
    ) -> ApprovalPolicyResponse:
        existing = (
            await session.execute(
                select(ApprovalPolicy).where(ApprovalPolicy.code == req.code.strip().lower())
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError(f"Policy '{req.code}' already exists.", code="POLICY_EXISTS")

        pol = ApprovalPolicy(
            id=new_uuid7(),
            code=req.code.strip().lower(),
            name=req.name,
            gate_type=req.gate_type,
            condition_jsonb=req.condition,
            required_role_code=req.required_role_code,
            sla_warn_hours=req.sla_warn_hours,
            sla_escalate_hours=req.sla_escalate_hours,
            escalate_to_role_code=req.escalate_to_role_code,
            priority=req.priority,
            is_active=True,
        )
        session.add(pol)
        await session.flush()

        await AuditService.record(
            session,
            actor_type="admin",
            actor_id=str(actor.admin_id),
            actor_email=actor.email,
            actor_role=actor.primary_role,
            action="approval_policy.created",
            entity_type="approval_policy",
            entity_id=str(pol.id),
            after={"code": pol.code, "gateType": pol.gate_type, "condition": pol.condition_jsonb},
        )
        await session.commit()
        return ApprovalPolicyResponse.model_validate(pol)

    @classmethod
    async def spawn_gates_for_quote(
        cls, session: AsyncSession, *, deal: Deal, quote: Quote
    ) -> list[ApprovalGate]:
        """Evaluate all active ApprovalPolicies and spawn matching parallel ApprovalGates."""
        policies = (
            (
                await session.execute(
                    select(ApprovalPolicy)
                    .where(ApprovalPolicy.is_active.is_(True))
                    .order_by(ApprovalPolicy.priority.asc())
                )
            )
            .scalars()
            .all()
        )
        ctx = {
            "discount_bps": quote.discount_bps,
            "total_minor": quote.total_minor,
            "seats": quote.seats,
            "payment_terms": quote.payment_terms,
            "deployment_model": deal.requested_deployment_model,
            "plan_code": quote.plan_code,
            "motion": deal.motion,
        }

        now = utc_now()
        spawned: list[ApprovalGate] = []
        seen_gate_types: set[str] = set()
        for pol in policies:
            if pol.gate_type in seen_gate_types:
                continue
            if evaluate_policy_condition(pol.condition_jsonb, ctx):
                gate = ApprovalGate(
                    id=new_uuid7(),
                    deal_id=deal.id,
                    quote_id=quote.id,
                    policy_id=pol.id,
                    gate_type=pol.gate_type,
                    required_role_code=pol.required_role_code,
                    status="Pending",
                    sla_warn_utc=now + timedelta(hours=pol.sla_warn_hours),
                    sla_escalate_utc=now + timedelta(hours=pol.sla_escalate_hours),
                )
                session.add(gate)
                spawned.append(gate)
                seen_gate_types.add(pol.gate_type)

        await session.flush()
        return spawned

    @classmethod
    async def _hydrate_gate(
        cls,
        session: AsyncSession,
        gate: ApprovalGate,
        *,
        deal: Deal | None = None,
        org: Organization | None = None,
        quote: Quote | None = None,
    ) -> ApprovalGateResponse:
        if deal is None:
            deal = (await session.execute(select(Deal).where(Deal.id == gate.deal_id))).scalar_one()
        if org is None:
            org = (
                await session.execute(
                    select(Organization).where(Organization.id == deal.organization_id)
                )
            ).scalar_one()
        if quote is None and gate.quote_id is not None:
            quote = (
                await session.execute(select(Quote).where(Quote.id == gate.quote_id))
            ).scalar_one_or_none()

        return ApprovalGateResponse(
            id=gate.id,
            deal_id=gate.deal_id,
            deal_code=deal.deal_code,
            organization_name=org.display_name,
            country_code=org.country_code,
            quote_id=gate.quote_id,
            quote_number=quote.quote_number if quote else None,
            quote_total_minor=quote.total_minor if quote else None,
            quote_currency=quote.currency_code if quote else None,
            gate_type=gate.gate_type,
            required_role_code=gate.required_role_code,
            status=gate.status,
            decided_by_admin_id=gate.decided_by_admin_id,
            decision_note=gate.decision_note,
            sla_warn_utc=gate.sla_warn_utc,
            sla_escalate_utc=gate.sla_escalate_utc,
            decided_utc=gate.decided_utc,
            created_utc=gate.created_utc,
        )

    @classmethod
    async def list_inbox(
        cls,
        session: AsyncSession,
        *,
        principal: OpsPrincipal,
        status_filter: str | None = "Pending",
    ) -> list[ApprovalGateResponse]:
        stmt = (
            select(ApprovalGate, Deal, Organization)
            .join(Deal, Deal.id == ApprovalGate.deal_id)
            .join(Organization, Organization.id == Deal.organization_id)
            .order_by(ApprovalGate.sla_escalate_utc.asc())
        )
        if status_filter:
            if status_filter == "Open":
                stmt = stmt.where(ApprovalGate.status.in_(["Pending", "Escalated"]))
            else:
                stmt = stmt.where(ApprovalGate.status == status_filter)

        if not principal.is_global:
            stmt = stmt.where(Organization.country_code.in_(principal.allowed_countries))

        # Non-super-admin sees only gates matching their roles unless they have override permission
        if "approvals:override" not in principal.permissions:
            allowed_gate_types = [
                gt for gt, perm in GATE_TYPE_PERMISSION.items() if perm in principal.permissions
            ]
            if not allowed_gate_types:
                return []
            stmt = stmt.where(ApprovalGate.gate_type.in_(allowed_gate_types))

        rows = (await session.execute(stmt)).all()
        return [
            await cls._hydrate_gate(session, gate, deal=deal, org=org) for gate, deal, org in rows
        ]

    @classmethod
    async def decide_gate(
        cls,
        session: AsyncSession,
        *,
        gate_id: uuid.UUID,
        req: ApprovalDecisionRequest,
        principal: OpsPrincipal,
    ) -> ApprovalDecisionResponse:
        gate = (
            await session.execute(
                select(ApprovalGate).where(ApprovalGate.id == gate_id).with_for_update()
            )
        ).scalar_one_or_none()
        if gate is None:
            raise NotFoundError("Approval gate not found.", code="GATE_NOT_FOUND")
        if gate.status not in ("Pending", "Escalated"):
            raise ConflictError(
                f"Approval gate is already decided ('{gate.status}').",
                code="GATE_ALREADY_DECIDED",
            )

        required_perm = GATE_TYPE_PERMISSION.get(gate.gate_type, "approvals:override")
        if (
            required_perm not in principal.permissions
            and "approvals:override" not in principal.permissions
        ):
            raise ForbiddenError(
                f"Gate '{gate.gate_type}' requires permission '{required_perm}'.",
                code="GATE_PERMISSION_DENIED",
            )
        if req.decision == "Waived" and "approvals:override" not in principal.permissions:
            raise ForbiddenError(
                "Only Super Admin can waive an approval gate.",
                code="WAIVER_REQUIRES_SUPER_ADMIN",
            )

        deal = (
            await session.execute(select(Deal).where(Deal.id == gate.deal_id).with_for_update())
        ).scalar_one()
        org = (
            await session.execute(
                select(Organization).where(Organization.id == deal.organization_id)
            )
        ).scalar_one()
        principal.assert_country_access(org.country_code)

        quote = (
            await session.execute(select(Quote).where(Quote.id == gate.quote_id).with_for_update())
        ).scalar_one_or_none()

        gate.status = req.decision
        gate.decided_by_admin_id = principal.admin_id
        gate.decision_note = req.note
        gate.decided_utc = utc_now()
        await session.flush()

        # Parallel Gate Join Logic
        sibling_gates = (
            (
                await session.execute(
                    select(ApprovalGate).where(
                        ApprovalGate.deal_id == deal.id, ApprovalGate.quote_id == gate.quote_id
                    )
                )
            )
            .scalars()
            .all()
        )

        if req.decision == "ChangesRequested":
            if quote is not None:
                quote.status = "Draft"
                quote.version += 1
            deal.stage = "Quoting"
            deal.version += 1
        elif req.decision == "Rejected":
            if quote is not None:
                quote.status = "Rejected"
                quote.version += 1
            deal.stage = "ClosedLost"
            deal.closed_reason = f"Rejected at {gate.gate_type}: {req.note}"
            deal.version += 1
        else:
            all_clear = all(g.status in ("Approved", "Waived") for g in sibling_gates)
            if all_clear:
                if quote is not None:
                    quote.status = "IssuedToBuyer"
                    quote.version += 1
                deal.stage = "AwaitingSignatureOrPayment"
                deal.version += 1
                await OutboxService.enqueue(
                    session,
                    subject=f"ews.v1.quotes.{org.country_code.lower()}.issued",
                    aggregate_type="quote",
                    aggregate_id=str(quote.id) if quote else str(deal.id),
                    event_type="ews.quote.issued_to_buyer.v1",
                    data={
                        "dealId": str(deal.id),
                        "dealCode": deal.deal_code,
                        "quoteId": str(quote.id) if quote else None,
                        "quoteNumber": quote.quote_number if quote else None,
                        "organizationId": str(org.id),
                    },
                )

        remaining = sum(1 for g in sibling_gates if g.status in ("Pending", "Escalated"))
        await AuditService.record(
            session,
            actor_type="admin",
            actor_id=str(principal.admin_id),
            actor_email=principal.email,
            actor_role=principal.primary_role,
            action=f"approval_gate.{req.decision.lower()}",
            entity_type="approval_gate",
            entity_id=str(gate.id),
            after={
                "gateType": gate.gate_type,
                "decision": req.decision,
                "dealStage": deal.stage,
                "quoteStatus": quote.status if quote else None,
            },
            reason=req.note,
        )
        await session.commit()

        hydrated = await cls._hydrate_gate(session, gate, deal=deal, org=org, quote=quote)
        return ApprovalDecisionResponse(
            gate=hydrated,
            deal_stage=deal.stage,
            quote_status=quote.status if quote else None,
            remaining_pending_gates=remaining,
        )

    @classmethod
    async def sweep_sla_escalations(cls, session: AsyncSession) -> int:
        """Escalate pending approval gates whose SLA escalation deadline has elapsed."""
        now = utc_now()
        rows = (
            (await session.execute(select(ApprovalGate).where(ApprovalGate.status == "Pending")))
            .scalars()
            .all()
        )
        escalated = 0
        for gate in rows:
            if ensure_utc(gate.sla_escalate_utc) <= now:
                gate.status = "Escalated"
                escalated += 1
                await OutboxService.enqueue(
                    session,
                    subject=f"ews.v1.approvals.{gate.gate_type}.escalated",
                    aggregate_type="approval_gate",
                    aggregate_id=str(gate.id),
                    event_type="ews.approval.sla_escalated.v1",
                    data={
                        "gateId": str(gate.id),
                        "dealId": str(gate.deal_id),
                        "gateType": gate.gate_type,
                    },
                )
                await AuditService.record(
                    session,
                    actor_type="system",
                    actor_id="sla-escalation-timer",
                    action="approval_gate.sla_escalated",
                    entity_type="approval_gate",
                    entity_id=str(gate.id),
                    after={"status": "Escalated", "gateType": gate.gate_type},
                )
        if escalated > 0:
            await session.commit()
        return escalated
