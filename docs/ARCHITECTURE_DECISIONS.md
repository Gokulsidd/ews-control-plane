# Architecture Decision Records (ADRs) — `ews-control-plane`

Every significant architectural decision is recorded here with its **Context**, **Decision**, **Alternatives Rejected**, and **Consequences**.

---

## ADR-001: Python 3.12 Modular Monolith + PostgreSQL 16 (Cloud SaaS)
- **Status**: Accepted (2026-12-23)
- **Context**: Team prefers Python over .NET 8 and plans deep AI integration (Portal RAG Chatbot + Enterprise Ops Copilot). Target production deployment is cloud containers (Docker/Kubernetes).
- **Decision**: Build a **Python 3.12 Modular Monolith** using FastAPI (async), SQLAlchemy 2.0 (async / `asyncpg`), Alembic, and Pydantic v2, backed by **PostgreSQL 16** (`pgvector`, `pg_trgm`, `citext`), **Redis 7**, and **S3-compatible Object Storage**.
- **Alternatives Rejected**: .NET 8 (lower team familiarity), Day-1 Microservices (high operational overhead for a lean team), Django (less native async/OpenAPI/AI ergonomics than FastAPI).
- **Consequences**: Fast delivery with full ACID transactions and clean bounded contexts that can be extracted later if any module scales independently.

## ADR-002: Clean-Slate Enterprise Domain Model (Discard Legacy Monolithic Registration)
- **Status**: Accepted (2026-12-23)
- **Context**: The legacy prototype combined signup lead, organization legal profile, tax ID, billing, plan, workspace URL, and approval state in a single `Registration` record.
- **Decision**: Decompose into first-principles enterprise aggregates: `Organization`, `OrgDomain`, `Workspace`, `RegionCell`, `Deal`, `Quote (versioned)`, `ApprovalGate`, `Subscription`, `EntitlementSnapshot`, and `Invoice/Payment`.
- **Consequences**: Cleanly supports multi-workspace organizations, multi-version quote negotiations, add-ons, renewals, and compliance audits.

## ADR-003: Dual-Motion Commercial Workflow (PLG Self-Serve + Enterprise Quote-to-Cash)
- **Status**: Accepted (2026-12-23)
- **Context**: EWS serves both B2C/SMB self-serve users and high-touch Enterprise B2B customers.
- **Decision**: Support **PLG Self-Serve** (instant workspace + Free or Stripe Checkout in seconds) alongside **Enterprise SLG Quote-to-Cash** (Deal → AI KYC → Versioned CPQ Quote → Parallel Approvals → Buyer Acceptance/PO → Settlement → Provisioning).
- **Consequences**: Zero friction for self-serve users while preserving enterprise discount governance, POs, and Net-30/60 billing.

## ADR-004: Subscription & Entitlement-First Control Plane (Ed25519 Capability Tokens)
- **Status**: Accepted (2026-12-23)
- **Context**: Manual license-key minting and copy-pasting breaks down for seat upgrades, add-ons, and read-only grace periods.
- **Decision**: Make **Subscriptions + Add-ons** the source of truth computing versioned **Entitlement Snapshots** signed with **Ed25519** (verified locally by DMS Workspaces via `/.well-known/ews-entitlement-jwks.json`). Emit offline **License Artifacts** only for On-Premises or legacy `XT.OneDriveServices` compatibility.
- **Consequences**: Eliminates Control Plane as a runtime Single Point of Failure (SPOF) for active DMS users.

## ADR-005: Temporal Durable Workflows + Policy-Driven Parallel Approval Gates
- **Status**: Accepted (2026-12-23)
- **Context**: Enterprise deals span days/weeks, require parallel Compliance/Finance/Tech gates with SLA escalation timers, and need compensating rollbacks on provisioning failures.
- **Decision**: Orchestrate long-running flows with **Temporal (Python SDK)** driven by configurable Postgres `approval_policies` (24h warning / 48h escalation timers) and **Provisioning Sagas**.
- **Consequences**: Crash-proof execution and deterministic time-skipping tests; introduces Temporal server in Phase 2 (`--profile workflows`).

## ADR-006: Control Plane / Data Plane Split + NATS JetStream + Residency Pinning
- **Status**: Accepted (2026-12-23)
- **Context**: Multi-region data residency laws (`IN-DPDP`, `TH-PDPA`, `EU-GDPR`) and legacy `XT.OneDriveServices` coupling.
- **Decision**: Establish a residency-pinned `RegionCell` registry, a standard idempotent Data Plane Provisioning API (plus an `XtOneDriveAdapter` shim for existing nodes), and **Transactional Outbox → NATS JetStream** (CloudEvents v1.0) for live entitlement/user sync.
- **Consequences**: Frontends never call `XT.OneDriveServices` directly; migrating a cell from legacy XT to unified DMS is a config swap.

