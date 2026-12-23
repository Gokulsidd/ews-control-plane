# XecTec EWS — Enterprise Control Plane Architecture Blueprint

> Canonical in-repo reference for the clean-slate Enterprise SaaS Control Plane architecture.

## 1. Architectural Pillars

1. **Control Plane / Data Plane Split**: `ews-control-plane` owns Organizations, Identity/RBAC, CPQ Quotes, Approvals, Subscriptions, Entitlements, Billing, Provisioning Sagas, and AI. Regional DMS Data Plane cells (`IN-DPDP`, `TH-PDPA`, `EU-GDPR`, `SG-PDPA`, `US`) enforce entitlements locally via **Ed25519 Capability Tokens** (zero SPOF).
2. **Dual-Motion Commercial Engine**:
   - **PLG Self-Serve**: Instant signup → Workspace + Free/Stripe Checkout → Active in seconds.
   - **Enterprise Quote-to-Cash (SLG)**: Deal Intake → AI KYC Risk Scan → Versioned CPQ Quote → Policy-Driven Parallel Approval Gates (`Compliance` || `Finance` || `Tech`) with 24h/48h SLA Timers → Customer `/console` E-Accept & PO Upload → Settlement (Maker-Checker) → Provisioning Saga.
3. **Subscription & Entitlement-First**: Subscriptions + Add-ons compute versioned `EntitlementSnapshot`s streamed via **Transactional Outbox → NATS JetStream**; offline Ed25519 `LicenseArtifact`s are derived only for On-Premises or legacy `XT.OneDriveServices` compatibility.
4. **12 Bounded Contexts (Modular Monolith)**:
   - *Phase 1*: `audit_governance`, `organizations`, `identity_access`, `catalog_cpq`
   - *Phase 2*: `workspaces_fleet`, `subscriptions_entitlements`, `events_outbox`, `onboarding_workflows` (PLG + Provisioning Saga), `notifications`
   - *Phase 3*: `catalog_cpq` (Deals + Versioned Quotes), `approvals_compliance` (Policy Engine + Parallel Gates), `onboarding_workflows` (`EnterpriseQ2CWorkflow`)
   - *Phase 4*: `billing_finance` (Enterprise AR, Maker-Checker Payments, S3 Receipts, Credit Notes, ERP Export), `onboarding_workflows` (`SubscriptionLifecycleWorkflow`)
   - *Phase 5*: `identity_access` (SAML 2.0 + SCIM 2.0), `ai_platform` (AI Gateway, PII Scrubber, Hybrid-RAG Portal Chatbot, Ops Deal/KYC Copilot)
   - *Phase 6*: `audit_governance` (DSAR Export/Erasure), Fleet Ops, OTel Dashboards, Load Testing & Production Cutover

## 2. Frontend Redesign Alignment (2 Repos, 3 Surfaces)
- **`EWS_Portal`**: Surface 1 (Public Funnel, Pricing Calculator, PLG Signup, Enterprise Intake, AI Chatbot) + Surface 2 (Authenticated Customer Console `/console`: Workspaces, Quotes, Billing/POs, Domains/SSO/SCIM/Members).
- **`ews-registration-admin`**: Surface 3 (Internal Enterprise Ops & Revenue Console: `/deals`, `/approvals`, `/organizations`, `/fleet`, `/finance`, `/settings`), consuming solely our Control Plane OpenAPI 3.1 contract with zero direct browser calls to `XT.OneDriveServices`.

## 3. 6-Phase Vertical-Slice Roadmap
- **Phase 1**: Core Control Plane Foundation, Identity/RBAC, Organizations & Domain Verification, Catalog/Multi-Currency Tax Engine, Hash-Chained Audit Ledger, Alembic `0001`, Seed, OpenAPI Export, Tests.
- **Phase 2**: PLG Self-Serve Motion, Temporal `PLGOnboardingWorkflow` + `WorkspaceProvisioningSaga` (with compensations), Stripe Billing, Outbox → NATS JetStream, Ed25519 Capability Tokens, `EWS_Portal` fresh `/signup` & `/console`.
- **Phase 3**: Enterprise CPQ Quotes, Policy-Driven Parallel Approval Gates, Temporal `EnterpriseQ2CWorkflow` + SLA Timers, `ews-registration-admin` fresh `/deals` & `/approvals`.
- **Phase 4**: Enterprise Finance AR Ledger, Maker-Checker Reconciliation, S3 Receipts, Credit Notes, Subscription Dunning/Grace-Period Workflow, On-Prem License Artifacts.
- **Phase 5**: Enterprise SAML 2.0 / SCIM 2.0, AI Gateway + PII Redaction, `pgvector` Hybrid-RAG Portal Chatbot & Ops Copilot.
- **Phase 6**: DSAR Governance Workflow, Fleet Ops, OTel Dashboards, Security/Load Hardening & Cutover.
