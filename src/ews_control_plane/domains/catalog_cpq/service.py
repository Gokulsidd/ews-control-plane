"""Catalog, Multi-Currency Authoritative Estimator, Tax Rules, and Region Cell Services."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.errors import BadRequestError, ConflictError, NotFoundError
from ews_control_plane.core.ids import new_uuid7
from ews_control_plane.domains.audit_governance.service import AuditService
from ews_control_plane.domains.catalog_cpq.models import (
    Addon,
    Plan,
    PriceBookEntry,
    RegionCell,
    TaxRule,
)
from ews_control_plane.domains.catalog_cpq.schemas import (
    AddonResponse,
    EstimateLineItem,
    EstimateRequest,
    EstimateResponse,
    PlanResponse,
    PriceEntryResponse,
    RegionCellCreateRequest,
    RegionCellResponse,
    TaxRuleCreateRequest,
    TaxRuleResponse,
)
from ews_control_plane.domains.identity_access.dependencies import OpsPrincipal

DEFAULT_DURATION_BY_INTERVAL: dict[str, int] = {
    "monthly": 1,
    "quarterly": 3,
    "annual": 12,
    "multi_year": 36,
}

FINANCE_APPROVAL_DISCOUNT_THRESHOLD_BPS = 1500  # > 15% discount flags Finance gate


def _apply_bps(amount_minor: int, bps: int) -> int:
    """Exact integer half-up rounding for basis-point percentages (10_000 bps = 100%)."""
    if amount_minor <= 0 or bps <= 0:
        return 0
    return (amount_minor * bps + 5_000) // 10_000


class CatalogService:
    """Authoritative product catalog, multi-currency quote estimator, and cell registry."""

    @classmethod
    async def list_plans(
        cls, session: AsyncSession, *, currency_code: str | None = None
    ) -> list[PlanResponse]:
        plans = (
            (
                await session.execute(
                    select(Plan).where(Plan.is_active.is_(True)).order_by(Plan.included_seats)
                )
            )
            .scalars()
            .all()
        )
        price_stmt = select(PriceBookEntry).where(
            PriceBookEntry.target_type == "plan", PriceBookEntry.is_active.is_(True)
        )
        if currency_code:
            price_stmt = price_stmt.where(PriceBookEntry.currency_code == currency_code.upper())
        prices = (await session.execute(price_stmt)).scalars().all()
        prices_by_plan: dict[str, list[PriceEntryResponse]] = {}
        for entry in prices:
            prices_by_plan.setdefault(entry.target_code, []).append(
                PriceEntryResponse(
                    currency_code=entry.currency_code,
                    billing_interval=entry.billing_interval,
                    unit_amount_minor=entry.unit_amount_minor,
                    stripe_price_id=entry.stripe_price_id,
                )
            )

        return [
            PlanResponse(
                id=p.id,
                code=p.code,
                name=p.name,
                description=p.description,
                is_self_serve_eligible=p.is_self_serve_eligible,
                included_seats=p.included_seats,
                min_seats=p.min_seats,
                included_storage_gb=p.included_storage_gb,
                default_features=p.default_features_jsonb,
                support_sla_tier=p.support_sla_tier,
                trial_days=p.trial_days,
                prices=prices_by_plan.get(p.code, []),
            )
            for p in plans
        ]

    @classmethod
    async def list_addons(
        cls, session: AsyncSession, *, currency_code: str | None = None
    ) -> list[AddonResponse]:
        addons = (
            (
                await session.execute(
                    select(Addon).where(Addon.is_active.is_(True)).order_by(Addon.code)
                )
            )
            .scalars()
            .all()
        )
        price_stmt = select(PriceBookEntry).where(
            PriceBookEntry.target_type == "addon", PriceBookEntry.is_active.is_(True)
        )
        if currency_code:
            price_stmt = price_stmt.where(PriceBookEntry.currency_code == currency_code.upper())
        prices = (await session.execute(price_stmt)).scalars().all()
        prices_by_addon: dict[str, list[PriceEntryResponse]] = {}
        for entry in prices:
            prices_by_addon.setdefault(entry.target_code, []).append(
                PriceEntryResponse(
                    currency_code=entry.currency_code,
                    billing_interval=entry.billing_interval,
                    unit_amount_minor=entry.unit_amount_minor,
                    stripe_price_id=entry.stripe_price_id,
                )
            )
        return [
            AddonResponse(
                id=a.id,
                code=a.code,
                name=a.name,
                description=a.description,
                unit_type=a.unit_type,
                prices=prices_by_addon.get(a.code, []),
            )
            for a in addons
        ]

    @classmethod
    async def _find_price(
        cls,
        session: AsyncSession,
        *,
        target_type: str,
        target_code: str,
        currency_code: str,
        billing_interval: str,
    ) -> PriceBookEntry:
        entry = (
            await session.execute(
                select(PriceBookEntry).where(
                    PriceBookEntry.target_type == target_type,
                    PriceBookEntry.target_code == target_code,
                    PriceBookEntry.currency_code == currency_code,
                    PriceBookEntry.billing_interval == billing_interval,
                    PriceBookEntry.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if entry is None:
            raise NotFoundError(
                f"No active {currency_code}/{billing_interval} price found for "
                f"{target_type} '{target_code}'.",
                code="PRICE_BOOK_ENTRY_NOT_FOUND",
            )
        return entry

    @classmethod
    async def estimate(cls, session: AsyncSession, req: EstimateRequest) -> EstimateResponse:
        """Compute authoritative integer minor-unit estimate with tax & reverse-charge rules."""
        plan = (
            await session.execute(
                select(Plan).where(Plan.code == req.plan_code.lower(), Plan.is_active.is_(True))
            )
        ).scalar_one_or_none()
        if plan is None:
            raise NotFoundError(f"Plan '{req.plan_code}' not found.", code="PLAN_NOT_FOUND")

        if req.seats < plan.min_seats:
            raise BadRequestError(
                f"Plan '{plan.code}' requires at least {plan.min_seats} seats.",
                code="SEATS_BELOW_PLAN_MINIMUM",
            )

        duration = req.duration_months or DEFAULT_DURATION_BY_INTERVAL[req.billing_interval]
        currency = req.currency_code.upper()
        country = req.country_code.upper()

        lines: list[EstimateLineItem] = []

        if plan.code == "free":
            plan_unit_minor = 0
        else:
            plan_price = await cls._find_price(
                session,
                target_type="plan",
                target_code=plan.code,
                currency_code=currency,
                billing_interval=req.billing_interval,
            )
            plan_unit_minor = plan_price.unit_amount_minor

        plan_total = plan_unit_minor * req.seats * duration
        lines.append(
            EstimateLineItem(
                item_type="plan",
                code=plan.code,
                description=f"{plan.name} ({req.seats} seats x {duration} mo)",
                quantity=req.seats,
                duration_months=duration,
                unit_amount_minor=plan_unit_minor,
                line_total_minor=plan_total,
            )
        )

        for addon_req in req.addons:
            addon = (
                await session.execute(
                    select(Addon).where(
                        Addon.code == addon_req.code.lower(), Addon.is_active.is_(True)
                    )
                )
            ).scalar_one_or_none()
            if addon is None:
                raise NotFoundError(f"Add-on '{addon_req.code}' not found.", code="ADDON_NOT_FOUND")
            addon_price = await cls._find_price(
                session,
                target_type="addon",
                target_code=addon.code,
                currency_code=currency,
                billing_interval=req.billing_interval,
            )
            addon_total = addon_price.unit_amount_minor * addon_req.quantity * duration
            lines.append(
                EstimateLineItem(
                    item_type="addon",
                    code=addon.code,
                    description=f"{addon.name} (qty {addon_req.quantity} x {duration} mo)",
                    quantity=addon_req.quantity,
                    duration_months=duration,
                    unit_amount_minor=addon_price.unit_amount_minor,
                    line_total_minor=addon_total,
                )
            )

        subtotal_minor = sum(line.line_total_minor for line in lines)
        discount_minor = _apply_bps(subtotal_minor, req.discount_bps)
        taxable_minor = subtotal_minor - discount_minor

        tax_rule = (
            await session.execute(
                select(TaxRule)
                .where(TaxRule.country_code == country, TaxRule.is_active.is_(True))
                .order_by(TaxRule.effective_from_utc.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

        tax_name = tax_rule.tax_name if tax_rule else "None"
        reverse_charge_applied = False
        effective_tax_bps = tax_rule.rate_bps if tax_rule else 0
        if tax_rule and tax_rule.b2b_reverse_charge and req.is_b2b_with_valid_tax_id:
            reverse_charge_applied = True
            effective_tax_bps = 0

        tax_minor = _apply_bps(taxable_minor, effective_tax_bps)
        total_minor = taxable_minor + tax_minor

        return EstimateResponse(
            currency_code=currency,
            billing_interval=req.billing_interval,
            duration_months=duration,
            country_code=country,
            lines=lines,
            subtotal_minor=subtotal_minor,
            discount_bps=req.discount_bps,
            discount_minor=discount_minor,
            taxable_minor=taxable_minor,
            tax_name=tax_name,
            tax_rate_bps=effective_tax_bps,
            reverse_charge_applied=reverse_charge_applied,
            tax_minor=tax_minor,
            total_minor=total_minor,
            requires_finance_approval=req.discount_bps > FINANCE_APPROVAL_DISCOUNT_THRESHOLD_BPS,
        )

    @classmethod
    async def list_region_cells(
        cls, session: AsyncSession, *, only_accepting: bool = False
    ) -> list[RegionCellResponse]:
        stmt = select(RegionCell).order_by(RegionCell.cell_code)
        if only_accepting:
            stmt = stmt.where(
                RegionCell.is_accepting_new.is_(True), RegionCell.health_status == "Healthy"
            )
        rows = (await session.execute(stmt)).scalars().all()
        return [
            RegionCellResponse(
                id=c.id,
                cell_code=c.cell_code,
                region_name=c.region_name,
                country_code=c.country_code,
                residency_zone=c.residency_zone,
                workspace_base_domain=c.workspace_base_domain,
                dp_api_base_url=c.dp_api_base_url,
                adapter_type=c.adapter_type,
                max_workspaces=c.max_workspaces,
                active_workspaces=c.active_workspaces,
                available_capacity=max(0, c.max_workspaces - c.active_workspaces),
                health_status=c.health_status,
                is_accepting_new=c.is_accepting_new,
            )
            for c in rows
        ]

    @classmethod
    async def create_region_cell(
        cls, session: AsyncSession, req: RegionCellCreateRequest, *, actor: OpsPrincipal
    ) -> RegionCellResponse:
        code = req.cell_code.strip().lower()
        existing = (
            await session.execute(select(RegionCell).where(RegionCell.cell_code == code))
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError(f"Region cell '{code}' already exists.", code="CELL_EXISTS")

        cell = RegionCell(
            id=new_uuid7(),
            cell_code=code,
            region_name=req.region_name,
            country_code=req.country_code.upper(),
            residency_zone=req.residency_zone.upper(),
            workspace_base_domain=req.workspace_base_domain,
            dp_api_base_url=req.dp_api_base_url,
            adapter_type=req.adapter_type,
            max_workspaces=req.max_workspaces,
            active_workspaces=0,
            health_status="Healthy",
            is_accepting_new=True,
        )
        session.add(cell)
        await session.flush()

        await AuditService.record(
            session,
            actor_type="admin",
            actor_id=str(actor.admin_id),
            actor_email=actor.email,
            actor_role=actor.primary_role,
            action="region_cell.created",
            entity_type="region_cell",
            entity_id=str(cell.id),
            after={"cellCode": cell.cell_code, "residencyZone": cell.residency_zone},
        )
        await session.commit()
        return RegionCellResponse(
            id=cell.id,
            cell_code=cell.cell_code,
            region_name=cell.region_name,
            country_code=cell.country_code,
            residency_zone=cell.residency_zone,
            workspace_base_domain=cell.workspace_base_domain,
            dp_api_base_url=cell.dp_api_base_url,
            adapter_type=cell.adapter_type,
            max_workspaces=cell.max_workspaces,
            active_workspaces=cell.active_workspaces,
            available_capacity=cell.max_workspaces,
            health_status=cell.health_status,
            is_accepting_new=cell.is_accepting_new,
        )

    @classmethod
    async def list_tax_rules(cls, session: AsyncSession) -> list[TaxRuleResponse]:
        rows = (
            (await session.execute(select(TaxRule).order_by(TaxRule.country_code))).scalars().all()
        )
        return [TaxRuleResponse.model_validate(r) for r in rows]

    @classmethod
    async def create_tax_rule(
        cls, session: AsyncSession, req: TaxRuleCreateRequest, *, actor: OpsPrincipal
    ) -> TaxRuleResponse:
        rule = TaxRule(
            id=new_uuid7(),
            country_code=req.country_code.upper(),
            tax_name=req.tax_name,
            rate_bps=req.rate_bps,
            b2b_reverse_charge=req.b2b_reverse_charge,
            is_active=True,
        )
        session.add(rule)
        await session.flush()

        await AuditService.record(
            session,
            actor_type="admin",
            actor_id=str(actor.admin_id),
            actor_email=actor.email,
            actor_role=actor.primary_role,
            action="tax_rule.created",
            entity_type="tax_rule",
            entity_id=str(rule.id),
            after={
                "countryCode": rule.country_code,
                "taxName": rule.tax_name,
                "rateBps": rule.rate_bps,
            },
        )
        await session.commit()
        return TaxRuleResponse.model_validate(rule)
