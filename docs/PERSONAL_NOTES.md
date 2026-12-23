# Personal Engineering Notes & Walkthrough — `ews-control-plane`

> This is **your personal owner's handbook** for understanding, running, debugging, and growing `ews-control-plane`. Every time we add a new phase or feature, we append clear walkthrough notes here.

---

## 1. Mental Model: How This Codebase Is Organized

Think of `src/ews_control_plane/` in **two layers**:

1. **`core/` (Plumbing — no business rules)**
   - `config.py` — Reads `.env` settings safely with Pydantic.
   - `ids.py` — Generates time-ordered **UUIDv7** IDs (so DB indexes stay fast and IDs never reveal how many customers you have).
   - `db.py` — Sets up async SQLAlchemy 2.0 sessions and common table mixins (`created_utc`, `updated_utc`, `version`).
   - `errors.py` — Turns every domain error into standard **RFC 9457 `ProblemDetails`** JSON so the frontend always gets consistent `{ type, title, status, detail, code, traceId }`.
   - `security.py` — Handles Entra ID RS256 JWKS verification (prod), dev JWT tokens (local testing), **Ed25519** signing for zero-SPOF capability tokens, **AES-GCM** encryption for tenant IdP secrets, and salted SHA-256 OTP hashes.
   - `idempotency.py` — Ensures double-clicks or network retries on `POST` requests never create duplicate records.
   - `redis_client.py` — Stores OTP codes with TTL and sliding-window rate limits (with an automatic in-memory fallback for fast offline unit tests).

2. **`domains/` (Business Modules — Bounded Contexts)**
   Every domain has the exact same 4–5 files so you always know where to look:
   - `models.py` — PostgreSQL tables (SQLAlchemy ORM)
   - `schemas.py` — Request/Response validation & camelCase JSON serialization (Pydantic v2)
   - `service.py` — Business logic, authorization checks, calculations, audit recording
   - `router.py` — Thin FastAPI HTTP routes

### Phase 1 Domains Built So Far
- **`audit_governance/`**: Records every sensitive mutation in an immutable, **hash-chained** `audit_logs` table (`entry_hash = sha256(prev_hash + payload)`). Includes a `verify_chain()` integrity checker!
- **`organizations/`**: Legal entities (`Organization`) and corporate domain ownership (`OrgDomain` with DNS TXT verification token generation & verification).
- **`identity_access/`**:
  - **Customer Auth**: OTP send/verify, Home-Realm Discovery (`GET /api/v1/auth/home-realm?email=...`), and Organization SSO IdP configuration (encrypted secrets).
  - **Internal Ops RBAC + Region ABAC**: 6 Enterprise roles (`region_ops`, `deal_desk`, `compliance_officer`, `key_accountant`, `solutions_architect`, `super_admin`), permission matrix, and country-level region scopes (`IN`, `TH`, `SG`, or `*`).
- **`catalog_cpq/`**: Plans (`free`, `bronze`, `silver`, `gold`, `enterprise_custom`), modular Add-ons, versioned multi-currency Price Books (`USD`, `INR`, `THB`), Tax Rules (GST/VAT/reverse-charge in basis points), Regional Cells (`IN-DPDP`, `TH-PDPA`, `EU-GDPR`, etc.), and the **Authoritative Multi-Currency Quote Estimator**.

---

## 2. How to Run Locally (Windows PowerShell)

### One-Time Setup
```powershell
cd c:\Users\GOKUL\Desktop\registration\ews-control-plane
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
Copy-Item .env.example .env
```

### Start Local Infrastructure (PostgreSQL 16 + pgvector, Redis, MinIO, Mailpit)
```powershell
docker compose -f deploy/docker/docker-compose.yml up -d
```
*(In Phase 2+, add `--profile workflows` to also boot Temporal + Temporal UI on `localhost:8080` and NATS JetStream on `localhost:4222`.)*

### Run Database Migrations & Seed Enterprise Defaults
```powershell
alembic upgrade head
python scripts/seed_enterprise_defaults.py
```

### Start the API Server & Open Interactive Swagger Docs
```powershell
uvicorn ews_control_plane.main:app --reload --port 8000
```
- Swagger UI: `http://localhost:8000/docs`
- Health Live / Ready: `http://localhost:8000/health/live` & `http://localhost:8000/health/ready`
- Ed25519 Public JWKS: `http://localhost:8000/.well-known/ews-entitlement-jwks.json`

