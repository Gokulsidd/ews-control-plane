"""FastAPI application factory for XecTec EWS Enterprise Control Plane."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from ews_control_plane import __version__
from ews_control_plane.core.config import Settings, get_settings
from ews_control_plane.core.db import get_db_manager
from ews_control_plane.core.errors import register_exception_handlers
from ews_control_plane.core.observability import RequestContextMiddleware, configure_logging
from ews_control_plane.core.redis_client import get_ephemeral_store
from ews_control_plane.core.security import get_ed25519_manager
from ews_control_plane.domains.ai_platform.router import (
    ops_ai_router,
    portal_ai_router,
)
from ews_control_plane.domains.approvals_compliance.router import (
    approvals_router,
    policies_router,
)
from ews_control_plane.domains.audit_governance.router import (
    governance_router,
)
from ews_control_plane.domains.audit_governance.router import (
    router as audit_router,
)
from ews_control_plane.domains.billing_finance.router import (
    console_billing_router,
    ops_finance_router,
)
from ews_control_plane.domains.catalog_cpq.deals_router import (
    console_quotes_router,
    enterprise_router,
    ops_deals_router,
)
from ews_control_plane.domains.catalog_cpq.router import (
    ops_router as catalog_ops_router,
)
from ews_control_plane.domains.catalog_cpq.router import (
    public_router as catalog_public_router,
)
from ews_control_plane.domains.events_outbox.router import router as outbox_router
from ews_control_plane.domains.identity_access.router import (
    auth_router,
    console_sso_router,
)
from ews_control_plane.domains.identity_access.router import (
    ops_router as identity_ops_router,
)
from ews_control_plane.domains.identity_access.scim_router import (
    console_scim_router,
    scim_v2_router,
)
from ews_control_plane.domains.onboarding_workflows.router import (
    plg_router,
    webhooks_router,
)
from ews_control_plane.domains.organizations.router import (
    console_router as org_console_router,
)
from ews_control_plane.domains.organizations.router import (
    ops_router as org_ops_router,
)
from ews_control_plane.domains.subscriptions_entitlements.router import (
    console_router as entitlements_console_router,
)
from ews_control_plane.domains.subscriptions_entitlements.router import (
    dp_router as dp_auth_router,
)
from ews_control_plane.domains.subscriptions_entitlements.router import (
    ops_router as entitlements_ops_router,
)
from ews_control_plane.domains.subscriptions_entitlements.router import (
    ops_subs_router,
)
from ews_control_plane.domains.workspaces_fleet.router import (
    console_router as workspaces_console_router,
)
from ews_control_plane.domains.workspaces_fleet.router import (
    ops_router as workspaces_ops_router,
)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Manage startup & clean shutdown of DB and Redis pools."""
    settings = get_settings()
    configure_logging(debug=settings.app_debug)
    yield
    await get_ephemeral_store().close()
    await get_db_manager().dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and wire the FastAPI Control Plane application."""
    cfg = settings or get_settings()
    app = FastAPI(
        title=cfg.app_name,
        version=__version__,
        description=(
            "Clean-slate Enterprise SaaS Control Plane for XecTec EWS: Organizations, "
            "Federated Identity/RBAC, Multi-Currency Catalog & CPQ, Temporal Workflows, "
            "Subscriptions/Entitlements, Billing & AI."
        ),
        lifespan=lifespan,
    )

    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.app_allowed_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_exception_handlers(app)

    # === Health & Cryptographic Discovery ===
    @app.get("/health/live", tags=["System — Health & Discovery"])
    async def health_live() -> dict[str, str]:
        return {"status": "alive", "service": "ews-control-plane", "version": __version__}

    @app.get("/health/ready", tags=["System — Health & Discovery"])
    async def health_ready() -> JSONResponse:
        checks: dict[str, str] = {}
        ok = True
        try:
            await get_db_manager().check_ready()
            checks["postgres"] = "ok"
        except Exception as exc:  # noqa: BLE001
            checks["postgres"] = f"error: {type(exc).__name__}"
            ok = False

        try:
            await get_ephemeral_store().ping()
            checks["redis"] = "ok"
        except Exception as exc:  # noqa: BLE001
            checks["redis"] = f"error: {type(exc).__name__}"
            ok = False

        return JSONResponse(
            status_code=status.HTTP_200_OK if ok else status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "ready" if ok else "degraded", "checks": checks},
        )

    @app.get("/.well-known/ews-entitlement-jwks.json", tags=["System — Health & Discovery"])
    async def entitlement_jwks() -> dict[str, Any]:
        """Public Ed25519 JWKS endpoint for zero-SPOF offline DMS capability verification."""
        return get_ed25519_manager().public_jwks()

    # === Versioned /api/v1 Domain Routers ===
    prefix = cfg.app_api_prefix
    app.include_router(auth_router, prefix=prefix)
    app.include_router(catalog_public_router, prefix=prefix)
    app.include_router(plg_router, prefix=prefix)
    app.include_router(enterprise_router, prefix=prefix)
    app.include_router(webhooks_router, prefix=prefix)
    app.include_router(dp_auth_router, prefix=prefix)
    app.include_router(org_console_router, prefix=prefix)
    app.include_router(console_sso_router, prefix=prefix)
    app.include_router(console_scim_router, prefix=prefix)
    app.include_router(console_quotes_router, prefix=prefix)
    app.include_router(console_billing_router, prefix=prefix)
    app.include_router(workspaces_console_router, prefix=prefix)
    app.include_router(entitlements_console_router, prefix=prefix)
    app.include_router(identity_ops_router, prefix=prefix)
    app.include_router(org_ops_router, prefix=prefix)
    app.include_router(catalog_ops_router, prefix=prefix)
    app.include_router(ops_deals_router, prefix=prefix)
    app.include_router(approvals_router, prefix=prefix)
    app.include_router(policies_router, prefix=prefix)
    app.include_router(ops_finance_router, prefix=prefix)
    app.include_router(ops_subs_router, prefix=prefix)
    app.include_router(workspaces_ops_router, prefix=prefix)
    app.include_router(entitlements_ops_router, prefix=prefix)
    app.include_router(outbox_router, prefix=prefix)
    app.include_router(audit_router, prefix=prefix)
    app.include_router(governance_router, prefix=prefix)
    app.include_router(portal_ai_router, prefix=prefix)
    app.include_router(ops_ai_router, prefix=prefix)

    # RFC 7644 SCIM 2.0 root surface (/scim/v2/Users)
    app.include_router(scim_v2_router)

    return app


app = create_app()