## ADR-007: Federated Multi-IdP SSO, SCIM 2.0 & Hard Maker-Checker RBAC/ABAC
- **Status**: Accepted (2026-12-23)
- **Context**: Enterprise buyers expect Entra ID/Google/Okta SSO + SCIM automated user lifecycle; finance requires fraud-proof reconciliation controls.
- **Decision**: Support OIDC/SAML 2.0 + DNS TXT/Entra Domain Verification + JIT + SCIM 2.0 (with `SELECT ... FOR UPDATE` seat locking). Internal Ops uses Corporate Entra ID + 6 RBAC roles + country ABAC scoping + DB-enforced Maker-Checker constraints.
- **Consequences**: Prevents shadow IT, enforces seat limits without race conditions, and blocks internal payment-verification conflicts at the database level.

## ADR-008: Hybrid Billing Engine (Stripe Billing PLG + Enterprise Postgres AR Ledger)
- **Status**: Accepted (2026-12-23)
- **Context**: Needs automated card subscriptions for PLG plus custom POs, wire transfers, credit notes, multi-currency (USD/INR/THB), and GST/VAT for Enterprise.
- **Decision**: Use **Stripe Billing** for PLG self-serve (plus Razorpay option for INR) and a custom PostgreSQL Enterprise AR Ledger (Invoices, Payments, S3 Receipts, Credit Notes, unique `transaction_ref`, ERP export hooks) behind one unified billing facade.
- **Consequences**: Best-in-class card automation without forcing enterprise PO/wire flows into rigid gateway constraints.

## ADR-009: Compliance-Ready Governance & Provider-Agnostic AI Platform
- **Status**: Accepted (2026-12-23)
- **Context**: Regulated enterprise buyers (SOC 2 / ISO 27001 / PDPA / DPDP / GDPR) plus AI Portal Chatbot & Admin Copilot.
- **Decision**: Implement hash-chained `audit_logs`, DSAR export/erasure workflow, mandatory pre-LLM PII scrubbing, token budgets, and PostgreSQL Hybrid RAG (`pgvector` HNSW + `tsvector` RRF) behind a provider-agnostic AI Gateway (Azure OpenAI / OpenAI / Gemini).
- **Consequences**: Audit-ready from Phase 1; zero separate vector database to operate; zero LLM vendor lock-in.

## ADR-010: Clean 2-Repo / 3-Surface Frontend Redesign Driven by OpenAPI
- **Status**: Accepted (2026-12-23)
- **Context**: Existing `EWS_Portal` and `ews-registration-admin` have strong Next.js 16 + Radix UI foundations but legacy prototype workflows and 12 audit defects.
- **Decision**: Clear legacy modules cleanly as we reach Phases 2–4 and rebuild around 3 enterprise surfaces: `EWS_Portal` (Public Funnel + Customer Console `/console`) and `ews-registration-admin` (Internal Enterprise Ops Console), driven directly by FastAPI `docs/openapi.json`.
- **Consequences**: Zero contract drift or legacy conflicts; preserves UI polish and design tokens.

## ADR-011: Phase 1 Repository-Native Documentation & Dual-Dialect Testability
- **Status**: Accepted (2026-12-23)
- **Context**: Owner requested all project memory, personal docs, ADRs, and tech guides live inside the repository and stay updated continuously; local dev also benefits from fast unit/API tests even when Docker is stopped.
- **Decision**: Store all living docs under `ews-control-plane/docs/` enforced by `AGENTS.md`. Author PostgreSQL-first Alembic migrations (`citext`, `pg_trgm`, `vector`, partial unique indexes) while keeping SQLAlchemy column variants compatible with `aiosqlite` for instant sub-second unit/API test runs alongside PostgreSQL `testcontainers` integration tests.
- **Consequences**: Zero reliance on ephemeral chat memory; fast developer feedback loop plus full PostgreSQL production parity.

## ADR-012: Unified Cross-Application Naming Convention
- **Status**: Implemented (2026-12-23) — see [NAMING_CONVENTIONS.md](./NAMING_CONVENTIONS.md)
- **Context**: Legacy frontend repos used inconsistent names (`EWS_Portal` Pascal/Snake, `ews-registration-admin` kebab-case) and mixed terminology (`Company` vs `Tenant` vs `Registration`, `Basic` vs `Bronze`).
- **Decision**: Standardize all new code and planned repo/module renames on lowercase `kebab-case` (`ews-control-plane`, `ews-portal`, `ews-ops-console`), canonical DDD domain vocabulary (`Organization`, `Workspace`, `Deal`, `Quote`, `Subscription`, `EntitlementSnapshot`, `RegionCell`), `camelCase` JSON with `*Utc` and `*Minor` suffixes, and OpenAPI-driven contracts.
- **Consequences**: Eliminates adapter translation drift across backend and frontends; existing folder renames (`EWS_Portal`, `ews-registration-admin`) are scheduled safely in backlog while all newly created modules adopt the convention immediately.
