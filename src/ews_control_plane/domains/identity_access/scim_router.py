"""FastAPI routes for Customer Console SCIM Tokens and RFC 7644 /scim/v2/Users."""

from __future__ import annotations

import re
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import get_db_session
from ews_control_plane.core.errors import UnauthorizedError
from ews_control_plane.domains.identity_access.dependencies import (
    CustomerPrincipal,
    get_current_customer_user,
)
from ews_control_plane.domains.identity_access.scim_models import ScimDirectory
from ews_control_plane.domains.identity_access.scim_service import (
    ScimService,
    ScimTokenCreateResponse,
    ScimTokenSummaryResponse,
)

_scim_bearer = HTTPBearer(auto_error=False)

console_scim_router = APIRouter(prefix="/console/workspaces", tags=["Customer Console — SCIM 2.0"])
scim_v2_router = APIRouter(prefix="/scim/v2", tags=["SCIM 2.0 — Directory Provisioning"])


async def _require_scim_directory(
    credentials: HTTPAuthorizationCredentials | None = Depends(_scim_bearer),
    session: AsyncSession = Depends(get_db_session),
) -> ScimDirectory:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("Missing SCIM Bearer token.", code="INVALID_SCIM_TOKEN")
    return await ScimService.authenticate_scim_token(session, credentials.credentials)


@console_scim_router.post(
    "/{workspace_id}/scim-tokens",
    response_model=ScimTokenCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_workspace_scim_token(
    workspace_id: uuid.UUID,
    customer: CustomerPrincipal = Depends(get_current_customer_user),
    session: AsyncSession = Depends(get_db_session),
) -> ScimTokenCreateResponse:
    return await ScimService.create_token(
        session,
        workspace_id=workspace_id,
        actor_type="customer",
        actor_id=str(customer.user_id),
        actor_email=customer.email,
    )


@console_scim_router.get(
    "/{workspace_id}/scim-tokens", response_model=list[ScimTokenSummaryResponse]
)
async def list_workspace_scim_tokens(
    workspace_id: uuid.UUID,
    _customer: CustomerPrincipal = Depends(get_current_customer_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[ScimTokenSummaryResponse]:
    return await ScimService.list_tokens(session, workspace_id=workspace_id)


@scim_v2_router.get("/Users")
async def scim_list_users(
    filter: str | None = Query(default=None),  # noqa: A002
    directory: ScimDirectory = Depends(_require_scim_directory),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    email_filter: str | None = None
    if filter:
        match = re.search(r'userName\s+eq\s+"([^"]+)"', filter, flags=re.IGNORECASE)
        if match:
            email_filter = match.group(1)
    return await ScimService.list_users(session, directory=directory, user_name_filter=email_filter)


@scim_v2_router.post("/Users", status_code=status.HTTP_201_CREATED)
async def scim_create_user(
    payload: dict[str, Any],
    directory: ScimDirectory = Depends(_require_scim_directory),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    return await ScimService.provision_user(session, directory=directory, payload=payload)


@scim_v2_router.patch("/Users/{user_id}")
async def scim_patch_user(
    user_id: uuid.UUID,
    payload: dict[str, Any],
    directory: ScimDirectory = Depends(_require_scim_directory),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    return await ScimService.patch_user(
        session, directory=directory, user_id=user_id, payload=payload
    )
