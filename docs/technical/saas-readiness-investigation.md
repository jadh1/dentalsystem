# Dentisflow SaaS readiness investigation

**Status:** Investigation and planning document; no SaaS implementation is implied by this file  
**Snapshot date:** 2026-11-24  
**Repository inspected:** `/home/jad/dev/dentisflow/dentisflow` (WSL Ubuntu)  
**Branch/commit:** `main` at `8d492b00b36178ce395a4d0545c10235e6aedaa7` (`Initial commit`)

## 1. Purpose

This document records what Dentisflow currently has, what is only scaffolded, and what is still required before operating it as a multi-customer SaaS platform.

It is intentionally an investigation, not an authorization to implement, migrate databases, change infrastructure, or deploy anything. It also does not replace a threat model, a legal/compliance assessment, or a capacity test.

The worktree was not clean during this inspection. Findings describe the files as they existed on the snapshot date and can therefore include uncommitted work. The investigation did not modify application code, install packages, commit, push, or deploy.

## 2. Executive conclusion

Dentisflow can become one logical SaaS product serving many clinics. It does **not** need one separately maintained application server for every clinic. However, the current repository is still primarily a self-hosted, single-database deployment with multiple clinic rows inside that database.

The codebase already provides valuable foundations:

- clinic-aware domain models and authorization;
- a user-to-clinic membership model that can represent a user in several clinics;
- widespread `clinic_id` filtering and tenant-isolation regression tests;
- a small `TenantContext` and `TenantResolver` abstraction;
- modular backend/frontend features and per-module Alembic branches;
- local and S3-compatible media storage;
- database and file backup tooling;
- structured request, clinic, and user logging context;
- Docker Compose production packaging, health checks, TLS proxying, and optional Sentry-compatible error reporting.

The repository does **not yet** provide the runtime and operational system required for a shared SaaS service:

- no request-to-tenant database selection;
- no tenant catalog/control-plane database;
- no automated tenant provisioning, suspension, plan, billing, or lifecycle workflow;
- no database engine/session pool keyed by tenant;
- no distributed job queue or distributed scheduler coordination;
- no shared rate-limit/cache backend for multiple API replicas;
- no tenant-aware migration fleet controller;
- no tenant-aware object-storage prefix at the subscription level;
- no complete clinic switcher or clinic-scoped frontend state invalidation;
- no Kubernetes/Helm/Terraform or equivalent multi-replica production topology;
- no documented SaaS-grade high availability, point-in-time recovery, per-tenant restore, SLO, or incident process.

The recommended destination is a **hybrid SaaS architecture**:

1. one shared, stateless application tier;
2. one small control-plane database containing tenant routing and lifecycle metadata;
3. one PostgreSQL database per tenant/subscription, with one or more clinics inside it;
4. shared S3-compatible object storage with a mandatory tenant prefix;
5. shared queue/cache infrastructure with tenant-aware payloads and keys;
6. deployment stamps so groups of tenants can be moved to another region or isolated stack later;
7. a dedicated stack only for customers that require contractual or regulatory isolation.

This preserves the current meaning of a clinic while giving the SaaS platform a stronger security, backup, migration, and noisy-neighbour boundary.

## 3. Terminology and boundaries

The following terms must remain distinct.

| Term | Meaning in the recommended model | Current code |
|---|---|---|
| **User** | A globally authenticated person in one tenant database; a future identity service may make identity global across tenants | Implemented in `users` |
| **Clinic** | A clinical/business location or practice unit | Implemented in `clinics` and used as the dominant row-level boundary |
| **Membership** | A user's role in a clinic | Implemented in `clinic_memberships` |
| **Organization** | Optional business grouping of clinics/branches | Not implemented as a first-class entity |
| **Tenant** | SaaS subscription and database-isolation unit; may own one or more clinics | Contract/scaffold only |
| **Control plane** | Global SaaS service/catalog that knows tenants, database locations, plans, state, and routing | Not implemented |
| **Data plane** | The Dentisflow application and the tenant's clinical database/storage | Current application is the beginning of this layer |
| **Deployment stamp** | A repeatable group of app, database, queue/cache, and storage resources serving a tenant cohort | Not implemented |

The existing tenancy documentation correctly warns that **tenant is not clinic**. A clinic remains a row-level business unit inside a tenant database. See [ADR 0012](../adr/0012-multi-tenancy-brief.md) and [the current tenancy contract](multi-tenancy.md).

## 4. Current architecture

```mermaid
flowchart LR
    B[Browser / Nuxt 4] --> P[Caddy or platform proxy]
    P --> F[Nuxt frontend]
    P --> A[FastAPI backend]
    A --> E[One global SQLAlchemy engine]
    E --> D[(One PostgreSQL database)]
    A --> S[Local volume or one S3 bucket]
    A --> J[In-process APScheduler]
    A --> V[In-process event bus]
    D --> C1[Clinic rows]
    D --> C2[Clinic-scoped domain rows]
```

