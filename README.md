# Dentisflow

Modular, self-hosted dental clinic management software — patients,
odontogram, scheduling, treatment plans, billing, and a built-in AI
copilot.

**Closed-source.** No license is granted to the public; all rights
reserved by default (see [ADR 0050](docs/adr/0050-closed-source-no-public-license-grant.md)).
This repository is private, and running it is intended for the owning
organization's own deployments.

## Stack

| Component | Tech |
|-----------|------|
| Backend | FastAPI (Python 3.11+), SQLAlchemy 2.0, Alembic |
| Frontend | Vue 3, Nuxt 4, Nuxt UI, TypeScript |
| Database | PostgreSQL (asyncpg) |
| Auth | JWT (access + refresh) |
| Container | Docker Compose |

## Architecture

Built as independent modules under `backend/app/modules/<name>/`, each
with its own matching Nuxt layer, own Alembic branch, own permissions,
and (where applicable) its own agent-exposed tools. Modules communicate
through an event bus rather than direct imports — see
[`docs/technical/creating-modules.md`](docs/technical/creating-modules.md)
for the full module contract, and [`docs/adr/`](docs/adr/) for every
architectural decision and its rationale.

## AI Copilot

An agentic assistant embedded in the clinic workflow — not a chatbot
bolted on top. It plans and executes multi-step tasks across patients,
scheduling, recalls, budgets, payments, and reports by calling the same
operations the UI does. See
[`docs/technical/copilot-agentic-architecture.md`](docs/technical/copilot-agentic-architecture.md).

## Running it

```bash
docker-compose up
docker-compose exec backend python -m pytest -v
```

Full developer setup, testing, RBAC, and module-authoring instructions
live in [`CLAUDE.md`](CLAUDE.md) — the working reference for anyone
(human or AI agent) developing against this codebase.

## Documentation

`docs/` is organized by document type — see
[`docs/README.md`](docs/README.md) for the taxonomy. Highlights:

- [`docs/technical/`](docs/technical/) — cross-cutting technical reference and module-author guides
- [`docs/adr/`](docs/adr/) — every architectural decision, with rationale and trade-offs
- [`docs/modules-catalog.md`](docs/modules-catalog.md) / [`docs/events-catalog.md`](docs/events-catalog.md) — auto-generated catalogs
- [`docs/user-manual/`](docs/user-manual/) — end-user and admin how-to guides (Spanish)
- [`docs/glossary.md`](docs/glossary.md) — domain terms, Spanish ↔ English


## Product and engineering overview

Dentisflow is dental practice management software covering patient records, odontograms, appointment scheduling, treatment planning and billing. Its modular FastAPI and Nuxt architecture uses PostgreSQL, independently managed modules and event-driven communication. The embedded AI copilot is designed to operate within clinic workflows.

### Portfolio context

This project illustrates healthcare software architecture, modular business systems and agentic AI integration. Public repository access does not grant a license to use, redistribute or deploy the software. See the licensing statement above and the linked ADR. Deployment availability and clinical suitability are not asserted here.

