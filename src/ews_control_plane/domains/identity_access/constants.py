"""Canonical Enterprise Ops roles and granular RBAC permission matrix."""

from __future__ import annotations

ROLE_DESCRIPTIONS: dict[str, tuple[str, str]] = {
    "region_ops": (
        "Region Operations",
        "Country-scoped sales/onboarding ops: KYC calls, deal intake, domain checks, bank refs.",
    ),
    "deal_desk": (
        "Deal Desk",
        "Constructs versioned CPQ quotes, discounts, and commercial terms.",
    ),
    "compliance_officer": (
        "Compliance Officer",
        "Reviews KYC, sanctions, residency, and legal approval gates.",
    ),
    "key_accountant": (
        "Key Accountant",
        "Global finance checker: reconciles wire/PO payments, credit notes & B2B licenses.",
    ),
    "solutions_architect": (
        "Solutions Architect",
        "Approves technical Entra/SSO readiness, regional cell selection & dedicated deploys.",
    ),
    "super_admin": (
        "Super Admin",
        "Full global authority: staff/RBAC management, policies, waivers, and saga overrides.",
    ),
}

DEFAULT_ROLE_PERMISSIONS: dict[str, list[str]] = {
    "region_ops": [
        "orgs:read",
        "orgs:write",
        "deals:read",
        "deals:write",
        "payments:submit_manual",
        "catalog:read",
        "audit:read",
    ],
    "deal_desk": [
        "orgs:read",
        "deals:read",
        "deals:write",
        "quotes:create",
        "quotes:submit",
        "catalog:read",
    ],
    "compliance_officer": [
        "orgs:read",
        "deals:read",
        "approvals:decide_compliance",
        "audit:read",
        "audit:verify",
    ],
    "key_accountant": [
        "orgs:read",
        "deals:read",
        "approvals:decide_finance",
        "payments:read",
        "payments:verify_manual",
        "invoices:manage",
        "credit_notes:issue",
        "licenses:issue",
        "catalog:read",
        "audit:read",
    ],
    "solutions_architect": [
        "orgs:read",
        "deals:read",
        "approvals:decide_tech",
        "region_cells:read",
        "region_cells:manage",
        "workspaces:read",
    ],
    "super_admin": [
        "orgs:read",
        "orgs:write",
        "deals:read",
        "deals:write",
        "quotes:create",
        "quotes:submit",
        "approvals:decide_compliance",
        "approvals:decide_finance",
        "approvals:decide_tech",
        "approvals:override",
        "payments:read",
        "payments:submit_manual",
        "payments:verify_manual",
        "invoices:manage",
        "credit_notes:issue",
        "licenses:issue",
        "licenses:revoke",
        "catalog:read",
        "catalog:manage",
        "region_cells:read",
        "region_cells:manage",
        "workspaces:read",
        "workspaces:override",
        "policies:manage",
        "staff:read",
        "staff:manage",
        "audit:read",
        "audit:verify",
    ],
}
