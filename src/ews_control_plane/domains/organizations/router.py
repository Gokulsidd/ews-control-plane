"""FastAPI routes for Organizations (Customer Console & Internal Ops)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import get_db_session
from ews_control_plane.core.pagination import PageParams, PaginatedResponse
from ews_control_plane.domains.identity_access.dependencies import (
    CustomerPrincipal,
    OpsPrincipal,
    get_current_customer_user,
    require_ops_admin,
)
from ews_control_plane.domains.organizations.schemas import (
    DomainClaimRequest,
    DomainVerifyRequest,
    OrganizationCreateRequest,
    OrganizationResponse,
    OrganizationUpdateRequest,
    OrgDomainResponse,
)
from ews_control_plane.domains.organizations.service import OrganizationService

console_router = APIRouter(prefix="/console/orgs", tags=["Customer Console — Organizations"])
ops_router = APIRouter(prefix="/ops/organizations", tags=["Ops — Organizations"])


@console_router.post("", response_model=OrganizationResponse, status_code=status.HTTP_201_CREATED)
async def create_console_organization(
    req: OrganizationCreateRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    customer: CustomerPrincipal = Depends(get_current_customer_user),
    session: AsyncSession = Depends(get_db_session),
) -> OrganizationResponse:
    return await OrganizationService.create_organization(
        session,
        req,
        actor_type="customer",
        actor_id=str(customer.user_id),
        actor_email=customer.email,
        primary_contact_user_id=customer.user_id,
        idempotency_key=idempotency_key,
    )


@console_router.post(
    "/{org_id}/domains", response_model=OrgDomainResponse, status_code=status.HTTP_201_CREATED
)
async def claim_org_domain(
    org_id: uuid.UUID,
    req: DomainClaimRequest,
    customer: CustomerPrincipal = Depends(get_current_customer_user),
    session: AsyncSession = Depends(get_db_session),
) -> OrgDomainResponse:
    return await OrganizationService.claim_domain(
        session,
        org_id=org_id,
        req=req,
        actor_type="customer",
        actor_id=str(customer.user_id),
        actor_email=customer.email,
    )


@console_router.post("/{org_id}/domains/{domain_id}/verify", response_model=OrgDomainResponse)
async def verify_org_domain(
    org_id: uuid.UUID,
    domain_id: uuid.UUID,
    req: DomainVerifyRequest,
    customer: CustomerPrincipal = Depends(get_current_customer_user),
    session: AsyncSession = Depends(get_db_session),
) -> OrgDomainResponse:
    return await OrganizationService.verify_domain(
        session,
        org_id=org_id,
        domain_id=domain_id,
        req=req,
        actor_type="customer",
        actor_id=str(customer.user_id),
        actor_email=customer.email,
    )


@ops_router.get("", response_model=PaginatedResponse[OrganizationResponse])
async def list_ops_organizations(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    country_code: str | None = Query(default=None, min_length=2, max_length=2),
    search: str | None = Query(default=None),
    principal: OpsPrincipal = Depends(require_ops_admin("orgs:read")),
    session: AsyncSession = Depends(get_db_session),
) -> PaginatedResponse[OrganizationResponse]:
    return await OrganizationService.list_for_ops(
        session,
        principal=principal,
        page_params=PageParams(page=page, page_size=page_size),
        country_code=country_code,
        search=search,
    )


@ops_router.post("", response_model=OrganizationResponse, status_code=status.HTTP_201_CREATED)
async def create_ops_organization(
    req: OrganizationCreateRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    principal: OpsPrincipal = Depends(require_ops_admin("orgs:write")),
    session: AsyncSession = Depends(get_db_session),
) -> OrganizationResponse:
    principal.assert_country_access(req.country_code)
    return await OrganizationService.create_organization(
        session,
        req,
        actor_type="admin",
        actor_id=str(principal.admin_id),
        actor_email=principal.email,
        actor_role=principal.primary_role,
        idempotency_key=idempotency_key,
    )


@ops_router.get("/{org_id}", response_model=OrganizationResponse)
async def get_ops_organization(
    org_id: uuid.UUID,
    principal: OpsPrincipal = Depends(require_ops_admin("orgs:read")),
    session: AsyncSession = Depends(get_db_session),
) -> OrganizationResponse:
    return await OrganizationService.get_for_ops(session, org_id=org_id, principal=principal)


@ops_router.patch("/{org_id}", response_model=OrganizationResponse)
async def update_ops_organization(
    org_id: uuid.UUID,
    req: OrganizationUpdateRequest,
    principal: OpsPrincipal = Depends(require_ops_admin("orgs:write")),
    session: AsyncSession = Depends(get_db_session),
) -> OrganizationResponse:
    return await OrganizationService.update_for_ops(
        session, org_id=org_id, req=req, principal=principal
    )
