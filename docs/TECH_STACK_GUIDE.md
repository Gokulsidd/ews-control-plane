# Tech Stack & Enterprise Concepts Guide — `ews-control-plane`

> **Living Guide**: Every technology, library, and architecture pattern we use is explained here in plain English: **What it is**, **How it helps XecTec EWS**, and **Where it lives in our codebase**.

---

## 1. Core Python & Web Layer

### FastAPI + Uvicorn
- **What it is**: Modern, async-first Python web framework built on Starlette & Pydantic.
- **How it helps EWS**: Handles high-concurrency async I/O (DB + Redis + external DMS/Stripe/LLM calls), streams AI chatbot responses (SSE), and auto-generates our **OpenAPI 3.1** spec (`docs/openapi.json`) so our Next.js frontends never guess API shapes.
- **Where it lives**: `src/ews_control_plane/main.py`, `src/ews_control_plane/domains/*/router.py`.

### Pydantic v2 & `pydantic-settings`
- **What it is**: High-speed (Rust-core) runtime data validation, serialization, and environment config loader.
- **How it helps EWS**: Rejects malformed requests at the edge, converts Python `snake_case` cleanly to frontend `camelCase` JSON, and validates `.env` secrets on startup so misconfigurations fail fast.
- **Where it lives**: `src/ews_control_plane/core/config.py`, `src/ews_control_plane/domains/*/schemas.py`.

### RFC 9457 `ProblemDetails`
- **What it is**: The international HTTP standard JSON format for API error responses (`type`, `title`, `status`, `detail`, `code`, `traceId`, `errors`).
- **How it helps EWS**: Every error (validation, RBAC forbidden, stale version conflict, duplicate transaction ref) has one predictable structure that both `EWS_Portal` and `ews-registration-admin` handle uniformly.
- **Where it lives**: `src/ews_control_plane/core/errors.py`.

---

## 2. Database & Data Integrity Layer

### PostgreSQL 16 (`pgvector`, `pg_trgm`, `citext`)
- **What it is**: The world's most advanced open-source relational database, extended with semantic vector search (`pgvector`), fuzzy text matching (`pg_trgm`), and case-insensitive text (`citext`).
- **How it helps EWS**: One rock-solid ACID database handles our financial ledgers, seat locks, case-insensitive emails, fuzzy duplicate org detection, *and* Hybrid-RAG AI chatbot search without needing a separate vector database.
- **Where it lives**: `deploy/docker/docker-compose.yml`, `migrations/`.

### SQLAlchemy 2.0 (Async) + `asyncpg` + Alembic
- **What it is**: Python's industry-standard async ORM, fastest PostgreSQL binary async driver (`asyncpg`), and versioned schema migration tool (`Alembic`).
- **How it helps EWS**: Gives full SQL control (`SELECT ... FOR UPDATE`, partial unique indexes, optimistic locking) with safe, repeatable, zero-downtime database migrations.
- **Where it lives**: `src/ews_control_plane/core/db.py`, `migrations/`.

### UUIDv7, Minor Units (`BIGINT`), Basis Points (`bps`) & Optimistic Locking
- **UUIDv7 (`core/ids.py`)**: Time-ordered UUIDs — keeps PostgreSQL B-tree indexes fast while hiding customer counts.
- **Minor Units (`BIGINT`)**: Storing `USD 29.00` as `2900` cents eliminates floating-point rounding bugs in quotes, taxes, and invoices.
- **Basis Points (`rate_bps`)**: `1800` = `18.00%` GST, `700` = `7.00%` VAT — exact integer tax/discount math.
- **Optimistic Locking (`version` column)**: Blocks silent lost updates when two admins edit the same record simultaneously (`409 Conflict`).