This topology is appropriate for a self-hosted installation or an early single-instance service. It is not horizontally safe as a complete SaaS topology because every backend replica would start its own scheduler, rate-limit state is process-local, events are process-local, and all database sessions still use one configured URL.

## 5. Technology and repository inventory

### 5.1 Backend

- Python 3.11 or newer.
- FastAPI and Uvicorn.
- SQLAlchemy 2 async sessions with `asyncpg`.
- PostgreSQL.
- Alembic with one main migration line plus discoverable per-module branches.
- APScheduler for periodic work.
- SlowAPI for request rate limiting.
- Sentry SDK support, also compatible with GlitchTip.
- `boto3` for S3-compatible object storage.
- Approximately 59 direct directories under `backend/app/modules`; the project entry-point list is the authoritative list of installable modules.
- 159 migration Python files across core and module branches at the inspected snapshot.

Dependency evidence: [`backend/pyproject.toml`](../../backend/pyproject.toml).

### 5.2 Frontend

- Nuxt 4 and Vue 3.
- Nuxt UI.
- Nuxt i18n.
- Vitest and Playwright.
- Module frontend layers loaded through `frontend/modules.json`.
- Shared state is predominantly Nuxt `useState`.

Dependency evidence: [`frontend/package.json`](../../frontend/package.json).

### 5.3 Deployment packaging

The repository contains:

- development Compose with PostgreSQL, a separate destructive-test PostgreSQL, backend, and frontend;
- production Compose with PostgreSQL, backend, frontend, and Caddy;
- a Coolify Compose variant;
- container health checks and restart policies;
- Caddy TLS/reverse-proxy and security-header configuration;
- GitHub Actions for CI, health, and release workflows.

There is no repository-owned Kubernetes, Helm, or Terraform configuration in the inspected tree. Compose currently represents a single stack and a single PostgreSQL service, not a multi-replica/multi-region SaaS platform.

Evidence: [`docker-compose.yml`](../../docker-compose.yml), [`docker-compose.prod.yml`](../../docker-compose.prod.yml), [`docker-compose.coolify.yml`](../../docker-compose.coolify.yml), and [`Caddyfile`](../../Caddyfile).

## 6. Readiness matrix

| Area | Status | What exists | SaaS consequence |
|---|---|---|---|
| Clinic data model | **Implemented** | `Clinic` and clinic-scoped domain records | Good reusable data-plane boundary |
| Multi-clinic membership data model | **Partial** | Unique user/clinic membership and roles | Backend model supports it; product flow does not fully expose it |
| Clinic authorization | **Implemented with audit requirement** | `get_clinic_context`, membership check, permission system | Strong base; every query and indirect lookup must remain scoped |
| Database tenant abstraction | **Scaffold only** | `TenantContext`, resolver protocol, single-tenant resolver | Does not affect sessions or requests yet |
| Tenant database routing | **Missing** | One module-level engine/session factory | Principal blocker for database-per-tenant SaaS |
| SaaS control plane | **Missing** | No tenant catalog or lifecycle service | No source of truth for routing, plan, status, or provisioning |
| Organizations/branches | **Missing** | Clinics are independent rows | Must be designed only if commercial requirements need grouping |
| Module lifecycle | **Implemented per database** | `core_module`, processor, per-module branches | Global within a tenant DB; not a SaaS entitlement/control-plane system |
| Media object storage | **Partial** | Local and S3-compatible backends; paths begin with `clinic_id` | Reusable, but tenant prefix and policy enforcement are still needed |
| Generated/non-media files | **Partial** | Some files remain on the local storage volume | Must inventory and move/replicate for stateless replicas |
| Events | **Single-process** | Awaited in-memory event bus | Not durable and not delivered across replicas |
| Periodic jobs | **Single-process** | One in-process APScheduler | Duplicate execution when backend is horizontally replicated |
| Long-running work | **Partial** | FastAPI background tasks and periodic polling | No durable distributed queue, lease, or universal idempotency contract |
| Cache/rate limiting | **Single-process** | Small `lru_cache` uses and SlowAPI memory state | Limits and cached state diverge across replicas |
| Migrations | **Strong single-DB foundation** | Core plus module branches and CLI safety checks | No fleet rollout, tenant batching, compatibility window, or per-tenant state |
| Backups | **Implemented for self-hosting** | `pg_dump` plus local storage archive and restore guide | No PITR, managed validation, tenant restore workflow, or fleet policy |
| Observability | **Partial** | request/clinic/user context, logs, optional Sentry | Needs tenant/stamp metrics, traces, dashboards, SLOs, and alerts |
| Frontend clinic selection | **Partial** | current-clinic state; `/me` exposes memberships | UI still takes the first clinic and shared caches are not clinic-namespaced |
| SaaS subscription/billing | **Missing** | Clinical billing modules are patient-facing business functions | SaaS plan, metering, invoicing, trials, and entitlements are separate work |
| HA and scaling | **Missing as a platform** | health checks and restart policies | No replica coordination, managed DB HA, failover, or regional routing |

