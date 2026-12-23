# EWS Control Plane — Documentation Hub (`docs/`)

Welcome to the living documentation hub for **`ews-control-plane`**, the clean-slate Enterprise SaaS Control Plane for **XecTec Enterprise Workspace Suite (EWS)**.

All project memory, architectural decisions, personal walkthrough notes, and technology guides live **directly inside this repository** so they stay versioned alongside the code and never drift.

## Document Map

| File | Purpose | When to Update |
| :--- | :--- | :--- |
| **[PROJECT_MEMORY.md](./PROJECT_MEMORY.md)** | Single source of truth for current phase, completed milestones, gotchas, schema/API changelog, and next steps. | After every feature, migration, or phase milestone. |
| **[PERSONAL_NOTES.md](./PERSONAL_NOTES.md)** | Owner's personal learning notes, local setup commands, code walkthroughs, and debugging recipes. | Whenever a new workflow, command, or module is built. |
| **[ARCHITECTURE_DECISIONS.md](./ARCHITECTURE_DECISIONS.md)** | Formal Architectural Decision Records (`ADR-001`+) capturing *why* we chose each design and what trade-offs we accepted. | Whenever a major architectural choice is made or revised. |
| **[TECH_STACK_GUIDE.md](./TECH_STACK_GUIDE.md)** | Plain-English guide explaining every technology, library, and enterprise pattern (*what it is*, *how it helps EWS*, *where it lives in code*). | Whenever a new library, infrastructure piece, or pattern is added. |
| **[ARCHITECTURE_BLUEPRINT.md](./ARCHITECTURE_BLUEPRINT.md)** | Master Enterprise System Design (Control Plane / Data Plane split, 12 DDD bounded contexts, workflows, and 6-phase roadmap). | When phase boundaries or core domain models evolve. |
| **[PRODUCTION_RUNBOOK.md](./PRODUCTION_RUNBOOK.md)** | Production security checklist, zero-downtime K8s deployment, Ed25519 key rotation, DLQ recovery & strangler cutover playbook. | Whenever production infra or ops procedures change. |
| **[NAMING_CONVENTIONS.md](./NAMING_CONVENTIONS.md)** | Canonical cross-application naming standard (`ADR-012`) across `ews-control-plane`, `ews-portal`, and `ews-ops-console`. | Whenever new modules, routes, or domain nouns are added. |
| **`openapi.json`** *(auto-generated)* | Authoritative OpenAPI 3.1 specification exported by `scripts/export_openapi.py` to drive `EWS_Portal` and `ews-registration-admin`. | After every API route or schema change. |