### Hash-Chained Immutable Audit Ledger
- **What it is**: Each row in `audit_logs` stores `entry_hash = SHA-256(prev_hash || canonical_payload)`.
- **How it helps EWS**: Creates a tamper-evident compliance trail for SOC 2 / ISO 27001 — if anyone alters a past approval or payment record directly in SQL, `AuditService.verify_chain()` catches it immediately.
- **Where it lives**: `src/ews_control_plane/domains/audit_governance/`.

---

## 3. Security, Identity & Access Layer

### Microsoft Entra ID (OIDC/JWKS) + RBAC + Region ABAC
- **What it is**: Corporate Single Sign-On using signed RS256 JWTs verified against Entra's public JWKS keys, paired with Role-Based Access Control (RBAC) and Attribute-Based Access Control (country/region scopes).
- **How it helps EWS**: Internal XecTec staff sign in with corporate accounts; a `region_ops` admin assigned to `["IN"]` is automatically blocked at the backend from reading or editing `TH` deals/orgs, while `key_accountant` and `super_admin` have explicit Maker-Checker boundaries.
- **Where it lives**: `src/ews_control_plane/core/security.py`, `src/ews_control_plane/domains/identity_access/`.

### Ed25519 Capability Tokens & JWKS (`/.well-known/ews-entitlement-jwks.json`)
- **What it is**: Fast modern elliptic-curve cryptographic signatures over entitlement JSON payloads, with the public key published at a standard discovery URL.
- **How it helps EWS**: Prevents our Control Plane from being a Single Point of Failure (SPOF) — regional DMS Workspaces verify seat limits, OCR/AI flags, and grace-period mode locally in `< 1ms` with zero network call back to us.
- **Where it lives**: `src/ews_control_plane/core/security.py`, `src/ews_control_plane/main.py`.

### AES-GCM Envelope Encryption
- **What it is**: Authenticated symmetric encryption for storing customer SSO client secrets and SAML certificates safely at rest in PostgreSQL.
- **How it helps EWS**: Even if a database backup leaked, tenant IdP secrets remain unreadable without the separate encryption key from Cloud Secrets Manager.
- **Where it lives**: `src/ews_control_plane/core/security.py` (`EnvelopeCipher`).

### Domain Verification (DNS TXT) & Home-Realm Discovery
- **What it is**: Organizations prove domain ownership (`acme.com`) via a DNS TXT token (`ews-verify=...`). `GET /api/v1/auth/home-realm?email=...` tells the login screen which IdP owns that email domain.
- **How it helps EWS**: Stops employees from accidentally creating shadow personal workspaces and routes them cleanly to their company's SSO.
- **Where it lives**: `src/ews_control_plane/domains/organizations/`, `src/ews_control_plane/domains/identity_access/`.

### Redis 7 (OTP Vault, Rate Limits & Cache)
- **What it is**: In-memory key-value store with atomic TTL expiration.
- **How it helps EWS**: Stores salted SHA-256 OTP hashes (auto-expiring after 10 min, max 5 attempts, 60s resend cooldown) and sliding-window rate limits against brute-force abuse.
- **Where it lives**: `src/ews_control_plane/core/redis_client.py`.

---

## 4. Workflows, Events & AI Layer (Live in Phase 2 + Upcoming Phases 3–5)

- **Temporal & Provisioning Saga (Live in Phase 2)**: Durable workflow execution engine (`temporalio` Python SDK) + deterministic 6-step `WorkspaceProvisioningSaga` with automatic reverse-order compensating rollbacks (`deprovision_dp_workspace`, `release_cell_capacity`) so zero orphan tenants ever leak.
  - *Where it lives*: `src/ews_control_plane/domains/onboarding_workflows/saga.py`, `temporal_workflows.py`, `src/ews_control_plane/temporal_worker.py`.
- **Transactional Outbox → NATS JetStream (Live in Phase 2)**: Atomic PostgreSQL `outbox_events` table storing CloudEvents v1.0 payloads, published reliably by `outbox_relay.py` to NATS JetStream (`ews.v1.>`) with exponential backoff and DLQ.
  - *Where it lives*: `src/ews_control_plane/domains/events_outbox/`, `src/ews_control_plane/outbox_relay.py`.
