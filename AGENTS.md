# EWS Control Plane — Engineering & Living Documentation Rules

This repository is **`ews-control-plane`**, the clean-slate Enterprise SaaS Control Plane for XecTec EWS (Enterprise Workspace Suite).

## 1. Mandatory Living-Documentation Habit (Every Session / Every Change)
All project memory and learning docs live **inside this repository under `docs/`** (never rely on ephemeral chat memory):

1. **Read First**: Before making architectural or code changes, read `docs/PROJECT_MEMORY.md` and `docs/ARCHITECTURE_DECISIONS.md`.
2. **Update On The Go**: Whenever you add/modify a module, migration, API endpoint, dependency, or architectural trade-off, update the relevant files in `docs/` in the **same turn**:
   - `docs/PROJECT_MEMORY.md` — current phase status, completed milestones, gotchas, schema/API changelog, next steps.
   - `docs/ARCHITECTURE_DECISIONS.md` — add or supersede an ADR (`ADR-NNN`) whenever a design decision changes.
   - `docs/TECH_STACK_GUIDE.md` — explain any newly introduced library/pattern/tool in plain English (*what it is*, *how it helps EWS*, *where it lives*).
   - `docs/PERSONAL_NOTES.md` — keep clear, owner-friendly walkthrough notes, run commands, and debugging tips up to date.

## 2. Modular Monolith & Code Guardrails
- **Strict Bounded Contexts (`src/ews_control_plane/domains/`)**: A domain module owns its own tables. Never write directly to another domain's ORM models from outside that domain; call its public `service.py` or publish an outbox event.
- **Database Standards**:
  - Use time-ordered **UUIDv7** (`ews_control_plane.core.ids.new_uuid7`) for primary keys.
  - Use **integer minor units (`BIGINT`)** + ISO-4217 currency code for all monetary values. Never use `float`.
  - Use `TIMESTAMPTZ` UTC (`*_utc`) for all timestamps.
  - Enforce optimistic locking (`version`) on mutable aggregate roots and `SELECT ... FOR UPDATE` on seat/quota/stage transitions.
- **Security & Error Standards**:
  - Return **RFC 9457 `ProblemDetails`** via `ews_control_plane.core.errors`.
  - Never log raw JWTs, OTP codes, license keys, or PII.
  - Enforce RBAC + Region ABAC scoping (`require_ops_admin`) on every Internal Ops endpoint, and DB-level Maker-Checker constraints on manual financial approvals.
- **Verification Gate**: Before finishing any code change, run `pytest`, `ruff check`, and export updated OpenAPI spec (`python scripts/export_openapi.py`) whenever API routes/schemas change.
