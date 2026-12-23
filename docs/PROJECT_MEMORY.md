# Project Memory — `ews-control-plane`

> **Living Memory Rule**: Always read this file at the start of a work session and update it at the end of every milestone.

---

## 1. Current Status

- **Project Name**: `ews-control-plane` (Python package: `ews_control_plane`)
- **Workspace Root**: `c:\Users\GOKUL\Desktop\registration\`
  - `ews-control-plane/` — Clean-slate Python 3.12 Enterprise SaaS Control Plane (Active)
  - `EWS_Portal/` — Next.js 16 Public Funnel + future Authenticated Customer Console (`/console`)
  - `ews-registration-admin/` — Next.js 16 Internal Enterprise Ops & Revenue Console (to be rebuilt cleanly against OpenAPI in Phases 2–4)
- **Active Phase**: **ALL 6 PHASES COMPLETE — Enterprise SaaS Control Plane v0.1 Ready for Staging/Production Cutover**
- **Current Build Progress**: All 6 phases verified green (`19/19 pytest passed`, `0 ruff errors`, `71 OpenAPI 3.1 paths` exported, `EWS_Portal` `/signup`+`/console`+Floating AI Chatbot, and full `ews-registration-admin` `/ops/{deals,approvals,finance,fleet,settings}` Enterprise Ops Console).

---

## 2. Project Timeline & Major Milestones

| Date | Milestone | Notes |
| :--- | :--- | :--- |
| 2026-12-23 | Legacy Frontend Audit | Audited `EWS_Portal` & `ews-registration-admin`. Identified 3 fragmented legacy APIs and 12 concrete bugs/mismatches. |
| 2026-12-23 | Enterprise Architecture Pivot | Decided to discard the legacy monolithic registration prototype and design a clean-slate Enterprise SaaS Control Plane (Dual-Motion PLG + Enterprise Quote-to-Cash, Subscription & Entitlement-First, Temporal Durable Workflows, NATS JetStream, Multi-Workspace Orgs + Customer Console). |
| 2026-12-23 | Living Docs & Repo Structure | Established `ews-control-plane/docs/` (`PROJECT_MEMORY.md`, `PERSONAL_NOTES.md`, `ARCHITECTURE_DECISIONS.md`, `TECH_STACK_GUIDE.md`, `ARCHITECTURE_BLUEPRINT.md`) and `AGENTS.md`. |
| 2026-12-23 | Phase 1 Complete & Verified | Built Python 3.12 Modular Monolith (`core/`, `audit_governance`, `organizations`, `identity_access`, `catalog_cpq`), Docker Compose, Alembic `0001`, Enterprise Seeder, OpenAPI 3.1 export (24 paths), and automated verification suite (7/7 tests passing, 0 ruff errors). |
| 2026-12-23 | Backlog Complete (`ADR-012` & Frontend Cleanup) | Authored `docs/NAMING_CONVENTIONS.md`, standardized package names (`ews-portal`, `ews-ops-console`) & fast `build:check` scripts, synced OpenAPI 3.1 contract snapshots (`src/contracts/control-plane-openapi.json`) via `scripts/sync_frontend_contracts.py`, fixed silent `FieldErrorText` prop bugs (`billing-card.jsx`, `reject-dialog.jsx`), fixed sidebar badge count drift (`admin-shell.jsx`), updated `WORKSPACE_EXCLUDED_ROUTES`, added `/ops` root redirect, and removed 5 verified dead legacy files across both frontends. |
| 2026-12-23 | Phase 2 Complete & Verified | Built `events_outbox` (NATS JetStream + Outbox Relay), `workspaces_fleet` (residency pinning, seat locks, `UnifiedDmsAdapter`/`XtOneDriveAdapter`/`MockDataPlaneAdapter`), `subscriptions_entitlements` (Ed25519 Capability JWTs, offline License Artifacts, DMS `tenant-resolve`), `onboarding_workflows` (PLG signup, 6-step Provisioning Saga with reverse-order compensations, Temporal worker, HMAC-verified Stripe webhooks), Alembic `0002`, and fresh conflict-free `EWS_Portal` `/signup` + `/console` modules (`10/10 pytest`, `0 ruff errors`, `35 OpenAPI paths`). |
| 2026-12-23 | Git Separation & Branching | Checkpointed pre-existing frontend changes on `dev` (`ews-registration-admin`, pushed to `Gokulsidd/EWSRegistrationAdmin.git`) and `main` (`EWS_Portal`), cut feature branches (`feat/enterprise-control-plane-ops`, `feat/enterprise-control-plane-portal`), and initialized `ews-control-plane` Git repo on `main`. |
| 2026-12-23 | Phase 4 Complete & Verified | Built `billing_finance` (Enterprise AR Invoices, DB-enforced Maker-Checker manual wire/PO reconciliation, unique active `transaction_ref`, S3/MinIO presigned receipt vault `core/storage.py`, Short-Payments, Credit Notes, ERP batch export, auto-provisioning on settlement), `SubscriptionLifecycleService` (stacked renewals, `GraceReadOnly` Ed25519 push, `Suspended` dunning sweep), Alembic `0004`, Ops `/ops/finance`, and Customer `/console` Invoices tab (`15/15 pytest`, `0 ruff errors`, `60 OpenAPI paths`). |
| 2026-12-23 | Phases 5 & 6 Complete & Verified | Built RFC 7644 SCIM 2.0 directory sync (`/scim/v2/Users` with row-locked seats & instant offboarding), `ai_platform` (pre-LLM PII scrubber, provider-agnostic AI Gateway, Hybrid-RAG RRF Portal Chatbot with live catalog grounding, Sales escalation, CSAT feedback & HITL Enterprise Ops Deal/KYC Copilot), GDPR/DPDP/PDPA DSAR export/erasure (`audit_governance/dsar.py`), Alembic `0005`, K8s production manifests (`deploy/k8s/control-plane.yaml`), `docs/PRODUCTION_RUNBOOK.md`, `EWS_Portal` Floating AI Chatbot + SCIM token UI, and `ews-registration-admin` AI Deal Copilot + `/ops/fleet` + `/ops/settings` (`19/19 pytest`, `0 ruff errors`, `71 OpenAPI paths`). |

---

## 3. Frontend Redesign Note (Approved Strategy)
- The owner approved **clearing legacy prototype modules** inside `EWS_Portal` and `ews-registration-admin` and creating fresh, conflict-free modules driven directly by our FastAPI `docs/openapi.json` contract.
- **Execution timing**: Keep Phase 1 focused on delivering a rock-solid, verified Backend Core + `docs/openapi.json`; begin clean frontend module replacement starting in **Phase 2** (`EWS_Portal` `/signup` + `/console`) and **Phase 3** (`ews-registration-admin` Enterprise Ops Console).

---

## 4. Schema & Migration Changelog

| Migration | Date | Summary |
| :--- | :--- | :--- |
| `0001_phase1_core_foundation` | 2026-12-23 | PostgreSQL extensions (`citext`, `pg_trgm`, `vector`), `audit_logs` (hash-chained), `idempotency_records`, `organizations`, `org_domains`, `users`, `user_external_identities`, `org_identity_providers`, `admin_users`, `admin_roles`, `admin_role_permissions`, `admin_role_assignments`, `admin_region_scopes`, `plans`, `addons`, `price_book_entries`, `tax_rules`, `region_cells`. |
| `0002_phase2_plg_workspaces` | 2026-12-23 | `workspaces`, `workspace_memberships` (partial unique active membership), `provisioning_step_logs`, `subscriptions`, `subscription_items`, `entitlement_snapshots` (versioned Ed25519 tokens), `license_artifacts` (on-prem/legacy XT), `outbox_events` (NATS JetStream), `webhook_events` (deduped Stripe/Razorpay). |
| `0003_phase3_cpq_approvals` | 2026-12-23 | `deals`, `deal_activities` (persisted/editable KYC & commercial log), `quotes` (versioned CPQ quotes with PO & terms), `quote_line_items`, `approval_policies` (JSON rule conditions & SLA hours), `approval_gates` (parallel role-scoped gates with SLA deadlines). |
| `0004_phase4_finance_ar` | 2026-12-23 | `invoices`, `invoice_line_items`, `payments` (DB `CHECK` Maker-Checker constraint + partial unique index on active `transaction_ref`), `payment_attachments` (S3 receipt vault), `credit_notes`. |
| `0005_phase5_6_scim_ai_dsar` | 2026-12-23 | `scim_directories`, `dsar_requests`, `ai_kb_documents`, `ai_kb_chunks` (with generated PostgreSQL `tsv` GIN index), `ai_conversations`, `ai_messages`, `ai_escalations`, `ai_risk_assessments`. |

---

## 5. Known Gotchas & Engineering Notes

- **Windows local Python**: Machine has Python `3.13.17`, Docker `29.9.3`, Git `2.46`. `uv` is not installed globally, so we use standard `python -m venv .venv` + `pip` cleanly.
- **Dual-DB Test Strategy**: Production runs **PostgreSQL 16 (`pgvector`, `pg_trgm`, `citext`)** via `asyncpg`. Our SQLAlchemy models use PostgreSQL-native types where appropriate with clean dialect adaptation (`JSONB`/`JSON`, `UUID`, `CITEXT`/`String`) so fast unit/API tests can also run locally on `aiosqlite` without requiring Docker to be booted, while `testcontainers` runs full PostgreSQL integration tests in Docker/CI.
- **Audit Hash Timestamp Normalization**: SQLite strips `tzinfo` on `DateTime(timezone=True)` readback, whereas PostgreSQL preserves UTC. `AuditService._compute_entry_hash` explicitly normalizes `created_utc` to UTC before hashing so chain verification is 100% identical across PostgreSQL and SQLite test runs.
- **UTC Readback Helper (`ensure_utc`)**: Added `ews_control_plane.core.db.ensure_utc()` to normalize naive SQLite test timestamps consistently across entitlement TTL math and audit hash verification.
- **Money Safety**: All monetary columns end in `_minor` and use integer `BIGINT` minor units (cents/paise/satang). Tax rates use basis points (`rate_bps`: `1800` = `18.00%`).

---

## 6. Completed Backlog — Cross-Application Naming Convention Standardization (`ADR-012`)
- **Status**: **Completed (2026-12-23)** — Canonical specification documented in [NAMING_CONVENTIONS.md](./NAMING_CONVENTIONS.md).
- **Implemented Across All 3 Repos**:
  - Standardized package names (`ews-control-plane`, `ews-portal`, `ews-ops-console`), `build:check` scripts, `ews_cp_*` session keys, and `NEXT_PUBLIC_CONTROL_PLANE_API_URL` env var.
  - Added automated OpenAPI 3.1 contract sync (`scripts/sync_frontend_contracts.py` → `src/contracts/control-plane-openapi.json` in both frontends).
  - Removed 5 dead legacy frontend components (`AccountTypeStep`, `PlanStep`, `PlanSummary`, `RegistrationSuccess`, `post-approval-action-bar`) and resolved the audit defects (`FieldErrorText` `message` props, sidebar badge stage filter, `WORKSPACE_EXCLUDED_ROUTES`, `/ops` redirect).

## 7. Roadmap & Next Steps

- [x] Architecture discovery & clean-slate enterprise blueprint
- [x] Living documentation suite inside `ews-control-plane/docs/`
- [x] **Phase 1**: Core foundation, Identity/RBAC, Orgs & Domain Verification, Catalog/Tax Engine, Hash-Chained Audit, Alembic `0001`, Seed, OpenAPI export (`docs/openapi.json`), Tests (`7/7` green)
- [x] **Phase 2**: PLG Self-Serve Motion, Temporal `WorkspaceProvisioningSaga` (with reverse-order rollback), Stripe Billing & HMAC webhooks, Outbox → NATS JetStream relay, Ed25519 Capability Tokens & DMS `tenant-resolve`, Alembic `0002`, and fresh `EWS_Portal` `/signup` + `/console` (`10/10` tests green)
- [x] **Phase 3**: Enterprise Quote-to-Cash (CPQ), Versioned Quotes, Policy-Driven Parallel Approval Gates + SLA Escalation Sweep, Temporal `EnterpriseQ2CWorkflow`, Alembic `0003`, `EWS_Portal` Quotes & POs tab, and fresh Ops Console (`/ops/deals`, `/ops/approvals`) (`13/13` tests green)
- [x] **Phase 4**: Enterprise Finance AR Ledger, DB-enforced Maker-Checker Payment Reconciliation, S3 Receipt Vault, Short-Payments & Credit Notes, ERP Export, Subscription Renewal/Grace-Period Dunning, Alembic `0004`, `/ops/finance` & `/console` Invoices (`15/15` tests green)
- [x] **Phase 5**: SCIM 2.0 (`/scim/v2/Users`), Shared AI Gateway + Pre-LLM PII Scrubber, Hybrid-RAG (RRF) Portal Chatbot + Live Pricing Grounding + Escalation, HITL Enterprise Ops Copilot, `EWS_Portal` Floating AI Chatbot & SCIM UI
- [x] **Phase 6**: DSAR Export & Cascading Erasure, Ops `/ops/fleet` & `/ops/settings` (Staff RBAC, Approval Policies, Audit Hash-Chain Verify), Kubernetes Production Manifests (`deploy/k8s/control-plane.yaml`), `docs/PRODUCTION_RUNBOOK.md` (`19/19` tests green, `71` OpenAPI paths)