- **Swappable Data Plane Adapters (Live in Phase 2)**: Clean `DataPlaneAdapter` protocol supporting both our target `UnifiedDmsAdapter` (`/dp/v1/workspaces`) and the legacy `XtOneDriveAdapter` shim (`XT.OneDriveServices` HTTP 200 `status === 1` quirk), selected per `RegionCell`.
  - *Where it lives*: `src/ews_control_plane/domains/workspaces_fleet/adapters.py`.
- **Stripe Billing & HMAC Webhooks (Live in Phase 2)**: Checkout session creation + constant-time HMAC-SHA256 `Stripe-Signature` verification + `webhook_events` deduplication table guaranteeing idempotent replay safety.
  - *Where it lives*: `src/ews_control_plane/domains/onboarding_workflows/stripe_gateway.py`, `models.py`, `service.py`.
- **Declarative Approval Policy Engine & Parallel Gate Join (Live in Phase 3)**: Safe JSON combinator engine (`always`, `all`, `any`, `discount_bps_gt`, `payment_terms_in`, `deployment_model_in`, `seats_gte`) spawning concurrent Compliance/Finance/Tech gates with 24h/48h SLA escalation timers and automatic `IssuedToBuyer` promotion once all gates pass.
  - *Where it lives*: `src/ews_control_plane/domains/approvals_compliance/`, `src/ews_control_plane/domains/catalog_cpq/deals_service.py`, `src/ews_control_plane/domains/onboarding_workflows/enterprise_q2c_workflow.py`.
- **Enterprise AR Ledger, DB Maker-Checker, Presigned S3 Vault & Grace-Period Dunning (Live in Phase 4)**: Immutable Invoices, partial unique `transaction_ref`, PostgreSQL `CHECK` constraint enforcing Four-Eyes Maker-Checker, signed S3/MinIO receipt upload URLs (`core/storage.py`), Credit Notes, ERP batch export, stacked renewals, and `GraceReadOnly` Ed25519 capability pushes.
  - *Where it lives*: `src/ews_control_plane/domains/billing_finance/`, `src/ews_control_plane/domains/subscriptions_entitlements/lifecycle_service.py`, `src/ews_control_plane/core/storage.py`.
- **Hybrid RAG (`pgvector` + `tsvector` + RRF) & AI Gateway (Live in Phase 5)**: Provider-agnostic LLM router (`local_grounded`, `openai`, `azure_openai`, `gemini`) with deterministic pre-LLM PII scrubbing (`pii_scrubber.py`), Reciprocal Rank Fusion over KB chunks, live Catalog pricing grounding, and HITL Enterprise Ops Copilot.
  - *Where it lives*: `src/ews_control_plane/domains/ai_platform/`.
- **SCIM 2.0 (RFC 7644) & DSAR Compliance Governance (Live in Phases 5–6)**: Per-workspace hashed SCIM bearer tokens driving automated seat-locked user provisioning/offboarding (`/scim/v2/Users`), plus GDPR/DPDP/PDPA data portability export & cascading PII erasure (`audit_governance/dsar.py`) and Kubernetes production manifests (`deploy/k8s/control-plane.yaml`).

---

## 5. Observability, Packaging & Testing

- **`structlog` + OpenTelemetry**: Structured JSON logs carrying `request_id` / `trace_id` across every request (with PII/token redaction).
- **Docker Multi-Stage Non-Root Image + Compose**: One command boots Postgres 16 (`pgvector`), Redis 7, MinIO (local S3), Mailpit (local email inbox), plus optional Temporal & NATS via `--profile workflows`.
- **`pytest` + `pytest-asyncio` + `ruff` + `mypy`**: Automated testing, linting, and strict type checking on every change.
