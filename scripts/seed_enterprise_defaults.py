"""Idempotent enterprise defaults seeder (RBAC roles, dev admins, plans, prices, tax, cells)."""

from __future__ import annotations

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ews_control_plane.core.db import get_db_manager
from ews_control_plane.core.ids import new_uuid7
from ews_control_plane.domains.ai_platform.schemas import KbDocumentIngestRequest
from ews_control_plane.domains.ai_platform.service import AiPlatformService
from ews_control_plane.domains.approvals_compliance.models import ApprovalPolicy
from ews_control_plane.domains.catalog_cpq.models import (
    Addon,
    Plan,
    PriceBookEntry,
    RegionCell,
    TaxRule,
)
from ews_control_plane.domains.identity_access.constants import (
    DEFAULT_ROLE_PERMISSIONS,
    ROLE_DESCRIPTIONS,
)
from ews_control_plane.domains.identity_access.models import (
    AdminRegionScope,
    AdminRole,
    AdminRoleAssignment,
    AdminRolePermission,
    AdminUser,
)


async def seed_all(session: AsyncSession) -> None:
    """Seed enterprise RBAC roles, catalog plans/add-ons, multi-currency prices, tax & cells."""
    # 1. Roles & Permissions
    role_map: dict[str, AdminRole] = {}
    for code, (name, desc) in ROLE_DESCRIPTIONS.items():
        role = (
            await session.execute(select(AdminRole).where(AdminRole.code == code))
        ).scalar_one_or_none()
        if role is None:
            role = AdminRole(id=new_uuid7(), code=code, name=name, description=desc)
            session.add(role)
            await session.flush()
        role_map[code] = role

        existing_perms = set(
            (
                await session.execute(
                    select(AdminRolePermission.permission_code).where(
                        AdminRolePermission.role_id == role.id
                    )
                )
            )
            .scalars()
            .all()
        )
        for perm in DEFAULT_ROLE_PERMISSIONS.get(code, []):
            if perm not in existing_perms:
                session.add(AdminRolePermission(role_id=role.id, permission_code=perm))

    # 2. Default Dev Internal Staff Accounts (Super Admin, India Region Ops, Key Accountant)
    dev_staff = [
        (
            "dev-super-admin-oid",
            "superadmin@xectec.in",
            "XecTec Super Admin",
            ["super_admin"],
            ["*"],
        ),
        ("dev-ops-in-oid", "ops-in@xectec.in", "India Region Ops", ["region_ops"], ["IN"]),
        ("dev-dealdesk-oid", "dealdesk@xectec.in", "Global Deal Desk", ["deal_desk"], ["*"]),
        (
            "dev-compliance-oid",
            "compliance@xectec.in",
            "Global Compliance Officer",
            ["compliance_officer"],
            ["*"],
        ),
        (
            "dev-finance-oid",
            "finance@xectec.in",
            "Global Key Accountant",
            ["key_accountant"],
            ["*"],
        ),
        (
            "dev-architect-oid",
            "architect@xectec.in",
            "Solutions Architect",
            ["solutions_architect"],
            ["*"],
        ),
    ]
    for oid, email, full_name, role_codes, scopes in dev_staff:
        admin = (
            await session.execute(select(AdminUser).where(AdminUser.entra_oid == oid))
        ).scalar_one_or_none()
        if admin is None:
            admin = AdminUser(
                id=new_uuid7(),
                entra_oid=oid,
                entra_tid="dev-tenant",
                email=email,
                full_name=full_name,
                is_active=True,
            )
            session.add(admin)
            await session.flush()
            for rcode in role_codes:
                session.add(AdminRoleAssignment(admin_user_id=admin.id, role_id=role_map[rcode].id))
            for cc in scopes:
                session.add(
                    AdminRegionScope(id=new_uuid7(), admin_user_id=admin.id, country_code=cc)
                )

    # 3. Plans
    plans_spec = [
        (
            "free",
            "Free Starter",
            "Self-serve individual workspace with core DMS.",
            True,
            1,
            1,
            100,
            {
                "ocr": False,
                "ai_classification": False,
                "lms": False,
                "sso_saml": False,
                "scim": False,
            },
            "Community",
            0,
        ),
        (
            "bronze",
            "Bronze Team",
            "Growing teams with OCR search and 30-day free trial.",
            True,
            10,
            1,
            300,
            {
                "ocr": True,
                "ai_classification": False,
                "lms": False,
                "sso_saml": False,
                "scim": False,
            },
            "Standard8x5",
            30,
        ),
        (
            "silver",
            "Silver Business",
            "AI classification, SSO/OIDC, and priority support.",
            True,
            7,
            5,
            1024,
            {"ocr": True, "ai_classification": True, "lms": False, "sso_saml": True, "scim": False},
            "Priority24x5",
            0,
        ),
        (
            "gold",
            "Gold Enterprise",
            "Full enterprise suite: AI, LMS, SAML 2.0, SCIM 2.0, 24x7 SLA.",
            False,
            5,
            5,
            5120,
            {"ocr": True, "ai_classification": True, "lms": True, "sso_saml": True, "scim": True},
            "EnterpriseDedicated24x7",
            0,
        ),
    ]
    plan_map: dict[str, Plan] = {}
    for (
        code,
        name,
        desc,
        self_serve,
        inc_seats,
        min_seats,
        storage,
        feats,
        sla,
        trial,
    ) in plans_spec:
        plan = (await session.execute(select(Plan).where(Plan.code == code))).scalar_one_or_none()
        if plan is None:
            plan = Plan(
                id=new_uuid7(),
                code=code,
                name=name,
                description=desc,
                is_self_serve_eligible=self_serve,
                included_seats=inc_seats,
                min_seats=min_seats,
                included_storage_gb=storage,
                default_features_jsonb=feats,
                support_sla_tier=sla,
                trial_days=trial,
                is_active=True,
            )
            session.add(plan)
            await session.flush()
        plan_map[code] = plan

    # 4. Modular Add-ons
    addons_spec = [
        (
            "storage_1tb",
            "Additional 1 TB Storage",
            "Extra encrypted DMS document storage.",
            "per_tb",
        ),
        (
            "ai_copilot_pack",
            "AI Document Copilot Pack",
            "High-volume AI classification & chat.",
            "per_seat",
        ),
        (
            "sandbox_workspace",
            "Sandbox / UAT Workspace",
            "Isolated non-prod workspace cell.",
            "flat_workspace",
        ),
    ]
    addon_map: dict[str, Addon] = {}
    for code, name, desc, unit_type in addons_spec:
        addon = (
            await session.execute(select(Addon).where(Addon.code == code))
        ).scalar_one_or_none()
        if addon is None:
            addon = Addon(
                id=new_uuid7(),
                code=code,
                name=name,
                description=desc,
                unit_type=unit_type,
                is_active=True,
            )
            session.add(addon)
            await session.flush()
        addon_map[code] = addon

    # 5. Multi-Currency Price Book (integer minor units per seat/unit per month)
    price_specs: list[tuple[str, str, str, str, int]] = [
        # Plans — USD (cents)
        ("plan", "bronze", "USD", "monthly", 2900),
        ("plan", "bronze", "USD", "annual", 2400),
        ("plan", "silver", "USD", "monthly", 6900),
        ("plan", "silver", "USD", "annual", 5500),
        ("plan", "gold", "USD", "monthly", 14900),
        ("plan", "gold", "USD", "annual", 11900),
        ("plan", "gold", "USD", "multi_year", 10900),
        # Plans — INR (paise)
        ("plan", "bronze", "INR", "monthly", 240000),
        ("plan", "bronze", "INR", "annual", 199000),
        ("plan", "silver", "INR", "annual", 450000),
        ("plan", "gold", "INR", "annual", 980000),
        # Plans — THB (satang)
        ("plan", "bronze", "THB", "annual", 85000),
        ("plan", "silver", "THB", "annual", 195000),
        ("plan", "gold", "THB", "annual", 420000),
        # Add-ons — USD / INR / THB
        ("addon", "storage_1tb", "USD", "annual", 5000),
        ("addon", "storage_1tb", "INR", "annual", 400000),
        ("addon", "storage_1tb", "THB", "annual", 175000),
        ("addon", "ai_copilot_pack", "USD", "annual", 1500),
        ("addon", "sandbox_workspace", "USD", "annual", 19900),
    ]
    for target_type, code, currency, interval, minor in price_specs:
        existing = (
            await session.execute(
                select(PriceBookEntry).where(
                    PriceBookEntry.target_type == target_type,
                    PriceBookEntry.target_code == code,
                    PriceBookEntry.currency_code == currency,
                    PriceBookEntry.billing_interval == interval,
                    PriceBookEntry.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            target_id = plan_map[code].id if target_type == "plan" else addon_map[code].id
            session.add(
                PriceBookEntry(
                    id=new_uuid7(),
                    target_type=target_type,
                    target_id=target_id,
                    target_code=code,
                    currency_code=currency,
                    billing_interval=interval,
                    unit_amount_minor=minor,
                    is_active=True,
                )
            )

    # 6. Tax Rules (basis points: 1800 = 18.00%)
    tax_specs = [
        ("IN", "GST", 1800, False),
        ("TH", "VAT", 700, False),
        ("SG", "GST", 900, False),
        ("DE", "VAT", 1900, True),
        ("US", "None", 0, False),
    ]
    for cc, name, bps, rev_charge in tax_specs:
        existing = (
            await session.execute(
                select(TaxRule).where(TaxRule.country_code == cc, TaxRule.is_active.is_(True))
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                TaxRule(
                    id=new_uuid7(),
                    country_code=cc,
                    tax_name=name,
                    rate_bps=bps,
                    b2b_reverse_charge=rev_charge,
                    is_active=True,
                )
            )

    # 7. Regional Data Plane Cells
    cell_specs = [
        (
            "in-mum-01",
            "India West (Mumbai)",
            "IN",
            "IN-DPDP",
            "in.ews.xectec.in",
            "https://dp-in.ews.xectec.in",
            "unified_dms",
        ),
        (
            "th-bkk-01",
            "Thailand Central (Bangkok)",
            "TH",
            "TH-PDPA",
            "th.ews.xectec.in",
            "https://dp-th.ews.xectec.in",
            "xt_onedrive_shim",
        ),
        (
            "sg-sin-01",
            "Singapore",
            "SG",
            "SG-PDPA",
            "sg.ews.xectec.in",
            "https://dp-sg.ews.xectec.in",
            "unified_dms",
        ),
        (
            "eu-fra-01",
            "Europe Central (Frankfurt)",
            "DE",
            "EU-GDPR",
            "eu.ews.xectec.in",
            "https://dp-eu.ews.xectec.in",
            "unified_dms",
        ),
        (
            "us-east-01",
            "US East (Virginia)",
            "US",
            "US",
            "us.ews.xectec.in",
            "https://dp-us.ews.xectec.in",
            "unified_dms",
        ),
    ]
    for code, rname, cc, zone, domain, dp_url, adapter in cell_specs:
        existing = (
            await session.execute(select(RegionCell).where(RegionCell.cell_code == code))
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                RegionCell(
                    id=new_uuid7(),
                    cell_code=code,
                    region_name=rname,
                    country_code=cc,
                    residency_zone=zone,
                    workspace_base_domain=domain,
                    dp_api_base_url=dp_url,
                    adapter_type=adapter,
                    max_workspaces=500,
                    active_workspaces=0,
                    health_status="Healthy",
                    is_accepting_new=True,
                )
            )

    # 8. Default Enterprise Approval Policies (Policy-Driven Parallel Gates)
    policy_specs = [
        (
            "policy_enterprise_kyc",
            "Enterprise KYC & Compliance Review",
            "compliance_kyc",
            {"always": True},
            "compliance_officer",
            24,
            48,
            10,
        ),
        (
            "policy_finance_discount_or_terms",
            "Finance Credit, Discount (>15%) & Net Terms Gate",
            "finance_credit",
            {
                "any": [
                    {"discount_bps_gt": 1500},
                    {"payment_terms_in": ["net_15", "net_30", "net_60", "waived"]},
                    {"total_minor_gte": 2_500_000},
                ]
            },
            "key_accountant",
            24,
            48,
            20,
        ),
        (
            "policy_tech_dedicated_or_large",
            "Solutions Architect Technical & Cell Readiness Gate",
            "tech_readiness",
            {
                "any": [
                    {"deployment_model_in": ["dedicated_cloud", "on_premises"]},
                    {"seats_gte": 50},
                ]
            },
            "solutions_architect",
            24,
            48,
            30,
        ),
    ]
    for code, name, gate_type, cond, role_code, warn_h, esc_h, prio in policy_specs:
        existing_pol = (
            await session.execute(select(ApprovalPolicy).where(ApprovalPolicy.code == code))
        ).scalar_one_or_none()
        if existing_pol is None:
            session.add(
                ApprovalPolicy(
                    id=new_uuid7(),
                    code=code,
                    name=name,
                    gate_type=gate_type,
                    condition_jsonb=cond,
                    required_role_code=role_code,
                    sla_warn_hours=warn_h,
                    sla_escalate_hours=esc_h,
                    escalate_to_role_code="super_admin",
                    priority=prio,
                    is_active=True,
                )
            )

    # 9. Seed Verified EWS Knowledge Base for Portal Hybrid-RAG Chatbot
    kb_docs = [
        KbDocumentIngestRequest(
            slug="ews-product-overview",
            domain="product",
            locale="en",
            title="XecTec EWS Platform Overview",
            body=(
                "XecTec Enterprise Workspace Suite (EWS) is a multi-region Document Management "
                "System offering OCR full-text search, AI document classification, Document Chat, "
                "LMS connectors, and residency-pinned workspaces in India (DPDP), Thailand (PDPA), "
                "Singapore (PDPA), Europe (GDPR), and the US.\n\n"
                "Self-serve teams can launch a Free or Bronze workspace instantly via /signup, "
                "while Enterprise organizations can request custom Gold/Dedicated quotes with "
                "Purchase Orders, Net-30/60 terms, SAML 2.0 SSO, and SCIM 2.0 directory sync."
            ),
        ),
        KbDocumentIngestRequest(
            slug="ews-security-residency",
            domain="faq",
            locale="en",
            title="Security, SSO, SCIM & Data Residency",
            body=(
                "Every EWS workspace is permanently pinned to its chosen legal residency zone "
                "(IN-DPDP, TH-PDPA, EU-GDPR, SG-PDPA, or US). Workspaces verify entitlements "
                "offline via Ed25519 capability tokens so active users never depend synchronously "
                "on Control Plane uptime.\n\n"
                "Enterprise plans support Microsoft Entra ID, Google Workspace, and Okta SAML 2.0 "
                "SSO alongside real-time SCIM 2.0 automated user provisioning and deprovisioning."
            ),
        ),
    ]
    for doc_req in kb_docs:
        await AiPlatformService.ingest_kb_document(session, doc_req)

    await session.commit()


async def main() -> None:
    manager = get_db_manager()
    async with manager.session_factory() as session:
        await seed_all(session)
    await manager.dispose()
    print("Seeded EWS Control Plane enterprise defaults successfully.")


if __name__ == "__main__":
    asyncio.run(main())