## 7. Detailed findings

### 7.1 Clinic model and row-level isolation

`Clinic` is the central organizational record. `ClinicMembership` permits multiple membership rows for a user and enforces one membership per `(clinic_id, user_id)`. Roles and permission overrides can be clinic-specific.

The authenticated clinic dependency:

1. loads all memberships for the authenticated user;
2. accepts an optional `clinic_id` request parameter;
3. rejects a requested clinic without a membership;
4. otherwise selects the first membership;
5. binds `clinic_id` and `user_id` into log context.

This is useful row-level authorization, but it is not SaaS tenant resolution. It happens **after** a session has already been opened against the one global database.

The repository has broad clinic isolation coverage. At the snapshot, all 57 files named `models.py` contained a `clinic_id` reference, though this count alone is not proof that every relationship, event handler, aggregate, raw SQL statement, or public endpoint is safe. Existing focused tests cover module isolation, foreign-key isolation, schedules, medical reference, patient relationships, notification handlers, and other clinic behaviours.

Key evidence:

- [`backend/app/core/auth/models.py`](../../backend/app/core/auth/models.py)
- [`backend/app/core/auth/dependencies.py`](../../backend/app/core/auth/dependencies.py)
- [`backend/tests/test_module_isolation.py`](../../backend/tests/test_module_isolation.py)
- [`backend/tests/test_module_fk_isolation.py`](../../backend/tests/test_module_fk_isolation.py)

### 7.2 Multi-clinic user experience is incomplete

The authentication response and `/me` can return all clinic memberships. However:

- permissions in `/me` are computed from the first membership only;
- `GET /auth/clinics` returns only the currently resolved clinic;
- the frontend `useClinic()` composable explicitly selects `response.data[0]`;
- there is no established `X-Clinic-ID` request contract;
- no clinic switcher and complete switch/reset workflow was found;
- many module `useState` keys, such as appointments, invoices, payments, catalog, reports, and notification settings, are not clinic-namespaced.

Before exposing multi-clinic access, Dentisflow must define an active-clinic transport contract and clear or namespace every clinic-sensitive client cache on switch. Otherwise one clinic's previously fetched data can remain visible in the browser after selecting another clinic, even if the backend remains secure.

Evidence: [`frontend/app/composables/useClinic.ts`](../../frontend/app/composables/useClinic.ts) and [`backend/app/core/auth/router.py`](../../backend/app/core/auth/router.py).

### 7.3 Tenant abstraction exists but is not wired

The codebase contains:

- immutable `TenantContext` with slug, database URL, storage prefix, enabled modules, and metadata;
- `TenantResolver` protocol for request or slug resolution;
- `SingleTenantResolver` that returns a cached `default` tenant using the global database URL;
- unit tests for context construction, immutability, metadata, resolver behaviour, and protocol conformance;
- a declared `tenant.resolved` event.

These classes are isolated under `app/core/tenancy`. No production request dependency, middleware, database session factory, scheduler, module processor, or storage factory currently consumes them. The event comment itself states that the first publisher belongs to a later phase.

This is a useful contract, not a working multi-tenant runtime.

Evidence: [`backend/app/core/tenancy`](../../backend/app/core/tenancy), [`backend/tests/test_tenancy_context.py`](../../backend/tests/test_tenancy_context.py), and [`backend/tests/test_tenancy_resolver.py`](../../backend/tests/test_tenancy_resolver.py).

### 7.4 Database connection management is single-tenant

`app.database` creates one module-level async engine from `settings.DATABASE_URL` and one module-level `async_sessionmaker`. The default pool configuration is:

- pool size 10;
- max overflow 20;
- timeout 30 seconds;
- recycle after 3,600 seconds;
- pre-ping enabled.

All normal `get_db()` dependencies use that factory. Startup module reconciliation, pending module processing, module mounting decisions, RBAC seeding, health checks, backup commands, and migrations also assume the configured database.

A database-per-tenant system therefore requires more than changing a URL. It needs a bounded engine registry, session dependency based on a trusted `TenantContext`, disposal/eviction, connection budgeting, secret rotation, error isolation, and control-plane fallback behaviour.

