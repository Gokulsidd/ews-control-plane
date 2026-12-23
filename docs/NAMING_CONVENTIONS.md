# Cross-Application Naming Conventions — XecTec EWS Suite (`ADR-012`)

This specification defines the **single canonical naming standard** shared across all three EWS repositories (`ews-control-plane`, `ews-portal` [`EWS_Portal`], and `ews-ops-console` [`ews-registration-admin`]).

---

## 1. Repository, Package & Service Names (Lowercase `kebab-case`)

| Surface | Canonical Package Name | Python / JS Identifier | Primary Route Prefix |
| :--- | :--- | :--- | :--- |
| **Control Plane Backend** | `ews-control-plane` | `ews_control_plane` | `/api/v1/*`, `/scim/v2/*` |
| **Public Portal & Customer Console** | `ews-portal` *(repo folder: `EWS_Portal`)* | `controlPlaneApi` | `/signup`, `/console` |
| **Internal Enterprise Ops Console** | `ews-ops-console` *(repo folder: `ews-registration-admin`)* | `controlPlaneOpsApi` | `/ops/{deals,approvals,finance,fleet,settings}` |

---

## 2. Canonical Enterprise Domain Vocabulary (1:1 Backend ↔ Frontend)

Always use these exact domain nouns across database tables, API schemas, frontend hooks, and UI copy:

| Legacy Term (Retired) | Canonical Enterprise Term | Meaning |
| :--- | :--- | :--- |
| `Registration` | `Deal` (B2B) / `PlgSignup` (B2C) | Commercial onboarding case or instant self-serve signup |
| `XT Company` / `Tenant` | `Organization` + `Workspace` | 1 Legal Entity (`Organization`) → N Regional DMS `Workspace`s |
| `LicenseToken` (SaaS) | `Subscription` + `EntitlementSnapshot` | Live Ed25519-signed capability token; `LicenseArtifact` only for on-prem/XT |
| `Regional Server` | `RegionCell` | Residency-pinned cluster (`IN-DPDP`, `TH-PDPA`, `EU-GDPR`, `SG-PDPA`, `US`) |
| `Call Log` | `DealActivity` | Persisted KYC call, commercial note, or buyer message |
| `Basic` / `Pro` | `free` / `bronze` / `silver` / `gold` | Canonical lowercase plan codes |

---

## 3. Code, API, Storage & Environment Conventions

| Category | Standard | Example |
| :--- | :--- | :--- |
| **Routes & Component Filenames** | Lowercase `kebab-case` | `/ops/approvals`, `deals-workspace.jsx`, `plg-signup-flow.jsx` |
| **Python Modules & DB Columns** | Lowercase `snake_case` | `billing_finance`, `subtotal_minor`, `created_utc` |
| **JSON API Payloads** | `camelCase` (via `CamelModel`) | `subtotalMinor`, `createdUtc`, `residencyZone` |
| **Money & Rates** | Integer `BIGINT` `*Minor` + `*Bps` | `totalMinor: 2900`, `taxRateBps: 1800` (18.00%) |
| **Timestamps** | ISO-8601 UTC `*Utc` | `issuedUtc`, `expiresUtc`, `verifiedUtc` |
| **Business Error Codes** | `UPPER_SNAKE_CASE` (RFC 9457) | `MAKER_CHECKER_VIOLATION`, `SEAT_LIMIT_REACHED`, `RESIDENCY_ZONE_MISMATCH` |
| **Event Bus Subjects** | `ews.v1.<domain>.<scope>.<action>` | `ews.v1.entitlements.in-mum-01.updated` |
| **Frontend Env Vars** | `NEXT_PUBLIC_CONTROL_PLANE_API_URL` | Shared identically across `ews-portal` & `ews-ops-console` |
| **Browser Session Keys** | `ews_cp_*` prefix (`sessionStorage` only) | `ews_cp_customer_session`, `ews_cp_ops_bearer_token` |
| **OpenAPI Contract Snapshot** | `src/contracts/control-plane-openapi.json` | Synced via `python scripts/sync_frontend_contracts.py` |
