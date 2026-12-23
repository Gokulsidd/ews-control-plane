"""FastAPI routes for Public Auth/OTP, Customer Console SSO, and Internal Ops Staff/RBAC."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import get_db_session
from ews_control_plane.domains.identity_access.dependencies import (
    CustomerPrincipal,
    OpsPrincipal,
    get_current_customer_user,
    require_ops_admin,
)
from ews_control_plane.domains.identity_access.schemas import (
    HomeRealmResponse,
    OpsMeResponse,
    OrgIdpCreateRequest,
    OrgIdpResponse,
    OtpSendRequest,
    OtpSendResponse,
    OtpVerifyRequest,
    OtpVerifyResponse,
    RoleSummaryResponse,
    StaffUserCreateRequest,
    StaffUserResponse,
    StaffUserUpdateRequest,
)
from ews_control_plane.domains.identity_access.service import IdentityService

auth_router = APIRouter(prefix="/auth", tags=["Public — Auth & Home-Realm Discovery"])
console_sso_router = APIRouter(prefix="/console/orgs", tags=["Customer Console — SSO & Identity"])
ops_router = APIRouter(prefix="/ops", tags=["Ops — Staff & RBAC"])


@auth_router.post("/otp/send", response_model=OtpSendResponse)
async def send_otp(req: OtpSendRequest, request: Request) -> OtpSendResponse:
    client_ip = request.client.host if request.client else "unknown"
    return await IdentityService.send_email_otp(req, client_ip=client_ip)


@auth_router.post("/otp/verify", response_model=OtpVerifyResponse)
async def verify_otp(
    req: OtpVerifyRequest,
    session: AsyncSession = Depends(get_db_session),
) -> OtpVerifyResponse:
    return await IdentityService.verify_email_otp(session, req)


@auth_router.get("/home-realm", response_model=HomeRealmResponse)
async def home_realm_discovery(
    email: str = Query(..., min_length=5),
    session: AsyncSession = Depends(get_db_session),
) -> HomeRealmResponse:
    return await IdentityService.discover_home_realm(session, email=email)


@console_sso_router.post(
    "/{org_id}/sso-providers",
    response_model=OrgIdpResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_org_sso_provider(
    org_id: uuid.UUID,
    req: OrgIdpCreateRequest,
    customer: CustomerPrincipal = Depends(get_current_customer_user),
    session: AsyncSession = Depends(get_db_session),
) -> OrgIdpResponse:
    return await IdentityService.configure_org_idp(
        session,
        org_id=org_id,
        req=req,
        actor_type="customer",
        actor_id=str(customer.user_id),
        actor_email=customer.email,
    )


@console_sso_router.get("/{org_id}/sso-providers", response_model=list[OrgIdpResponse])
async def list_org_sso_providers(
    org_id: uuid.UUID,
    _customer: CustomerPrincipal = Depends(get_current_customer_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[OrgIdpResponse]:
    return await IdentityService.list_org_idps(session, org_id=org_id)


@ops_router.get("/me", response_model=OpsMeResponse)
async def get_ops_me(principal: OpsPrincipal = Depends(require_ops_admin())) -> OpsMeResponse:
    return OpsMeResponse(
        admin_id=principal.admin_id,
        entra_oid=principal.entra_oid,
        email=principal.email,
        full_name=principal.full_name,
        roles=sorted(principal.roles),
        permissions=sorted(principal.permissions),
        allowed_countries=sorted(principal.allowed_countries),
        is_global=principal.is_global,
    )


@ops_router.get("/roles", response_model=list[RoleSummaryResponse])
async def list_ops_roles(
    _principal: OpsPrincipal = Depends(require_ops_admin("staff:read")),
    session: AsyncSession = Depends(get_db_session),
) -> list[RoleSummaryResponse]:
    return await IdentityService.list_roles(session)


@ops_router.get("/staff-users", response_model=list[StaffUserResponse])
async def list_staff_users(
    _principal: OpsPrincipal = Depends(require_ops_admin("staff:read")),
    session: AsyncSession = Depends(get_db_session),
) -> list[StaffUserResponse]:
    return await IdentityService.list_staff(session)


@ops_router.post(
    "/staff-users", response_model=StaffUserResponse, status_code=status.HTTP_201_CREATED
)
async def create_staff_user(
    req: StaffUserCreateRequest,
    principal: OpsPrincipal = Depends(require_ops_admin("staff:manage")),
    session: AsyncSession = Depends(get_db_session),
) -> StaffUserResponse:
    return await IdentityService.create_staff(session, req, actor=principal)


@ops_router.patch("/staff-users/{staff_id}", response_model=StaffUserResponse)
async def update_staff_user(
    staff_id: uuid.UUID,
    req: StaffUserUpdateRequest,
    principal: OpsPrincipal = Depends(require_ops_admin("staff:manage")),
    session: AsyncSession = Depends(get_db_session),
) -> StaffUserResponse:
    return await IdentityService.update_staff(session, staff_id=staff_id, req=req, actor=principal)