Evidence: [`backend/app/database.py`](../../backend/app/database.py) and [`backend/app/main.py`](../../backend/app/main.py).

### 7.5 Module system is database-global, not subscription-aware

Dentisflow's plugin system is mature for a modular self-hosted product:

- package entry-point discovery;
- persistent module state in `core_module`;
- operation logs and crash recovery;
- install/uninstall/upgrade processing;
- module-specific migrations;
- active-module router mounting and scheduled-job discovery;
- frontend layer composition.

The installed set is read at application boot from the one application database, and routers are mounted globally on that process. This is incompatible with arbitrary per-tenant physical router mounting at runtime.

For SaaS, distinguish:

- **code availability:** which module code is deployed in a stamp;
- **schema availability:** which module migrations exist in a tenant database;
- **commercial entitlement:** which tenant has purchased a module;
- **clinic configuration:** whether and how a clinic uses it;
- **request authorization:** whether the current user can access it.

A practical approach is to deploy a common compatible code superset per stamp, keep schemas forward-compatible, and enforce tenant entitlements at request/navigation/job boundaries. Module uninstall must not casually drop a SaaS customer's schema or data.

Evidence: [`backend/app/core/plugins/db_models.py`](../../backend/app/core/plugins/db_models.py), [`backend/app/core/plugins/processor.py`](../../backend/app/core/plugins/processor.py), and [`backend/app/core/plugins/loader.py`](../../backend/app/core/plugins/loader.py).

### 7.6 Storage is abstracted, but tenant isolation is incomplete

The media module has an asynchronous `StorageBackend` contract with local and S3-compatible implementations. Synchronous `boto3` calls are correctly moved to worker threads. Media document keys currently use:

```text
{clinic_id}/{patient_id}/{YYYY-MM}/{uuid}.{extension}
```

This provides clinic separation within one deployment, and database access to media records is clinic-filtered. It does not provide a subscription-level namespace if two tenant databases contain the same UUID, if keys are imported, or if a tenant is migrated between stamps.

The future invariant should be:

```text
{tenant_storage_prefix}/{clinic_id}/{domain}/{object_id-or-path}
```

Every key must be constructed by one tenant-aware service; callers should not concatenate raw paths. Bucket policies or credentials should limit blast radius where practical.

The backup guide also confirms that generated documents and migration-import files can remain on the local storage volume even when media uses S3. All file-producing modules must be inventoried before backend replicas become stateless.

Evidence: [`backend/app/modules/media/storage`](../../backend/app/modules/media/storage), [`backend/app/modules/media/service.py`](../../backend/app/modules/media/service.py), and [`docs/workflows/backup-restore.md`](../workflows/backup-restore.md).

### 7.7 Jobs, scheduler, and events are process-local

APScheduler is created as a global singleton in each backend process. Every mounted module contributes jobs, and the scheduler starts during FastAPI lifespan. There is no distributed lock, elected scheduler, or external job store visible in the implementation.

Running two backend replicas would therefore allow both replicas to execute the same periodic work. `max_instances` only constrains one scheduler process; it does not coordinate replicas.

The event bus is also an in-memory global singleton. It awaits handlers in-process and supports transactional handlers sharing the publisher's session. That is helpful for modular consistency but is not a durable cross-process message bus. Events disappear on process failure and are invisible to other replicas.

FastAPI `BackgroundTasks` and direct `asyncio.create_task` uses are likewise not durable work queues.

SaaS requirements:

- each job message carries `tenant_slug` or immutable tenant ID and, when applicable, `clinic_id`;
- workers resolve a tenant before opening a database session;
- idempotency keys protect external side effects;
- retries, poison/dead-letter handling, timeout, and observability are explicit;
- periodic scheduling is single-leader or externally scheduled;
- transactional outbox/inbox patterns are used where committed database state must reliably trigger asynchronous work.

Evidence: [`backend/app/core/scheduler.py`](../../backend/app/core/scheduler.py), [`backend/app/core/scheduling.py`](../../backend/app/core/scheduling.py), and [`backend/app/core/events/bus.py`](../../backend/app/core/events/bus.py).

### 7.8 Rate limiting and cache state do not scale across replicas

SlowAPI is configured without a shared Redis-style storage backend in the inspected code. Limits therefore apply per process. Two replicas can provide roughly twice a nominal limit, and restarts clear counters.

The backend has a few deliberate in-process `lru_cache` uses for static/discovery/configuration work, but no general shared cache. Any future tenant-aware cache must include tenant identity in every key and must define invalidation behaviour.

Redis libraries appearing inside `frontend/node_modules` are transitive frontend tooling and are not evidence of a configured Dentisflow backend Redis service.

### 7.9 Migrations are modular but not fleet-managed

