"""Identity, OTP, Home-Realm Discovery, Federated IdP, and Staff RBAC services."""

from __future__ import annotations

import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.config import get_settings
from ews_control_plane.core.db import utc_now
from ews_control_plane.core.errors import BadRequestError, ConflictError, NotFoundError
from ews_control_plane.core.ids import new_uuid7
from ews_control_plane.core.redis_client import get_ephemeral_store
from ews_control_plane.core.security import (
    TokenVerifier,
    get_envelope_cipher,
    normalize_email,
)
from ews_control_plane.domains.audit_governance.service import AuditService
from ews_control_plane.domains.identity_access.dependencies import OpsPrincipal
from ews_control_plane.domains.identity_access.models import (
    AdminRegionScope,
    AdminRole,
    AdminRoleAssignment,
    AdminRolePermission,
    AdminUser,
    OrgIdentityProvider,
    User,
)
from ews_control_plane.domains.identity_access.schemas import (
    HomeRealmResponse,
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
from ews_control_plane.domains.organizations.models import Organization, OrgDomain


class IdentityService:
    """Manages internal staff RBAC, OTP sessions, Home-Realm Discovery, and Org IdPs."""

    @classmethod
    async def list_roles(cls, session: AsyncSession) -> list[RoleSummaryResponse]:
        roles = (await session.execute(select(AdminRole).order_by(AdminRole.code))).scalars().all()
        perms = (await session.execute(select(AdminRolePermission))).scalars().all()
        by_role: dict[uuid.UUID, list[str]] = {}
        for p in perms:
            by_role.setdefault(p.role_id, []).append(p.permission_code)
        return [
            RoleSummaryResponse(
                id=r.id,
                code=r.code,
                name=r.name,
                description=r.description,
                permissions=sorted(by_role.get(r.id, [])),
            )
            for r in roles
        ]

    @classmethod
    async def _hydrate_staff_response(
        cls, session: AsyncSession, admin: AdminUser
    ) -> StaffUserResponse:
        role_codes = (
            (
                await session.execute(
                    select(AdminRole.code)
                    .join(AdminRoleAssignment, AdminRoleAssignment.role_id == AdminRole.id)
                    .where(AdminRoleAssignment.admin_user_id == admin.id)
                )
            )
            .scalars()
            .all()
        )
        scopes = (
            (
                await session.execute(
                    select(AdminRegionScope.country_code).where(
                        AdminRegionScope.admin_user_id == admin.id
                    )
                )
            )
            .scalars()
            .all()
        )
        return StaffUserResponse(
            id=admin.id,
            entra_oid=admin.entra_oid,
            email=admin.email,
            full_name=admin.full_name,
            is_active=admin.is_active,
            roles=sorted(role_codes),
            country_scopes=sorted(scopes),
            created_utc=admin.created_utc,
        )

    @classmethod
    async def list_staff(cls, session: AsyncSession) -> list[StaffUserResponse]:
        admins = (
            (await session.execute(select(AdminUser).order_by(AdminUser.created_utc.desc())))
            .scalars()
            .all()
        )
        return [await cls._hydrate_staff_response(session, a) for a in admins]

    @classmethod
    async def create_staff(
        cls, session: AsyncSession, req: StaffUserCreateRequest, *, actor: OpsPrincipal
    ) -> StaffUserResponse:
        email = normalize_email(str(req.email))
        existing = (
            await session.execute(
                select(AdminUser).where(
                    (AdminUser.email == email) | (AdminUser.entra_oid == req.entra_oid)
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError(
                "An internal staff user with this email or Entra OID already exists.",
                code="STAFF_ALREADY_EXISTS",
            )

        roles = (
            (await session.execute(select(AdminRole).where(AdminRole.code.in_(req.role_codes))))
            .scalars()
            .all()
        )
        if len(roles) != len(set(req.role_codes)):
            raise BadRequestError("One or more role codes are invalid.", code="INVALID_ROLE_CODE")

        admin = AdminUser(
            id=new_uuid7(),
            entra_oid=req.entra_oid,
            entra_tid=req.entra_tid,
            email=email,
            full_name=req.full_name,
            is_active=True,
        )
        session.add(admin)
        await session.flush()

        for role in roles:
            session.add(
                AdminRoleAssignment(
                    admin_user_id=admin.id,
                    role_id=role.id,
                    assigned_by=actor.admin_id,
                )
            )
        for cc in sorted({c.strip().upper() for c in req.country_scopes}):
            session.add(AdminRegionScope(id=new_uuid7(), admin_user_id=admin.id, country_code=cc))

        await AuditService.record(
            session,
            actor_type="admin",
            actor_id=str(actor.admin_id),
            actor_email=actor.email,
            actor_role=actor.primary_role,
            action="staff.created",
            entity_type="admin_user",
            entity_id=str(admin.id),
            after={"email": email, "roles": req.role_codes, "countryScopes": req.country_scopes},
        )
        await session.commit()
        return await cls._hydrate_staff_response(session, admin)

    @classmethod
    async def update_staff(
        cls,
        session: AsyncSession,
        *,
        staff_id: uuid.UUID,
        req: StaffUserUpdateRequest,
        actor: OpsPrincipal,
    ) -> StaffUserResponse:
        admin = (
            await session.execute(select(AdminUser).where(AdminUser.id == staff_id))
        ).scalar_one_or_none()
        if admin is None:
            raise NotFoundError("Internal staff user not found.", code="STAFF_NOT_FOUND")

        if req.full_name is not None:
            admin.full_name = req.full_name
        if req.is_active is not None:
            admin.is_active = req.is_active

        if req.role_codes is not None:
            roles = (
                (await session.execute(select(AdminRole).where(AdminRole.code.in_(req.role_codes))))
                .scalars()
                .all()
            )
            if len(roles) != len(set(req.role_codes)):
                raise BadRequestError("Invalid role codes.", code="INVALID_ROLE_CODE")
            await session.execute(
                delete(AdminRoleAssignment).where(AdminRoleAssignment.admin_user_id == admin.id)
            )
            for role in roles:
                session.add(
                    AdminRoleAssignment(
                        admin_user_id=admin.id, role_id=role.id, assigned_by=actor.admin_id
                    )
                )

        if req.country_scopes is not None:
            await session.execute(
                delete(AdminRegionScope).where(AdminRegionScope.admin_user_id == admin.id)
            )
            for cc in sorted({c.strip().upper() for c in req.country_scopes}):
                session.add(
                    AdminRegionScope(id=new_uuid7(), admin_user_id=admin.id, country_code=cc)
                )

        await AuditService.record(
            session,
            actor_type="admin",
            actor_id=str(actor.admin_id),
            actor_email=actor.email,
            actor_role=actor.primary_role,
            action="staff.updated",
            entity_type="admin_user",
            entity_id=str(admin.id),
            after=req.model_dump(exclude_none=True),
        )
        await session.commit()
        return await cls._hydrate_staff_response(session, admin)

    @classmethod
    async def send_email_otp(cls, req: OtpSendRequest, *, client_ip: str) -> OtpSendResponse:
        email = normalize_email(str(req.email))
        store = get_ephemeral_store()
        await store.check_rate_limit(f"otp_ip:{client_ip}", limit=20, window_seconds=300)
        challenge_id, raw_code, ttl = await store.create_otp_challenge(
            channel="email", target=email, purpose=req.purpose
        )
        settings = get_settings()
        expose_dev = settings.app_debug and settings.app_env in ("development", "test")
        return OtpSendResponse(
            challenge_id=challenge_id,
            expires_in_seconds=ttl,
            dev_code=raw_code if expose_dev else None,
        )

    @classmethod
    async def verify_email_otp(
        cls, session: AsyncSession, req: OtpVerifyRequest
    ) -> OtpVerifyResponse:
        email = normalize_email(str(req.email))
        store = get_ephemeral_store()
        await store.verify_otp_challenge(challenge_id=req.challenge_id, target=email, code=req.code)

        user = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
        if user is None:
            user = User(
                id=new_uuid7(),
                email=email,
                full_name=req.full_name or email.split("@")[0],
                is_email_verified=True,
                status="Active",
                last_login_utc=utc_now(),
            )
            session.add(user)
            await session.flush()
        else:
            user.is_email_verified = True
            user.last_login_utc = utc_now()
            if req.full_name:
                user.full_name = req.full_name

        await session.commit()
        token = TokenVerifier().issue_customer_session_token(
            user_id=str(user.id), email=user.email, ttl_minutes=30
        )
        return OtpVerifyResponse(
            verified=True,
            user_id=user.id,
            email=user.email,
            access_token=token,
            expires_in_seconds=1800,
        )

    @classmethod
    async def discover_home_realm(cls, session: AsyncSession, *, email: str) -> HomeRealmResponse:
        normalized = normalize_email(email)
        if "@" not in normalized:
            raise BadRequestError("Valid email address is required.", code="INVALID_EMAIL")
        domain = normalized.split("@", 1)[1]

        org_domain = (
            await session.execute(
                select(OrgDomain).where(OrgDomain.domain == domain, OrgDomain.status == "Verified")
            )
        ).scalar_one_or_none()

        if org_domain is None:
            return HomeRealmResponse(email=normalized, domain=domain, auth_mode="otp_or_social")

        org = (
            await session.execute(
                select(Organization).where(Organization.id == org_domain.organization_id)
            )
        ).scalar_one_or_none()
        idps = (
            (
                await session.execute(
                    select(OrgIdentityProvider).where(
                        OrgIdentityProvider.organization_id == org_domain.organization_id,
                        OrgIdentityProvider.is_active.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        providers = [
            {
                "id": str(idp.id),
                "protocol": idp.protocol,
                "providerName": idp.provider_name,
                "issuerUrl": idp.issuer_url,
            }
            for idp in idps
        ]
        auth_mode = "enterprise_sso" if (org_domain.sso_enforced or providers) else "otp_or_social"
        return HomeRealmResponse(
            email=normalized,
            domain=domain,
            auth_mode=auth_mode,
            organization_id=org.id if org else org_domain.organization_id,
            organization_name=org.display_name if org else None,
            sso_enforced=org_domain.sso_enforced,
            providers=providers,
        )

    @classmethod
    async def configure_org_idp(
        cls,
        session: AsyncSession,
        *,
        org_id: uuid.UUID,
        req: OrgIdpCreateRequest,
        actor_type: str,
        actor_id: str,
        actor_email: str,
    ) -> OrgIdpResponse:
        org = (
            await session.execute(
                select(Organization).where(
                    Organization.id == org_id, Organization.deleted_utc.is_(None)
                )
            )
        ).scalar_one_or_none()
        if org is None:
            raise NotFoundError("Organization not found.", code="ORG_NOT_FOUND")

        encrypted = get_envelope_cipher().encrypt_json(req.secret_config)
        idp = OrgIdentityProvider(
            id=new_uuid7(),
            organization_id=org.id,
            protocol=req.protocol,
            provider_name=req.provider_name,
            issuer_url=req.issuer_url,
            client_id=req.client_id,
            config_encrypted_blob=encrypted,
            jit_provisioning_enabled=req.jit_provisioning_enabled,
            default_workspace_role=req.default_workspace_role,
            is_active=True,
        )
        session.add(idp)
        await session.flush()

        await AuditService.record(
            session,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_email=actor_email,
            action="organization.idp_configured",
            entity_type="org_identity_provider",
            entity_id=str(idp.id),
            after={
                "organizationId": str(org.id),
                "protocol": idp.protocol,
                "providerName": idp.provider_name,
            },
        )
        await session.commit()
        return OrgIdpResponse.model_validate(idp)

    @classmethod
    async def list_org_idps(
        cls, session: AsyncSession, *, org_id: uuid.UUID
    ) -> list[OrgIdpResponse]:
        rows = (
            (
                await session.execute(
                    select(OrgIdentityProvider)
                    .where(OrgIdentityProvider.organization_id == org_id)
                    .order_by(OrgIdentityProvider.created_utc.desc())
                )
            )
            .scalars()
            .all()
        )
        return [OrgIdpResponse.model_validate(r) for r in rows]
