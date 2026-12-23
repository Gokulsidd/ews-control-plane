"""Business logic for Organizations, ABAC region scoping, and DNS TXT Domain Verification."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import utc_now
from ews_control_plane.core.errors import BadRequestError, ConflictError, NotFoundError
from ews_control_plane.core.idempotency import IdempotencyService
from ews_control_plane.core.ids import new_uuid7
from ews_control_plane.core.pagination import PageParams, PaginatedResponse
from ews_control_plane.core.security import constant_time_equals, normalize_email
from ews_control_plane.domains.audit_governance.service import AuditService
from ews_control_plane.domains.identity_access.dependencies import OpsPrincipal
from ews_control_plane.domains.organizations.models import Organization, OrgDomain
from ews_control_plane.domains.organizations.schemas import (
    DomainClaimRequest,
    DomainVerifyRequest,
    OrganizationCreateRequest,
    OrganizationResponse,
    OrganizationUpdateRequest,
    OrgDomainResponse,
)

FREE_CONSUMER_DOMAINS = frozenset(
    {
        "gmail.com",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "yahoo.com",
        "icloud.com",
        "proton.me",
        "protonmail.com",
    }
)


class OrganizationService:
    """Manages legal customer organizations and corporate domain claims."""

    @staticmethod
    def _generate_org_code() -> str:
        year = datetime.now(UTC).year
        suffix = secrets.token_hex(3).upper()
        return f"ORG-{year}-{suffix}"

    @staticmethod
    def _to_domain_response(dom: OrgDomain) -> OrgDomainResponse:
        return OrgDomainResponse(
            id=dom.id,
            organization_id=dom.organization_id,
            domain=dom.domain,
            verification_method=dom.verification_method,
            verification_token=dom.verification_token,
            dns_txt_record=f"ews-verify={dom.verification_token}",
            entra_tenant_id=dom.entra_tenant_id,
            status=dom.status,
            sso_enforced=dom.sso_enforced,
            verified_utc=dom.verified_utc,
            created_utc=dom.created_utc,
        )

    @classmethod
    async def create_organization(
        cls,
        session: AsyncSession,
        req: OrganizationCreateRequest,
        *,
        actor_type: str,
        actor_id: str,
        actor_email: str | None = None,
        actor_role: str | None = None,
        primary_contact_user_id: uuid.UUID | None = None,
        idempotency_key: str | None = None,
    ) -> OrganizationResponse:
        idem = IdempotencyService()
        payload_dict = req.model_dump(mode="json")
        if idempotency_key:
            cached = await idem.lookup(
                session,
                idempotency_key=idempotency_key,
                route_key="POST:/orgs",
                actor_fingerprint=f"{actor_type}:{actor_id}",
                payload=payload_dict,
            )
            if cached is not None:
                return OrganizationResponse.model_validate(cached[1])

        country = req.country_code.upper()
        org = Organization(
            id=new_uuid7(),
            org_code=cls._generate_org_code(),
            account_segment=req.account_segment,
            legal_name=req.legal_name,
            display_name=req.display_name or req.legal_name,
            country_code=country,
            tax_id=req.tax_id,
            billing_email=normalize_email(str(req.billing_email)) if req.billing_email else None,
            billing_address_jsonb=req.billing_address,
            primary_contact_user_id=primary_contact_user_id,
            status="Onboarding",
        )
        session.add(org)
        await session.flush()

        await AuditService.record(
            session,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_email=actor_email,
            actor_role=actor_role,
            action="organization.created",
            entity_type="organization",
            entity_id=str(org.id),
            after={"orgCode": org.org_code, "legalName": org.legal_name, "country": country},
        )

        resp = OrganizationResponse.model_validate(org)
        if idempotency_key:
            await idem.store(
                session,
                idempotency_key=idempotency_key,
                route_key="POST:/orgs",
                actor_fingerprint=f"{actor_type}:{actor_id}",
                payload=payload_dict,
                status_code=201,
                response_body=resp.model_dump(mode="json", by_alias=True),
            )
        await session.commit()
        return resp

    @classmethod
    async def list_for_ops(
        cls,
        session: AsyncSession,
        *,
        principal: OpsPrincipal,
        page_params: PageParams,
        country_code: str | None = None,
        search: str | None = None,
    ) -> PaginatedResponse[OrganizationResponse]:
        stmt = select(Organization).where(Organization.deleted_utc.is_(None))
        count_stmt = (
            select(func.count()).select_from(Organization).where(Organization.deleted_utc.is_(None))
        )

        # Enforce ABAC country region scope automatically
        if not principal.is_global:
            if not principal.allowed_countries:
                return PaginatedResponse.build(
                    [], total=0, page=page_params.page, page_size=page_params.page_size
                )
            stmt = stmt.where(Organization.country_code.in_(principal.allowed_countries))
            count_stmt = count_stmt.where(
                Organization.country_code.in_(principal.allowed_countries)
            )

        if country_code:
            cc = country_code.upper()
            principal.assert_country_access(cc)
            stmt = stmt.where(Organization.country_code == cc)
            count_stmt = count_stmt.where(Organization.country_code == cc)

        if search:
            pattern = f"%{search.strip()}%"
            cond = or_(
                Organization.legal_name.ilike(pattern),
                Organization.display_name.ilike(pattern),
                Organization.org_code.ilike(pattern),
            )
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)

        total = int((await session.execute(count_stmt)).scalar_one())
        rows = (
            (
                await session.execute(
                    stmt.order_by(Organization.created_utc.desc())
                    .offset(page_params.offset)
                    .limit(page_params.page_size)
                )
            )
            .scalars()
            .all()
        )
        return PaginatedResponse.build(
            [OrganizationResponse.model_validate(r) for r in rows],
            total=total,
            page=page_params.page,
            page_size=page_params.page_size,
        )

    @classmethod
    async def get_for_ops(
        cls, session: AsyncSession, *, org_id: uuid.UUID, principal: OpsPrincipal
    ) -> OrganizationResponse:
        org = (
            await session.execute(
                select(Organization).where(
                    Organization.id == org_id, Organization.deleted_utc.is_(None)
                )
            )
        ).scalar_one_or_none()
        if org is None:
            raise NotFoundError("Organization not found.", code="ORG_NOT_FOUND")
        principal.assert_country_access(org.country_code)
        return OrganizationResponse.model_validate(org)

    @classmethod
    async def update_for_ops(
        cls,
        session: AsyncSession,
        *,
        org_id: uuid.UUID,
        req: OrganizationUpdateRequest,
        principal: OpsPrincipal,
    ) -> OrganizationResponse:
        org = (
            await session.execute(
                select(Organization).where(
                    Organization.id == org_id, Organization.deleted_utc.is_(None)
                )
            )
        ).scalar_one_or_none()
        if org is None:
            raise NotFoundError("Organization not found.", code="ORG_NOT_FOUND")
        principal.assert_country_access(org.country_code)

        if org.version != req.version:
            raise ConflictError(
                "Organization was modified by another request. Refresh and retry.",
                code="STALE_VERSION_CONFLICT",
            )

        before = {
            "legalName": org.legal_name,
            "taxId": org.tax_id,
            "status": org.status,
            "version": org.version,
        }
        if req.legal_name is not None:
            org.legal_name = req.legal_name
        if req.display_name is not None:
            org.display_name = req.display_name
        if req.tax_id is not None:
            org.tax_id = req.tax_id
        if req.billing_email is not None:
            org.billing_email = normalize_email(str(req.billing_email))
        if req.billing_address is not None:
            org.billing_address_jsonb = req.billing_address
        if req.status is not None:
            org.status = req.status
        org.version += 1

        await AuditService.record(
            session,
            actor_type="admin",
            actor_id=str(principal.admin_id),
            actor_email=principal.email,
            actor_role=principal.primary_role,
            action="organization.updated",
            entity_type="organization",
            entity_id=str(org.id),
            before=before,
            after={
                "legalName": org.legal_name,
                "taxId": org.tax_id,
                "status": org.status,
                "version": org.version,
            },
        )
        await session.commit()
        await session.refresh(org)
        return OrganizationResponse.model_validate(org)

    @classmethod
    async def claim_domain(
        cls,
        session: AsyncSession,
        *,
        org_id: uuid.UUID,
        req: DomainClaimRequest,
        actor_type: str,
        actor_id: str,
        actor_email: str | None = None,
    ) -> OrgDomainResponse:
        org = (
            await session.execute(
                select(Organization).where(
                    Organization.id == org_id, Organization.deleted_utc.is_(None)
                )
            )
        ).scalar_one_or_none()
        if org is None:
            raise NotFoundError("Organization not found.", code="ORG_NOT_FOUND")

        domain = req.domain.strip().lower().lstrip("@")
        if "." not in domain or " " in domain:
            raise BadRequestError("Invalid domain format.", code="INVALID_DOMAIN")
        if domain in FREE_CONSUMER_DOMAINS:
            raise BadRequestError(
                f"Public consumer domain '{domain}' cannot be claimed by an organization.",
                code="PUBLIC_DOMAIN_NOT_CLAIMABLE",
            )

        verified_existing = (
            await session.execute(
                select(OrgDomain).where(OrgDomain.domain == domain, OrgDomain.status == "Verified")
            )
        ).scalar_one_or_none()
        if verified_existing is not None:
            raise ConflictError(
                f"Domain '{domain}' is already verified by another organization.",
                code="DOMAIN_ALREADY_VERIFIED",
            )

        token = secrets.token_urlsafe(24)
        dom = OrgDomain(
            id=new_uuid7(),
            organization_id=org.id,
            domain=domain,
            verification_method=req.verification_method,
            verification_token=token,
            entra_tenant_id=req.entra_tenant_id,
            status="Pending",
            sso_enforced=False,
        )
        session.add(dom)
        await session.flush()

        await AuditService.record(
            session,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_email=actor_email,
            action="organization.domain_claimed",
            entity_type="org_domain",
            entity_id=str(dom.id),
            after={"organizationId": str(org.id), "domain": domain},
        )
        await session.commit()
        return cls._to_domain_response(dom)

    @classmethod
    async def verify_domain(
        cls,
        session: AsyncSession,
        *,
        org_id: uuid.UUID,
        domain_id: uuid.UUID,
        req: DomainVerifyRequest,
        actor_type: str,
        actor_id: str,
        actor_email: str | None = None,
    ) -> OrgDomainResponse:
        dom = (
            await session.execute(
                select(OrgDomain).where(
                    OrgDomain.id == domain_id, OrgDomain.organization_id == org_id
                )
            )
        ).scalar_one_or_none()
        if dom is None:
            raise NotFoundError("Domain claim not found.", code="DOMAIN_NOT_FOUND")

        if dom.status == "Verified":
            return cls._to_domain_response(dom)

        expected_txt = f"ews-verify={dom.verification_token}"
        provided = (req.proof_token or "").strip()
        if not provided or (
            not constant_time_equals(provided, dom.verification_token)
            and not constant_time_equals(provided, expected_txt)
        ):
            raise BadRequestError(
                "DNS TXT verification token does not match.",
                code="DOMAIN_VERIFICATION_FAILED",
            )

        # Ensure no race verified the same domain in another org
        other = (
            await session.execute(
                select(OrgDomain).where(
                    OrgDomain.domain == dom.domain,
                    OrgDomain.status == "Verified",
                    OrgDomain.id != dom.id,
                )
            )
        ).scalar_one_or_none()
        if other is not None:
            raise ConflictError(
                f"Domain '{dom.domain}' is already verified by another organization.",
                code="DOMAIN_ALREADY_VERIFIED",
            )

        dom.status = "Verified"
        dom.sso_enforced = req.sso_enforced
        dom.verified_utc = utc_now()

        await AuditService.record(
            session,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_email=actor_email,
            action="organization.domain_verified",
            entity_type="org_domain",
            entity_id=str(dom.id),
            after={"domain": dom.domain, "ssoEnforced": dom.sso_enforced},
        )
        await session.commit()
        return cls._to_domain_response(dom)