Alembic discovers the main line and module version directories. `env.py` always replaces Alembic's URL with `settings.DATABASE_URL`; it does not accept a tenant URL override. The container entrypoint runs a single `python -m app.cli db upgrade` at boot.

This is a strong single-database foundation with good safety checks, but SaaS needs:

- an explicit and safely validated target database argument;
- a control-plane record of desired/current schema versions;
- migration batches, concurrency limits, retries, and audit history;
- expand/contract migrations that permit old and new app versions concurrently;
- canary tenants before broad rollout;
- a policy for failed tenants without blocking all healthy tenants;
- no automatic migration race from every application replica at boot.

Evidence: [`backend/alembic/env.py`](../../backend/alembic/env.py), [`backend/docker-entrypoint.sh`](../../backend/docker-entrypoint.sh), and [`backend/app/cli/db.py`](../../backend/app/cli/db.py).

### 7.10 Backups and disaster recovery are self-hosted foundations

The built-in backup command creates a custom-format PostgreSQL dump and an archive of local storage. The operator guide correctly requires off-host copies and monthly restore tests. It explicitly identifies missing point-in-time recovery and external S3 backup responsibilities.

For SaaS, add:

- automated encrypted backups for every tenant database;
- managed point-in-time recovery and WAL retention where supported;
- object versioning/replication and lifecycle rules;
- per-tenant restore to a new database without overwriting the current tenant;
- restore drills with recorded evidence;
- tenant-specific RPO/RTO by plan;
- control-plane backup and recovery independent from tenant databases;
- secret/key backup and rotation procedures.

Evidence: [`docs/workflows/backup-restore.md`](../workflows/backup-restore.md) and [`backend/tests/test_cli_db_backup.py`](../../backend/tests/test_cli_db_backup.py).

### 7.11 Observability and security have a useful base

Current strengths include:

- request IDs accepted/generated and returned to clients;
- clinic/user IDs attached to request log context after authorization;
- optional Sentry/GlitchTip error reporting;
- cautious trusted-proxy configuration;
- session/token revocation state;
- encrypted integration secrets in several modules;
- an activity journal module;
- public webhook signature verification and clinic resolution patterns;
- production-only secret validation and CSP support.

SaaS still requires:

- immutable internal tenant ID on logs, traces, metrics, events, jobs, and audit records;
- stamp/region/database identifiers that do not expose secrets;
- latency/error/saturation metrics by module and safe tenant cohort;
- audit of control-plane administrator actions and support impersonation;
- centralized secrets management and rotation;
- strict prevention of tenant IDs, database URLs, tokens, patient data, or message bodies entering telemetry;
- SLOs and alerts for API, worker queue, database pool, migrations, webhooks, email/SMS, and object storage;
- a formal threat model and penetration test before commercial launch.

Evidence: [`backend/app/core/log_context.py`](../../backend/app/core/log_context.py), [`backend/app/main.py`](../../backend/app/main.py), and [`SECURITY.md`](../../SECURITY.md).

### 7.12 Public endpoints and webhooks need explicit tenant resolution

Several integrations already resolve clinics from provider-owned identifiers or webhook paths and verify signatures, including WhatsApp, Razorpay, and telephony. These are valuable patterns because public callbacks cannot rely on a logged-in user's active clinic.

Under database-per-tenant SaaS, a clinic UUID alone may not identify which database to query. Public endpoints need a global, non-secret routing identifier or a control-plane lookup that maps provider account/key/path to a tenant before opening the tenant session. The mapping must be indexed, revocable, rate-limited, and avoid disclosing whether another tenant exists.

### 7.13 Organizations and branches are not first-class

The current schema represents clinics and memberships, not a parent organization with branches. A tenant can still contain several clinic rows, but there is no organization-level:

- ownership and administrators;
- shared patient policy;
- shared catalog or staff directory;
- consolidated reporting;
- transfer workflow;
- currency/exchange-rate policy;
- data-sharing consent model.

Do not add an organization table merely because SaaS is planned. First decide whether the commercial product sells one clinic, a clinic group, or both, and which data is shared. Tenant, organization, and clinic solve different problems.

## 8. Architecture options

| Option | Isolation | Operational cost | Fit for Dentisflow |
|---|---:|---:|---|
| Shared app + shared schema/database | Lowest | Lowest initially | Fastest, but makes every missed clinic filter a cross-customer risk and complicates per-tenant restore |
| Shared app + schema per tenant | Medium | Medium-high | Schema count and migrations become cumbersome; limited benefit over DB-per-tenant |
| Shared app + database per tenant on shared PostgreSQL clusters | High | Medium | **Recommended default**; reuses clinic row scoping and improves backup/move/delete boundaries |
| Dedicated stack per tenant | Highest | Highest | Reserve for regulated or premium customers |
| Hybrid/deployment stamps | Configurable | Medium-high | **Recommended long-term operating model**; pooled default plus dedicated exceptions |

