"""FastAPI routes for Public Catalog, Multi-Currency Estimator, Tax Rules & Region Cells."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import get_db_session
from ews_control_plane.domains.catalog_cpq.schemas import (
    AddonResponse,
    EstimateRequest,
    EstimateResponse,
    PlanResponse,
    RegionCellCreateRequest,
    RegionCellResponse,
    TaxRuleCreateRequest,
    TaxRuleResponse,
)
from ews_control_plane.domains.catalog_cpq.service import CatalogService
from ews_control_plane.domains.identity_access.dependencies import (
    OpsPrincipal,
    require_ops_admin,
)

public_router = APIRouter(prefix="/catalog", tags=["Public — Catalog & Pricing"])
ops_router = APIRouter(prefix="/ops", tags=["Ops — Region Cells & Tax"])


@public_router.get("/plans", response_model=list[PlanResponse])
async def list_plans(
    currency: str | None = Query(default=None, min_length=3, max_length=3),
    session: AsyncSession = Depends(get_db_session),
) -> list[PlanResponse]:
    return await CatalogService.list_plans(session, currency_code=currency)


@public_router.get("/addons", response_model=list[AddonResponse])
async def list_addons(
    currency: str | None = Query(default=None, min_length=3, max_length=3),
    session: AsyncSession = Depends(get_db_session),
) -> list[AddonResponse]:
    return await CatalogService.list_addons(session, currency_code=currency)


@public_router.post("/estimate", response_model=EstimateResponse)
async def estimate_price(
    req: EstimateRequest,
    session: AsyncSession = Depends(get_db_session),
) -> EstimateResponse:
    return await CatalogService.estimate(session, req)


@public_router.get("/region-cells", response_model=list[RegionCellResponse])
async def list_public_region_cells(
    session: AsyncSession = Depends(get_db_session),
) -> list[RegionCellResponse]:
    return await CatalogService.list_region_cells(session, only_accepting=True)


@ops_router.get("/region-cells", response_model=list[RegionCellResponse])
async def list_ops_region_cells(
    _principal: OpsPrincipal = Depends(require_ops_admin("region_cells:read")),
    session: AsyncSession = Depends(get_db_session),
) -> list[RegionCellResponse]:
    return await CatalogService.list_region_cells(session, only_accepting=False)


@ops_router.post(
    "/region-cells", response_model=RegionCellResponse, status_code=status.HTTP_201_CREATED
)
async def create_ops_region_cell(
    req: RegionCellCreateRequest,
    principal: OpsPrincipal = Depends(require_ops_admin("region_cells:manage")),
    session: AsyncSession = Depends(get_db_session),
) -> RegionCellResponse:
    return await CatalogService.create_region_cell(session, req, actor=principal)


@ops_router.get("/tax-rules", response_model=list[TaxRuleResponse])
async def list_ops_tax_rules(
    _principal: OpsPrincipal = Depends(require_ops_admin("catalog:read")),
    session: AsyncSession = Depends(get_db_session),
) -> list[TaxRuleResponse]:
    return await CatalogService.list_tax_rules(session)


@ops_router.post("/tax-rules", response_model=TaxRuleResponse, status_code=status.HTTP_201_CREATED)
async def create_ops_tax_rule(
    req: TaxRuleCreateRequest,
    principal: OpsPrincipal = Depends(require_ops_admin("catalog:manage")),
    session: AsyncSession = Depends(get_db_session),
) -> TaxRuleResponse:
    return await CatalogService.create_tax_rule(session, req, actor=principal)