### Run Automated Tests, Linter & Export OpenAPI Contract
```powershell
pytest -v
ruff check src tests scripts
python scripts/export_openapi.py
```

---

## 3. Key Things I Learned in Phase 1

- **Why `BIGINT` minor units (`2900` instead of `29.00`)?** Floating-point math causes penny rounding bugs in tax & discounts. Integer minor units + basis points (`1800 bps = 18.00%`) keep financial math 100% deterministic.
- **Why `version` column on mutable tables?** Optimistic locking: if two admins open the same Organization or Deal and both click Save, the second write detects the stale `version` and returns `409 Conflict` instead of silently overwriting the first admin's edits.
- **Why `home-realm?email=` exists?** Before showing a password or OTP box on login, the frontend asks our API which auth flow owns `user@acme.com`. If `acme.com` is a verified Enterprise domain with `sso_enforced = true`, the user goes straight to Acme's Entra/Okta SSO instead of creating a duplicate personal workspace.
- **How `require_ops_admin(permission="...")` works**: Every Internal Ops route declares the exact permission it needs. The dependency verifies the JWT, loads the admin's active roles + permissions + country scopes from Postgres, and passes an `OpsPrincipal` object into the route so repositories automatically filter queries by `principal.allowed_countries`!

---

## 4. Phase 2 Walkthrough — PLG Self-Serve, Provisioning Saga & Outbox

### New Modules Added in Phase 2
- **`domains/events_outbox/` + `outbox_relay.py`**: Any mutation that changes entitlements, memberships, or workspace state writes a CloudEvents v1.0 row into `outbox_events` inside the **same DB transaction**. Running `python -m ews_control_plane.outbox_relay` relays pending events reliably to **NATS JetStream** (`ews.v1.>`).
- **`domains/workspaces_fleet/`**: Owns residency-pinned `Workspace` records (`IN-DPDP`, `TH-PDPA`, `EU-GDPR`, etc.), row-locked `WorkspaceMembership` seat enforcement (`SELECT ... FOR UPDATE`), `ProvisioningStepLog` timelines, and the swappable `DataPlaneAdapter` (`UnifiedDmsAdapter`, `XtOneDriveAdapter` legacy shim, and `MockDataPlaneAdapter`).
- **`domains/subscriptions_entitlements/`**: Computes immutable `EntitlementSnapshot` versions from `Subscription` + `Plan` + `SubscriptionItem`, signs **Ed25519 Capability JWTs**, emits offline `LicenseArtifact`s *only* for `on_premises` or `xt_onedrive_shim` cells, and exposes `POST /api/v1/dp/auth/tenant-resolve` for DocumentWorkspace SSO sign-ins.
- **`domains/onboarding_workflows/` + `temporal_worker.py`**:
  - `POST /api/v1/plg/signup` handles instant Free workspaces AND paid Stripe Checkout sessions.
  - `WorkspaceProvisioningSaga` executes 6 observable steps and runs **reverse-order compensating rollbacks** (`deprovision_dp_workspace` → `release_cell_capacity`) automatically if any step fails!
  - `POST /api/v1/webhooks/stripe` verifies HMAC-SHA256 `Stripe-Signature` headers, deduplicates events in `webhook_events`, activates subscriptions, and runs the provisioning saga.

### Running Phase 2 Workers & Fresh `EWS_Portal` Locally
```powershell
# Boot PostgreSQL + Redis + Temporal + Temporal UI + NATS JetStream
docker compose -f deploy/docker/docker-compose.yml --profile workflows up -d

# Apply migrations up to 0002 & seed defaults
alembic upgrade head
python scripts/seed_enterprise_defaults.py

# Terminal 1: FastAPI Control Plane API (port 8000)
uvicorn ews_control_plane.main:app --reload --port 8000

# Terminal 2 (optional): Outbox Relay -> NATS JetStream
python -m ews_control_plane.outbox_relay

# Terminal 3 (optional, requires pip install -e ".[workflows]" + TEMPORAL_ENABLED=true):
python -m ews_control_plane.temporal_worker
```
- Fresh `EWS_Portal` routes wired directly to `http://localhost:8000/api/v1`:
  - `/signup` (`src/components/control-plane/plg-signup-flow.jsx`)
  - `/console` (`src/components/control-plane/customer-console.jsx`)