The database-per-tenant recommendation does not mean one PostgreSQL server process per clinic. A managed PostgreSQL cluster can host many tenant databases within measured connection, storage, and operational limits. Large or sensitive tenants can later move to a dedicated cluster or stamp without changing the application's tenant contract.

## 9. Recommended target architecture

```mermaid
flowchart TB
    U[Users and integrations] --> G[Global edge / routing]
    G --> W[Shared stateless web/API replicas]
    W --> CP[(Control-plane DB)]
    CP --> R[Tenant resolver]
    R --> EP[Bounded tenant engine pool]
    EP --> T1[(Tenant DB A: clinics 1..n)]
    EP --> T2[(Tenant DB B: clinics 1..n)]
    W --> O[(S3-compatible storage\ntenant/clinic prefixes)]
    W --> Q[Durable queue/cache]
    Q --> K[Workers]
    K --> R
    M[Fleet migrator/provisioner] --> CP
    M --> T1
    M --> T2
```

### 9.1 Control-plane minimum model

The control plane should contain operational metadata, not patient/clinical data:

- immutable tenant ID and human-readable slug;
- lifecycle state: provisioning, active, suspended, migrating, failed, deleting;
- plan and feature entitlements;
- deployment stamp/region;
- database secret reference, not plaintext URL where possible;
- storage prefix and encryption/key reference;
- desired/current schema version;
- primary domain/subdomain and verified custom domains;
- created/suspended/deletion timestamps;
- provisioning/migration operation history;
- billing-customer reference and subscription state;
- support/audit metadata.

### 9.2 Tenant resolution rules

Resolution may use a platform subdomain, a verified custom domain, or a signed integration route. It must not trust a client-supplied tenant header unless a trusted edge removes and rewrites that header.

Recommended request order:

1. trusted edge determines canonical host/routing context;
2. tenant resolver reads cached control-plane metadata;
3. resolver rejects inactive or unknown tenants without opening a tenant DB;
4. tenant session factory obtains a bounded engine for that tenant;
5. authentication is verified in the correct tenant context;
6. clinic membership/permissions select the clinic inside that tenant;
7. logs and downstream operations carry both tenant and clinic identity.

### 9.3 Engine pool requirements

A naïve engine per tenant with the current pool size can exhaust PostgreSQL quickly. For example, 100 cached tenant engines at a base pool of 10 represent up to 1,000 base connections before overflow or replicas.

The engine registry needs:

- low per-tenant pool defaults derived from measured concurrency;
- a hard cap on cached engines;
- idle-time/LRU eviction with `dispose()`;
- single-flight engine creation;
- safe credential rotation;
- total connection budget across API replicas and workers;
- PgBouncer or managed pooling where appropriate;
- metrics for active/idle/waiting connections per stamp;
- circuit breaking/backoff for an unhealthy tenant database.

## 10. What can be reused and what must be built

### Reuse with limited adaptation

- clinic, membership, RBAC, and most clinic-scoped service methods;
- `TenantContext` and resolver protocol as a starting contract;
- module manifests and migration discovery;
- S3 storage backend;
- logging context and request IDs;
- backup CLI concepts and restore discipline;
- health endpoints, container images, and CI tests;
- signed public-link and webhook patterns;
- existing clinic-isolation test suites.

### Adapt substantially

- `get_db` and every place importing the global session factory;
- FastAPI lifespan database/module initialization;
- module installation and router/entitlement checks;
- Alembic target URL and migration command workflow;
- scheduler and background tasks;
- storage key construction;
- rate limiting and caches;
- frontend active-clinic transport and state keys;
- backup/restore tooling for tenant fleets;
- webhook routing.

### Build as new platform capabilities

- control-plane database and service;
- tenant provisioning/deprovisioning workflow;
- tenant domain and integration routing registry;
- engine registry and secret provider;
- durable queue and worker runtime;
- distributed cache/rate limiting;
- fleet migration controller;
- SaaS plan, subscription, entitlement, trial, suspension, and billing logic;
- stamp/region placement and tenant move tooling;
- SaaS operations console, audit trail, dashboards, alerts, and incident runbooks.

## 11. Phased roadmap

### Phase 0 — Product and isolation decisions

Deliverables:

- decide tenant, organization, and clinic commercial meanings;
- choose whether one login can cross tenants;
- decide default tenant URL pattern and custom-domain policy;
- choose pooled database-per-tenant as default or document another decision in an ADR;
- define data residency, RPO/RTO, support access, retention, and deletion rules;
- inventory every file-producing module and external integration;
- define immutable tenant-ID propagation rules.

Exit condition: architecture ADRs and invariants are approved before runtime refactoring.

### Phase 1 — Complete and harden multi-clinic behaviour

Deliverables:

- explicit active-clinic request contract;
- clinic switcher;
- permission calculation for the selected clinic;
- attach an existing user to another clinic safely;
- namespace or invalidate all clinic-sensitive frontend state;
- cross-clinic negative tests for every module and event handler;
- decision and implementation for organization/group behaviour, only if required.

Exit condition: a user can switch authorized clinics without stale UI data or permission leakage.

### Phase 2 — Wire the tenant runtime while preserving self-hosting

Deliverables:

- request-scoped tenant dependency;
- single-tenant mode remains the default for self-hosting;
- tenant-aware session factory and bounded engine registry;
- removal of direct global session-factory use from request/job paths;
- tenant-aware storage prefix service;
- tenant identity in logs/events/jobs;
- tests with at least two separate PostgreSQL databases proving isolation;
- SSR and API tests for host-to-tenant resolution.

Exit condition: the same application process safely serves two tenant databases in tests.

### Phase 3 — Control plane and provisioning

Deliverables:

- control-plane schema/service;
- idempotent tenant create, retry, suspend, resume, and delete state machine;
- database and storage-prefix provisioning;
- initial migrations and bootstrap administrator;
- encrypted secret references;
- domain/subdomain verification;
- operation audit records and an internal operator interface.

Exit condition: a tenant can be provisioned and retried without manual database editing.

### Phase 4 — Distributed work and entitlements

Deliverables:

- durable queue and worker deployment;
- one coordinated periodic scheduler or external schedules;
- transactional outbox for reliability-critical events;
- shared rate-limit/cache backend with tenant-prefixed keys;
- plan and feature entitlement checks;
- webhook routing through the control plane;
- idempotency and retry policies for external side effects.

Exit condition: multiple API and worker replicas do not duplicate scheduled or external work.

### Phase 5 — Fleet migrations, HA, and operations

Deliverables:

- batched/canary fleet migrator;
- backward-compatible expand/contract release policy;
- managed PostgreSQL HA and tested failover;
- PITR, object versioning, per-tenant restore, and restore drills;
- SLOs, dashboards, alerts, on-call and incident runbooks;
- load, soak, failure, noisy-neighbour, and connection-exhaustion tests;
- tenant move between clusters/stamps.

Exit condition: a failed tenant DB or stamp does not take down unrelated tenants, and recovery is measured.

### Phase 6 — Commercial and enterprise capabilities

Deliverables:

- subscriptions, invoices, trials, grace periods, suspension, and entitlement synchronization;
- usage metering only where commercially necessary;
- data export/deletion and retention automation;
- dedicated tenant/stamp offering;
- region placement/data residency;
- compliance evidence and contractual controls.

## 12. Required validation strategy

### 12.1 Tenant isolation

- two tenant databases with intentionally colliding clinic/patient UUIDs;
- host A can never read, update, delete, search, report, export, or download tenant B data;
- unknown/suspended tenant fails before tenant database access;
- public links and webhooks resolve only their owning tenant;
- storage keys and signed URLs cannot cross tenant prefixes;
- jobs and events cannot fall back to a default tenant when identity is absent.

### 12.2 Multi-clinic isolation

- users can act only in clinics where they have membership;
- permissions change with the active clinic;
- switching clears or rekeys all client state;
- aggregates, reports, exports, and indirect relationships always include clinic scope;
- event handlers preserve the originating clinic.

### 12.3 Engine and failure behaviour

- concurrency does not create duplicate engines for a tenant;
- LRU/idle eviction disposes connections;
- total connections remain within budget under many mostly idle tenants;
- one unavailable database does not exhaust global worker/API capacity;
- rotated credentials recover without a process restart;
- control-plane outage behaviour is defined and tested.

### 12.4 Jobs and replicas

- multiple API replicas do not duplicate periodic jobs;
- worker retries are idempotent;
- poison messages are isolated;
- queue payloads always carry tenant identity;
- deployment during work preserves or safely retries messages.

### 12.5 Migrations and rollback

- old app + expanded schema and new app + expanded schema both work;
- canary failure stops the batch without damaging healthy tenants;
- migration resumption is idempotent;
- tenant schema version is observable;
- database restore followed by forward migration is rehearsed.

### 12.6 Performance and capacity

- API and database latency by tenant cohort;
- connection-pool wait and exhaustion tests;
- many-idle-tenant engine churn;
- large-tenant noisy-neighbour tests;
- queue backlog recovery;
- media upload/download and S3 failure behaviour;
- backup duration and restore time against plan RPO/RTO.