---

## 5. Phase 3 Walkthrough — Enterprise CPQ, Parallel Approval Gates & Fresh Ops Console

### How Enterprise Quote-to-Cash Works End-to-End Now
1. **Enterprise Intake (`POST /api/v1/enterprise/intake`)**: Buyer submits org, residency zone (`IN-DPDP`, `TH-PDPA`, etc.), deployment model (`cloud_shared`, `dedicated_cloud`, `on_premises`), and target seats → creates `Deal (DiscoveryKYC)` + Outbox event.
2. **Persisted Deal Activities (`POST/PATCH/DELETE /api/v1/ops/deals/{id}/activities`)**: Region Ops logs and edits KYC calls and commercial notes — persisted cleanly in Postgres with audit history.
3. **Versioned CPQ Quotes (`POST /api/v1/ops/deals/{id}/quotes`)**: Deal Desk configures plan, seats, add-ons, currency, Net-30/60 terms, and discount %. Pricing and GST/VAT taxes are calculated strictly server-side by `CatalogService.estimate`. Creating `v2` automatically marks `v1` as `Superseded`.
4. **Policy-Driven Parallel Approval Gates (`POST /api/v1/ops/quotes/{id}/submit-for-approval`)**:
   - `approvals_compliance/policy_engine.py` evaluates active `approval_policies` (no `eval()`, pure declarative JSON rules).
   - Default seeded policies spawn up to 3 **parallel gates** simultaneously: `compliance_kyc` (`compliance_officer`), `finance_credit` (`key_accountant` when discount > 15%, Net-30/60, or >= 25k), and `tech_readiness` (`solutions_architect` when `dedicated_cloud`/`on_premises` or >= 50 seats).
   - **Revision Loop**: Any gate choosing `ChangesRequested` returns the Quote to `Draft` and Deal to `Quoting` so Deal Desk can issue `v2`.
   - **Parallel Join**: The moment the last remaining gate is `Approved`/`Waived`, the Quote automatically becomes `IssuedToBuyer` and appears in the customer's `/console` **Quotes & POs** tab.
   - **SLA Escalation**: `POST /api/v1/ops/approvals/sweep-sla` (or Temporal's durable timer in `EnterpriseQ2CWorkflow`) escalates overdue gates past 48h and publishes an alert event to Outbox.
5. **Buyer Acceptance & Auto-Provisioning (`POST /api/v1/console/orgs/{orgId}/quotes/{quoteId}/accept`)**: Customer enters their Purchase Order (`poNumber`) and accepts terms. On Finance-approved Net-15/30/60, Trial, or Waived terms, the Enterprise Workspace provisions immediately via `WorkspaceProvisioningSaga` and the Deal reaches `ClosedWon`!

### Fresh Conflict-Free Enterprise Ops Console (`ews-registration-admin`)
- `/ops/deals` — Enterprise Deals pipeline, persisted KYC activity log, and versioned CPQ Quote Builder (`src/components/ops-console/deals-workspace.jsx`).
- `/ops/approvals` — Role- & country-scoped Parallel Approval Inbox with SLA deadlines and Approve / Request Changes / Reject actions (`src/components/ops-console/approvals-inbox.jsx`).
- Configured via `public/config.json -> services.controlPlaneApi.baseUrl` with zero dependency on legacy `XT.OneDriveServices` or IIS Windows Auth.

---

## 6. Phase 4 Walkthrough — Enterprise Finance AR, Maker-Checker & Dunning

### Key Financial & Lifecycle Guarantees Built
1. **DB + Service Maker-Checker Enforcement**:
   - Manual payments record `submitted_by_actor` (`admin:<uuid>` or `customer:<uuid>`).
   - Both `BillingFinanceService.verify_manual_payment` AND PostgreSQL `CHECK (verified_by_admin_id IS NULL OR submitted_by_actor <> ('admin:' || verified_by_admin_id::text))` block an admin from verifying their own recorded payment (`403 MAKER_CHECKER_VIOLATION`).
2. **Duplicate Wire Protection**: Partial unique index `uq_payments_active_txn_ref` guarantees no active/settled bank `transaction_ref` can ever be submitted twice (`409 DUPLICATE_TRANSACTION_REF`), while rejected typos free the reference for retry.
3. **Short-Payments, Wire-Fee Tolerance & Auto-Provisioning**:
   - Partial tranches move invoices to `PartiallyPaid` until balance hits zero.
   - Key Accountant can accept <= 2% intermediary bank wire fees cleanly (`acceptWireFeeTolerance: true`).
   - Settling an invoice linked to an accepted Immediate-Pay Enterprise Quote automatically provisions the Workspace via `WorkspaceProvisioningSaga` and marks the Deal `ClosedWon`.
4. **Credit Notes, S3 Receipt Vault & ERP Export**:
   - `POST /api/v1/console/invoices/{id}/receipt-upload-url` issues signed S3/MinIO upload URLs (`core/storage.py`).
   - `POST /api/v1/ops/finance/invoices/{id}/credit-notes` issues immutable Credit Notes (`CN-...`).
   - `POST /api/v1/ops/finance/erp-export` marks pending invoices `exported` and returns accrual-ready `servicePeriodStartUtc/EndUtc` records.
5. **Stacked Renewals & Read-Only Grace Dunning**:
   - `POST /api/v1/ops/subscriptions/dunning-sweep` transitions expired `Active` subscriptions to `GraceReadOnly` and immediately publishes a new **Ed25519 Capability Token with `read_only_mode: true`** over Outbox; once `grace_ends_utc` expires, transitions to `Suspended` (blocking DMS `tenant-resolve` with `403`).
   - `POST /api/v1/ops/subscriptions/{id}/renew` stacks duration on `max(now, current_period_end_utc)` and restores full `Active` access.

### New Phase 4 UIs
- **`ews-registration-admin`**: `/ops/finance` (`src/components/ops-console/finance-console.jsx`)
- **`EWS_Portal`**: `/console` → **Invoices** tab (`src/components/control-plane/customer-console.jsx`)

---

## 7. Phases 5 & 6 Walkthrough — SCIM 2.0, AI Platform, DSAR & Production Cutover

### SCIM 2.0 (`/scim/v2/Users`)
- Customers generate a workspace-scoped SCIM Bearer token in `/console` → **Domains & Enterprise SSO** (stored only as a SHA-256 hash in `scim_directories`).
- Entra ID / Okta calls `POST /scim/v2/Users` (enforces `SELECT ... FOR UPDATE` seat caps) and `PATCH /scim/v2/Users/{id}` (`active: false` instantly offboards the user, frees their seat, and publishes `ews.v1.memberships.<cell>.deactivated` to NATS Outbox).

### AI Platform (`domains/ai_platform/`)
- **Pre-LLM PII Scrubber (`pii_scrubber.py`)**: Redacts emails, phones, JWTs, license keys, SCIM tokens, GSTINs, and UTR bank references *before* saving messages or calling OpenAI/Azure OpenAI/Gemini.
- **Portal Floating Chatbot (`FloatingAiChatbot`)**: Hybrid retrieval (vector cosine + lexical BM25 fused via **RRF**) + live Catalog pricing tool (never hallucinates prices!) + strict allowlist of internal navigation CTAs + Sales escalation + CSAT thumbs up/down.
- **Enterprise Ops Copilot (`/ops/deals`)**: Human-In-The-Loop **KYC Risk Scan** (flags disposable emails, missing tax ID, dedicated cloud, high seat volume), **Activity Summarizer**, and **Stage-Grounded Buyer Reply Drafter** (never claims sign-in is live before `ClosedWon`).

### DSAR Governance & Production Ops
- `POST /api/v1/ops/governance/dsar` runs GDPR/DPDP/PDPA data portability **exports** and cascading PII **erasures** (anonymizing personal fields and freeing seats while keeping the hash-chained audit ledger 100% cryptographically valid!).
- Complete Ops Console surfaces in `ews-registration-admin`: `/ops/deals`, `/ops/approvals`, `/ops/finance`, `/ops/fleet`, and `/ops/settings`.
- Kubernetes manifests live at `deploy/k8s/control-plane.yaml`; step-by-step launch checklist lives at `docs/PRODUCTION_RUNBOOK.md`.