## 13. Decisions still required

1. Does one commercial subscription contain one clinic or multiple clinics by default?
2. Is an organization/branch hierarchy required, or are grouped clinics enough initially?
3. Can one user identity belong to multiple tenants, and if so where is global identity stored?
4. What is the canonical routing mechanism: subdomain, path, custom domain, or a combination?
5. Which regions and data-residency commitments are required?
6. Which tenants qualify for a dedicated database cluster or complete stamp?
7. What are the target RPO, RTO, availability SLO, retention, and deletion windows per plan?
8. Which modules are commercial entitlements, and is disabling a module reversible without deleting data?
9. Which managed provider will operate PostgreSQL, object storage, queue/cache, secrets, and observability?
10. What are the expected tenant count, active users, peak requests, storage growth, and background-job volume for years one and two?
11. Does the current project license permit the intended hosted commercial offering and distribution model? Obtain legal confirmation rather than relying on engineering interpretation.

## 14. Immediate next steps before implementation

1. Approve or revise this inventory.
2. Write ADRs for tenant/clinic/organization boundaries, database isolation, identity scope, routing, and module entitlement.
3. Produce a data-flow and threat model, including public webhooks and support access.
4. Measure current connection and workload behaviour to set engine-pool budgets.
5. Create an exhaustive inventory of database session creation, storage writes, background work, caches, and public routes.
6. Convert Phase 1 and Phase 2 into small, testable implementation issues.
7. Build a two-database automated isolation test harness before building the control plane.

Do not begin with billing pages or a tenant signup form. First make the data plane capable of proving that a resolved tenant controls database, storage, jobs, cache keys, and observability context end to end.

## 15. Evidence index

| Subject | Primary repository evidence |
|---|---|
| Tenant contract | [`backend/app/core/tenancy`](../../backend/app/core/tenancy) |
| Database/session factory | [`backend/app/database.py`](../../backend/app/database.py) |
| Application lifecycle | [`backend/app/main.py`](../../backend/app/main.py) |
| Clinic/user/RBAC models | [`backend/app/core/auth/models.py`](../../backend/app/core/auth/models.py) |
| Clinic context | [`backend/app/core/auth/dependencies.py`](../../backend/app/core/auth/dependencies.py) |
| Frontend clinic state | [`frontend/app/composables/useClinic.ts`](../../frontend/app/composables/useClinic.ts) |
| Module persistence | [`backend/app/core/plugins/db_models.py`](../../backend/app/core/plugins/db_models.py) |
| Migrations | [`backend/alembic/env.py`](../../backend/alembic/env.py) |
| Scheduler | [`backend/app/core/scheduler.py`](../../backend/app/core/scheduler.py) |
| Event bus | [`backend/app/core/events/bus.py`](../../backend/app/core/events/bus.py) |
| Media storage | [`backend/app/modules/media/storage`](../../backend/app/modules/media/storage) |
| Backup/restore | [`docs/workflows/backup-restore.md`](../workflows/backup-restore.md) |
| Existing tenancy ADR | [`docs/adr/0012-multi-tenancy-brief.md`](../adr/0012-multi-tenancy-brief.md) |
| Existing tenancy guide | [`docs/technical/multi-tenancy.md`](multi-tenancy.md) |
| Multi-clinic investigation | [`docs/superpowers/specs/2026-11-19-multi-clinic-organizations-investigation.md`](../superpowers/specs/2026-11-19-multi-clinic-organizations-investigation.md) |
| Deployment | [`docker-compose.prod.yml`](../../docker-compose.prod.yml) |

## 16. External architecture references

- [Microsoft: Architectural approaches for a multitenant solution](https://learn.microsoft.com/en-us/azure/architecture/guide/multitenant/approaches/overview)
- [Microsoft: Tenancy models to consider](https://learn.microsoft.com/en-us/azure/architecture/guide/multitenant/considerations/tenancy-models)
- [Microsoft: Deployment and configuration approaches](https://learn.microsoft.com/en-us/azure/architecture/guide/multitenant/approaches/deployment-configuration)
- [Microsoft: Storage and data approaches](https://learn.microsoft.com/en-us/azure/architecture/guide/multitenant/approaches/storage-data)
- [Microsoft: Deployment Stamps pattern](https://learn.microsoft.com/en-us/azure/architecture/patterns/deployment-stamp)
- [AWS SaaS Lens: Silo, pool, and bridge models](https://docs.aws.amazon.com/wellarchitected/latest/saas-lens/silo-pool-and-bridge-models.html)
- [PostgreSQL: Row security policies](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)
- [PostgreSQL: High availability, load balancing, and replication](https://www.postgresql.org/docs/current/high-availability.html)

