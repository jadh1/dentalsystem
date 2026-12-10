# Future SaaS owner dashboard and commercial control plane

> **PROGRAM STATUS: DEFERRED — NOT AUTHORIZED FOR IMPLEMENTATION**
>
> This is an evidence-based future architecture specification only. It does
> not authorize a SaaS owner dashboard, platform administration,
> white-labeling, subscription management, entitlement enforcement, tenant
> provisioning, commercial billing, or any related implementation.
>
> The existing Dentisflow core-system repair, completion, production-readiness
> and full verification program remains the only active program. No work from
> this specification may begin until that program is complete, the product
> owner explicitly authorizes a future phase, and this specification is fully
> revalidated against the repository state that exists at that time.

**Document type:** future cross-cutting architecture specification

**Evidence snapshot:** working tree based on commit `f43f125d`, reviewed
2026-12-09. Unrelated concurrent core-repair changes were preserved and were
not treated as part of this documentation change.

**Implementation authority:** none

**Required next action:** after this documentation pass, stop this
investigation and return to the existing core-system repair program.

## 1. Classification and authority

| Marker | Meaning |
|---|---|
| **VERIFIED EXISTING** | Directly confirmed in current code, configuration or tests. |
| **CONFIRMED LIMITATION** | Directly confirmed missing, partial or incompatible with the future use case. |
| **PROPOSED FUTURE ARCHITECTURE** | A bounded direction for later evaluation; not approved. |
| **ALTERNATIVE** | A viable competing approach that remains open. |
| **APPROVAL REQUIRED** | A product, legal, commercial, security or operational decision engineering must not make implicitly. |
| **FUTURE IMPLEMENTATION REQUIREMENT** | A requirement only if its future program is explicitly authorized. |

Repository documents are evidence, not infallible truth. Where older
documentation disagrees with current source, this specification records the
drift and uses current code to describe existing behavior. Historical ADRs
remain historical; superseded ADRs are not revived here.

## 2. Preserved scope correction and findings

An earlier pass of this investigation placed organization management,
multiple clinic locations, custom departments, employee assignment, tenant
isolation, location switching, and location-scoped custom permissions here.
**That was wrong — all of that is base-system scope** and now lives in
`BASE_SYSTEM_FINDINGS.md` (B1–B7) and `BASE_SYSTEM_REPAIR_PLAN.md` Phase 2.
A clinic business that operates several locations, with departments and
staff assigned to them, is a base-system capability every customer may need
— it is not specific to Dentisflow operating a platform of such customers.

**This file's scope is now narrow and specifically commercial/platform:**

- Platform administration — an operator role that spans *across* customer
  organizations, distinct from any customer's own multi-location structure.
- Commercial provisioning — bringing a new customer organization onto the
  platform.
- Subscriptions and commercial entitlements — what a customer is entitled to, and
  enforcement of it.
- Trials.
- Hosting billing — what Dentisflow charges a customer for running their
  instance/data, as opposed to what a customer's own clinic charges its
  patients (billing/invoicing is already a base-system module and is
  unaffected by this).
- Centralized customer management — an operator's view across all customer
  organizations on the platform.

### Relevant findings carried forward

- **C1 — No platform-admin / cross-clinic super-admin role exists.** The
  base system has no concept of an actor who operates across customer
  organizations rather than within one.
- **C2 — No commercial multi-tenant SaaS layer.** No control-plane/data-
  plane split, no provisioning, billing, or metering layer independent of
  the running application. This is distinct from — and sits architecturally
  above — the now-implemented organization/location base-system model; it does
  not require that model to be rebuilt, only to remain underneath it.

### Original future scope notes — preserved, not approved

Whatever the eventual dashboard looks like, it will need: a platform-admin
identity model kept strictly separate from any customer organization's own
admin/owner role (no platform operator action may be indistinguishable from,
or perform as, a customer-level action without being explicitly scoped as
platform-level); a customer-organization-as-tenant model that sits above the
base system's own organization/location model (a platform customer may *be*
one base-system `Organization`, but the platform's provisioning/billing
relationship to that organization is not the same thing as the
organization's own internal location/department structure); and commercial
subscription/entitlement enforcement that never leaks into, or depends on, a
customer's own RBAC or custom-role configuration.

The current repository substantially implements the organization hierarchy
and its switching/RBAC surfaces. The platform findings C1 and C2 remain valid.

No implementation may begin until the existing core-system program is fully
complete, explicit future authorization is recorded, and this specification
has been revalidated.

## 3. Verified current architecture

### 3.1 Organization, clinic and department hierarchy

**VERIFIED EXISTING**

- `Organization` is a first-class core model above physical clinic locations.
  Single-location setup transparently creates one organization and clinic. See
  [`core/auth/models.py`](../../backend/app/core/auth/models.py).
- `Clinic.organization_id` links real migrated clinics to an organization.
  The production migration enforces this even though the ORM annotation stays
  nullable for legacy `Base.metadata.create_all()` tests.
- `Department` is optional and clinic-scoped. It groups staff but is not an
  independent authorization boundary.
- `OrganizationMembership` and `ClinicMembership` are separate. Organization
  membership does not silently grant clinic row access.
- Clinic membership remains the dominant row-level operational boundary and
  may optionally reference a department.
- Organization member administration exists for `org_admin` and
  `org_reporting_viewer`, including last-active-admin protection. See
  [`router_organizations.py`](../../backend/app/core/auth/router_organizations.py).

**CONFIRMED LIMITATION**

- Organization administration accepts an already-existing user; no
  organization-only invitation/signup flow exists.
- An organization is a customer-side hierarchy, not a SaaS subscription,
  database-routing tenant, billing account or deployment unit.
- No organization custom-role CRUD exists beyond current system roles.

### 3.2 Tenant contract, database and session management

**VERIFIED EXISTING**

- `TenantContext` distinguishes database isolation from clinic row isolation
  and carries slug, DB URL, storage prefix, enabled modules and metadata. See
  [`core/tenancy/context.py`](../../backend/app/core/tenancy/context.py).
- `TenantResolver` defines request- and slug-based resolution.
- `SingleTenantResolver` returns one cached `default` tenant from the global
  `DATABASE_URL`. This is a useful self-hosting seam, not a multi-tenant
  runtime.
- The runtime creates one module-level SQLAlchemy async engine and one
  sessionmaker from `settings.DATABASE_URL`; `get_db()` always uses them. See
  [`database.py`](../../backend/app/database.py).
- Pool pre-ping, recycling, bounded pool/overflow and request-scoped
  commit/rollback exist for that engine.

**CONFIRMED LIMITATION**

- Tenant resolution is not wired into `get_db()`, authentication, lifespan,
  storage, jobs, migrations or public integrations.
- No request selects among physical database engines.
- `TENANT_RESOLVED` exists as an event type but no production path was found
  using it to control a session.
- `TENANT_SLUG` and `TENANCY_MODE` described in older documentation do not
  exist in current configuration.

### 3.3 Tenant isolation, RBAC and switching

**VERIFIED EXISTING**

- Clinic context authenticates, validates active membership, requires explicit
  selection when multiple clinics exist and binds clinic/user log context.
- Organization context resolves only through organization membership.
- Clinic and organization authorization use distinct dependencies:
  `require_permission` and `require_org_permission`.
- Role scope prevents clinic and organization roles from being interchanged.
- RBAC is database-backed and clinic-aware, with privilege-escalation,
  organization-isolation and cross-replica tests.
- Many modules have cross-clinic negative tests and foreign-ID validation.
- The frontend has real clinic and organization switching. `useClinic` and
  `useOrganization` hard-reload after a switch to destroy stale scoped state.
- `useApi` supplies active `clinic_id` and `organization_id` on authenticated
  requests.

**CONFIRMED LIMITATION**

- These controls isolate rows inside one configured database; they do not
  select a SaaS tenant database.
- A platform permission cannot safely be another wildcard in clinic RBAC; that
  would collapse separate trust domains.

### 3.4 Nuxt UI and design-system reuse

**VERIFIED EXISTING**

- The frontend uses Nuxt 4, Vue 3, Nuxt UI, Tailwind and TypeScript.
- Shared layout, navigation, composables, permissions, responsive shell,
  forms, tables, cards, modals, badges, skeletons and i18n are reusable.
- Navigation is assembled from active module layers and permission-filtered.
- The organization-members screen demonstrates organization administration
  using the same design system.
- SSR-compatible state and the authenticated `useApi` pattern are reusable.

**CONFIRMED LIMITATION**

- Current layout/login pages load static `/branding/logo-icon.svg` assets and
  do not resolve tenant branding before SSR. See
  [`layouts/default.vue`](../../frontend/app/layouts/default.vue).
- Clinic `logo` and `brand_color` support documents/communications but are not
  a complete tenant white-label shell.
- No owner route group, owner layout or platform navigation exists.

### 3.5 Modules and entitlement compatibility

**VERIFIED EXISTING**

- Module manifests provide dependencies, permissions, Nuxt layers, events,
  tools, scheduled jobs and per-module Alembic branches.
- `core_module` persists installed state; install/upgrade/uninstall and
  backup-before-uninstall exist.
- Active modules mount routers and jobs at startup. See
  [`core/plugins`](../../backend/app/core/plugins/).
- Module role grants merge into RBAC and navigation is permission-filtered.

**CONFIRMED LIMITATION**

- Active state/router mounting is process/database-wide, not dynamic per
  commercial tenant request.
- `TenantContext.modules_enabled` is descriptive, not enforced.
- No entitlement, trial, subscription or `require_entitlement` code exists.
- ADR 0049's entitlement proposal was never implemented and is superseded by
  ADR 0050. It is historical input only.

### 3.6 Integration foundations

**VERIFIED EXISTING**

- Notifications is a clinic-scoped multichannel gateway with consent,
  templates, durable outbox/audit, retry/backoff, email and WebPush. WhatsApp
  and SMS can register adapters. See
  [`notifications/CLAUDE.md`](../../backend/app/modules/notifications/CLAUDE.md).
- Kapso/WhatsApp has encrypted clinic-owned and centrally managed credentials,
  HMAC verification, provider account/phone staging, durable inbound events,
  idempotency, `FOR UPDATE SKIP LOCKED` claiming and retention/redaction.
  Current webhook resolution uses provider-owned `phone_number_id`, never a
  caller-provided clinic ID.
- Copilot/OpenRouter has per-clinic provider/model settings, encrypted own-key
  override, deployment-key fallback, monthly token/cost limits and row-lock
  protection. Shared platform usage is not exposed as a clinic's usage.
- SMS has settings, encrypted credentials, provider registry, patient opt-in
  and daily caps. Only a non-delivering log provider ships.
- Telephony has vendor-neutral signed ingress, per-clinic secrets, call logs,
  caller matching and events; no PBX/vendor connector ships.
- Calendar sync has one-way Google/Microsoft OAuth architecture,
  per-user/per-clinic connections, encrypted tokens and durable mapping/outbox
  records. External HTTP is mocked in tests.

**CONFIRMED LIMITATION**

- Public integration resolution occurs inside the one global database and
  cannot select a physical tenant DB.
- Managed Kapso lacks complete clinic-facing central-connect UI, commercial
  quota/accounting and live multi-organization E2E proof.
- Managed OpenRouter limits are not commercial entitlements or SaaS metering.
- Real SMS delivery and PBX adapters are absent.
- Calendar OAuth is not verified here as a portable live-production guarantee.
- Production Compose does not forward all supported Kapso/calendar settings.

### 3.7 Jobs, events and replica behavior

**VERIFIED EXISTING**

- Active modules register jobs into one in-process `AsyncIOScheduler`.
- The event bus is in-process with inline handlers and an opt-in same-session
  transactional contract, useful for atomic intra-database behavior.
- Notifications, calendar and Kapso demonstrate durable inbox/outbox and
  `SKIP LOCKED` patterns worth preserving.
- Login rate limiting is PostgreSQL-backed and atomic across replicas; older
  documentation calling it in-process is stale.

**CONFIRMED LIMITATION**

- Every API replica starts its own scheduler; `max_instances` is process-local.
- The generic event bus is neither durable nor cross-process.
- Some task wrappers import global `async_session_maker` and cannot resolve a
  tenant.
- Existing pollers are not a complete tenant-aware queue, dead-letter or
  coordinated scheduling system.

### 3.8 Storage, backup and recovery

**VERIFIED EXISTING**

- Media supports local and S3-compatible storage through a common interface.
- Current media paths are clinic-prefixed.
- `db backup` produces a PostgreSQL custom dump and local-storage archive,
  validates failures, prunes retention and warns that S3 needs provider-side
  protection.
- The runbook requires off-host copies and records a successful disposable
  restore drill that found and corrected real defects. See
  [`backup-restore.md`](../workflows/backup-restore.md).

**CONFIRMED LIMITATION**

- Callers construct relative paths; storage does not enforce a tenant prefix
  at one chokepoint.
- Equal clinic/object UUIDs in two tenant DBs could collide in a shared bucket.
- Recovery is whole-deployment/self-hosting oriented: no fleet policy,
  per-tenant PITR, restore-to-new-DB, independent control-plane recovery or
  plan-specific RPO/RTO.
- The runbook's explicit PostgreSQL version has drifted from current production
  Compose; its matching-client principle remains valid.

### 3.9 Deployment and domains

**VERIFIED EXISTING**

- Production is one PostgreSQL, backend, frontend and Caddy with named volumes.
- Caddy fronts one `PUBLIC_URL` and can obtain a certificate for that site.
- The backend entrypoint migrates the one configured database at startup.
- Containers, health endpoints, CI and error-tracking hooks are reusable.

**CONFIRMED LIMITATION**

- One `PUBLIC_URL` is not a custom-domain registry or tenant router.
- There is no domain verification, takeover protection, certificate
  authorization/renewal/revocation state or canonical-host policy.
- Startup migration is not a fleet migrator and can race across replicas.
- There are no deployment stamps, managed failover, regional placement,
  tenant queue or noisy-neighbor controls.

### 3.10 Existing customer migration

**VERIFIED EXISTING**

- `migration_import` provides DPMF validation, preview, explicit mappings,
  idempotency, clinic scoping, binary-media handling and service hydration.
- It suppresses triggered bulk notifications and does not trust payload clinic
  IDs as authorization.

**CONFIRMED LIMITATION**

- It is a clinic-data importer, not a tenant provisioner/database mover.
- It uses a FastAPI background task; partial data remains after failure and
  rollback relies on backup restoration.
- No general source connector catalog, cutover coordinator, reconciliation
  approval or tenant-to-tenant move exists.

## 4. Confirmed platform gaps

The following are absent and must not be presented as partially implemented
merely because related clinic concepts exist:

1. Platform operator identity, membership and authorization.
2. Control-plane database and tenant catalog.
3. Pre-authentication host/domain-to-tenant resolution.
4. Tenant-aware engine/session registry and storage namespace enforcement.
5. Idempotent provision/retry/suspend/resume/migrate/delete lifecycle.
6. SaaS plans, trials, subscriptions, commercial invoices and grace periods.
7. Commercial entitlements independent from RBAC.
8. Tenant branding profiles and runtime shell branding.
9. Custom-domain and certificate lifecycle management.
10. Provider identifiers routed to tenant before data-plane access.
11. Durable tenant-aware queue and coordinated schedules.
12. Fleet/canary migrations and deployment-stamp management.
13. Managed per-tenant backup/PITR/restore and control-plane recovery.
14. SaaS SLOs, alerts, incident runbooks and controlled support access.
15. A commercial migration program beyond the DPMF import engine.

## 5. Proposed principles — not decisions

These are **PROPOSED FUTURE ARCHITECTURE** principles:

1. Preserve the working data plane: current clinic services, RBAC, module
   contracts, UI, adapters, backup concepts and tests wherever boundaries hold.
2. Tenant is not clinic: tenant is commercial/database isolation;
   organization is customer administration; clinic is operational location.
3. Resolve tenant before any data-plane session, user/public-link/webhook
   lookup or job.
4. Separate platform and customer authority; no platform wildcard in clinic
   RBAC.
5. Keep SaaS subscription billing separate from clinic patient billing.
6. Entitlement answers whether a customer bought a capability; RBAC answers
   whether a user may act. Both may be required.
7. Disable without deleting: subscription changes must not uninstall modules
   or drop customer data.
8. Reuse the Nuxt/FastAPI stack and shared packages; do not create an
   unrelated dashboard stack.
9. Store no clinical content in the control plane.
10. Every message carries immutable tenant identity; missing identity fails
    closed and never defaults to `default`.
11. Support access is explicit, scoped, time-bound, visible and audited.
12. Preserve self-hosted single-tenant mode unless explicitly retired.

## 6. Alternatives that remain open

### 6.1 Isolation model

| Alternative | Advantages | Risks/trade-offs | Status |
|---|---|---|---|
| Shared DB/shared schema | Lowest initial cost; current filters reusable | Highest cross-customer blast radius; hard restore/delete | **ALTERNATIVE — not approved** |
| Schema per tenant | Namespace isolation in one cluster | Complex migrations/pooling; limited restore benefit | **ALTERNATIVE — not approved** |
| DB per tenant on shared clusters | Strong restore/move/delete boundary; services reusable | Tenant engines, connection budgets, fleet migrations required | **ALTERNATIVE — previously recommended, not approved** |
| Dedicated stack per tenant | Maximum isolation/customization | Highest cost and fleet complexity | **ALTERNATIVE — possible premium/regulatory tier** |
| Hybrid deployment stamps | Pooled default plus movable exceptions | Requires mature routing/fleet operations | **ALTERNATIVE — possible long-term model** |

### 6.2 Other open alternatives

- Control plane in one strongly separated FastAPI process, a separate service
  from the same repository, or a separate deployable using shared packages.
- Tenant-local identities, global linked identity, or federated identity.
- Owner route group in the existing Nuxt app, separately deployed frontend
  using shared packages, or a separate Nuxt app in the same workspace.
- Shared object bucket with enforced prefixes, bucket-per-tenant, or hybrid.
- Central scheduler, external schedules producing queue work, or distributed
  scheduling with leases/fencing.
- Platform subdomain only or verified custom domains.
- Provider invoice-of-record or internal commercial ledger synchronized to a
  provider.
- Live import or staged snapshot/cutover for customer migration.

“Same backend” should mean maximum reuse of code and conventions, not one
undifferentiated session or authorization domain.

## 7. Proposed future conceptual architecture

Everything in this section is **PROPOSED — NOT APPROVED**.

```mermaid
flowchart TB
    U[Customer users and integrations] --> E[Trusted edge/domain routing]
    P[Platform operators] --> O[Owner UI/platform API]
    E --> R[Tenant resolver]
    O --> CP[(Control-plane DB)]
    R --> CP
    R --> ER[Bounded tenant engine registry]
    ER --> D1[(Tenant DB A)]
    ER --> D2[(Tenant DB B)]
    E --> API[Shared data-plane API replicas]
    API --> ER
    API --> S[Object storage: tenant/clinic prefixes]
    API --> Q[Durable tenant-aware queue]
    Q --> W[Workers]
    W --> ER
    F[Fleet provisioner/migrator] --> CP
    F --> D1
    F --> D2
```

### 7.1 Control-plane boundary

The control plane would store operational/commercial metadata, never patient
clinical content:

- immutable tenant ID/slug and lifecycle state;
- organization/customer and billing references;
- plan, trial, grace, subscription and entitlement state;
- region, deployment stamp and placement policy;
- database secret reference rather than plaintext URL where practical;
- storage namespace/encryption reference and schema versions;
- canonical subdomain and verified custom domains;
- branding profile and provider-routing identifiers;
- safe capacity aggregates and operation history;
- platform audit and support-access records.

Tenant-to-organization cardinality is **APPROVAL REQUIRED**.

### 7.2 Request resolution and engine registry

A proposed request order is:

1. Trusted edge determines canonical host and removes untrusted routing
   headers.
2. Resolver looks up host/signed integration route in a bounded control-plane
   cache.
3. Invalid lifecycle state fails before data-plane DB access.
4. Engine registry obtains a bounded sessionmaker for immutable tenant ID.
5. Authentication runs in the correct tenant identity context.
6. Existing organization/clinic membership and RBAC select internal scope.
7. Logs, metrics, jobs, events, storage and providers carry tenant plus clinic.

Client query/header values must not be the primary selector. If DB-per-tenant
is approved, the engine registry needs low pools, hard engine/connection caps,
LRU/idle disposal, single-flight creation, credential rotation, managed
pooling where needed, circuit breaking and safe metrics.

### 7.3 Platform authentication and authorization

Platform identities require their own membership/role/permission model. They
must not receive clinic `admin` or organization roles. Candidate permissions
would separately gate tenant lifecycle, commerce, domains/branding,
fleet/backups, support sessions and audit.

High-risk actions require least privilege, step-up authentication, reason and
append-only audit. Identity location/provider is **APPROVAL REQUIRED**.

Support access, if approved, is read-only by default, reasoned, approved,
scoped, expiring, customer-visible and never an indistinguishable customer
session.

### 7.4 Owner UI reuse

A future owner surface could use the current Nuxt design system with a
dedicated platform layout and route boundary:

- overview of safe tenant/subscription/operation metrics;
- customers/tenants, placement, domains, lifecycle and capacity;
- provisioning/migration operation state and retry;
- plans, trials, subscriptions, invoices, credits/refunds and dunning;
- effective entitlements and audited overrides;
- branding/domain verification and certificate status;
- versions, migrations, backups, queues, health and tenant moves;
- provider ownership, safe status, quotas and cost controls;
- support sessions, security audit, legal hold and export/delete state.

This information architecture does not authorize pages.

### 7.5 Subscription management versus patient billing

Current billing, payments, treasury and reports belong to the customer
clinic's operational and patient-finance domain and must remain unchanged.
Future SaaS commerce would require separate tables, permissions, routes/events,
invoice/tax responsibility, provider references, reports and webhook state.

Patient payments must never alter subscription state. Subscription webhooks
must never create patient payments. Clinic finance permissions must not expose
platform invoices, and platform billing permissions must not grant patient
invoice access.

Trial, grace, suspension, refund, tax, invoice-of-record and nonpayment rules
are **APPROVAL REQUIRED**. Nonpayment must never automatically delete clinical
data; restrictions must preserve legally required access/export/retention.

### 7.6 Entitlements

A future effective-access check may be:

```text
tenant lifecycle active
AND commercial entitlement allows capability
AND organization/clinic membership is valid
AND user permission allows action
```

The module manifest remains the code/dependency/schema catalog. Entitlements
would consistently gate navigation, endpoints, jobs, integrations and tools
without unmounting routers or uninstalling schema. Entitlement grain and
fail-open/fail-closed/outage behavior are **APPROVAL REQUIRED**; ADR 0049's
historical fail-open proposal is not accepted here.

### 7.7 Provisioning and lifecycle

Provisioning would be a durable idempotent state machine, not a long HTTP
request. Candidate steps: reserve tenant/slug; validate commercial state;
select stamp/region; allocate DB/storage/secrets; migrate; create organization,
clinic and admin invitation; apply plan/brand defaults; register domain and
provider routes; health-check; activate.

Every step must safely retry/resume and audit. Suspend, resume, migrate,
export and delete need equivalent state machines. Deletion must handle legal
hold, retention, providers, backups and a defined recovery window.

### 7.8 White-label inheritance

Preserve clinic branding for clinic documents/communications. Do not overload
it into every platform concern. Proposed inheritance:

```text
platform default -> tenant/customer override -> clinic document override
```

Tenant brand could include display name, light/dark/full/icon logos, favicon,
colors, login treatment, sender policy, contact links and permitted
attribution. Resolve brand from trusted host before SSR with tenant-keyed
caches. Runtime CSS variables and stored assets avoid per-customer builds.

MIME/size validation, safe SVG handling, contrast/accessibility and cache
isolation are requirements. Fields, inheritance, email identity, attribution
and plan eligibility are **APPROVAL REQUIRED**.

### 7.9 Domains and certificates

A future registry would track tenant/hostname/type/canonical state, ownership
challenge, DNS readiness, certificate lifecycle, redirects, cookie policy,
audit and quarantine/removal. It must prevent takeover after disconnect/delete
and authorize certificates only after current ownership proof.

Wildcard subdomains, on-demand TLS and provider-managed certificates remain
alternatives requiring infrastructure approval.

### 7.10 Integration routing and ownership

Provider-owned identifiers must map to immutable tenant before a data-plane
session opens: Kapso customer/phone, telephony endpoint key, OAuth state,
SMS/email account/webhook, public link route and future subscription provider
account.

Reuse current adapters, encryption, HMAC, consent, outbox/inbox, retry and
`SKIP LOCKED`; add tenant context/durable delivery at boundaries rather than
rewrite provider logic.

For Kapso, OpenRouter, email, SMS, telephony and calendar, **APPROVAL REQUIRED**
decisions include platform-funded vs customer-owned credentials, rotation,
quotas/costs/overage, provider hierarchy, cleanup, reseller/subprocessor terms
and safe usage visibility. No provider model is selected here.

### 7.11 Jobs and events

Keep same-session events for atomic intra-tenant consistency. External effects
and periodic work would use a tenant-aware durable queue with immutable tenant
and clinic IDs, idempotency, transactional outbox where needed, fair/bounded
scheduling, dead-letter isolation, coordinated schedules, restart safety and
no fallback to `default`.

### 7.12 Storage, backup and recovery

A proposed shared key contract is
`{tenant_id}/{clinic_id}/{domain}/{object}`, enforced by one tenant-aware
storage service. Isolated buckets/credentials remain an alternative.

Future recovery would need encrypted backups per tenant DB, managed PITR/WAL,
object versioning/replication, restore into a new DB, independent control-plane
recovery, approved RPO/RTO, secret-reference recovery, recorded drills and
tenant export/deletion evidence. Current backup tooling is a foundation, not a
complete SaaS recovery system.

### 7.13 Deployment, scaling and fleet migrations

A future stamp could group stateless web/API replicas, workers, poolers,
managed DB clusters, storage and regional edge. Tenants should be movable
without changing their public contract.

Fleet migration must be separate from ordinary app boot and support visible
desired/current schema, expand/contract compatibility, canaries, bounded
batches, pause/resume/retry, failure isolation, post-checks and explicit
rollback/forward-fix policy.

Capacity must be measured: tenant count, users, peak traffic, connections,
storage/media growth, queues, integrations, backups and large-tenant behavior.

### 7.14 Existing-customer migration

DPMF can remain a data-plane import engine inside future onboarding. It is not
the control plane. Alternatives include validated live import, staged
snapshot/reconciliation/cutover, supported-source adapters and DB moves between
stamps.

Each approved migration needs source inventory, preview/mapping approval,
integration suppression, reconciliation totals, sampled validation,
idempotent retry, rollback/cutover criteria and recorded acceptance. Supported
sources and guarantees are **APPROVAL REQUIRED**.

## 8. Security, privacy and legal boundaries

### 8.1 Future security requirements

If authorized, the following become **FUTURE IMPLEMENTATION REQUIREMENTS**:

- threat-model tenant resolution, domains, platform auth, support, webhooks,
  queues, storage and deletion;
- resolve tenant before auth/data-plane access;
- keep platform and customer permissions mutually non-substitutable;
- use managed secret references, rotation and log/telemetry exclusion;
- exclude DB URLs, tokens, messages and patient identifiers from telemetry;
- immutably audit all platform mutations/support sessions;
- require webhook signature, replay protection, idempotency and rate limits;
- define encryption, security testing and incident response before launch;
- honor legal hold, retention and backup expiry in export/delete.

### 8.2 Privacy and compliance

Current compliance documentation does not claim HIPAA certification and
requires DPAs, retention review, encrypted backups and cloud-processing review.
A platform adds processor/subprocessor obligations: jurisdiction review,
records of processing, provider inventory, breach workflow, data-subject
operations and residency commitments.

The control plane and owner dashboard should not store or display patient
content. Operational aggregation must be minimized and reviewed for side
channels.

### 8.3 Commercial rights

ADR 0050 records closed-source status but also unresolved lineage/rights
fact-finding. Closed-source status does not itself prove commercial rights.
Before commercial authorization: establish chain of title; inventory
dependency/dataset/model/standards-content licenses; review provider reseller
and subprocessor terms; define customer contracts/DPA/SLA/data exit; and review
country healthcare, invoicing and communications rules.

This document makes no legal conclusion and does not revive superseded ADR
0004 or ADR 0049.

## 9. Product approval register

Every item requires explicit recorded approval.

| Decision | Required answer |
|---|---|
| Program authorization | Is core repair/verification complete, and is commercial work authorized? |
| Tenant model | One subscription per organization, multiple organizations, or another unit? |
| Isolation | Shared schema, schema-per-tenant, DB-per-tenant, dedicated or hybrid? |
| Identity | Tenant-local, global, federated; can one login cross tenants? |
| Platform auth/support | Identity provider, MFA/step-up, approval, support scope/expiry/visibility? |
| UI packaging | Same Nuxt deploy, separate deploy with shared packages, or separate app? |
| Routing/domains | Subdomain/path/custom domain; trusted edge and certificate provider? |
| Branding | Inheritance, attribution, sender domains, customization and plans? |
| Entitlements | Module/feature/limit grain, outage semantics, grace and overrides? |
| Commerce | Provider, invoice/merchant of record, tax, refunds, dunning, suspension? |
| Integrations | Platform-funded vs customer-owned, quotas, overage and cleanup? |
| Regions/residency | Launch regions, transfers, dedicated eligibility? |
| Reliability | SLO, RPO/RTO, retention, PITR and restore commitments? |
| Providers | DB, pooler, queue/cache, storage, secrets, edge, observability? |
| Migration | Sources, cutover, reconciliation, rollback and guarantees? |
| Data lifecycle | Export, legal hold, deletion delay, backup expiry, cleanup? |
| Legal gate | Chain of title, content rights, provider terms, DPAs and jurisdiction review complete? |

Silence or implementation convenience is not approval.

## 10. Future sequence and gates — not an active roadmap

### Gate 0 — revalidation and decisions

Re-audit the then-current repository; close or refresh the approval register;
approve ADRs for tenant/isolation/identity/routing/entitlement/support/lifecycle;
complete threat/data-flow/legal review. **Without explicit authorization,
stop.**

### Future phase 1 — data-plane proof

Reconfirm RBAC/switching; inventory every DB session, storage write, public
route, event and job; build a two-physical-DB isolation harness with colliding
IDs; preserve self-hosted behavior.

### Future phase 2 — tenant runtime

Potential deliverables would include trusted host resolution, a bounded
engine/session registry, tenant-aware storage/log/event/job context and public
integration routing.

### Future phase 3 — control plane and provisioning

Potential deliverables would include control-plane schema/API, platform
RBAC/audit, idempotent lifecycle, domain and secret-reference foundations.

### Future phase 4 — durable work and integrations

Potential deliverables would include tenant-aware workers/schedules, provider
routing/ownership, entitlement boundaries and cross-replica idempotency/dead
letters.

### Future phase 5 — owner UI and white label

Potential deliverables would include owner layout/screens using the existing
design system, runtime branding/domains and support/operations surfaces.

### Future phase 6 — subscriptions

Potential deliverables would include the approved provider/ledger,
plans/trials/grace/invoices/refunds/dunning and commercial reporting isolated
from patient finance.

### Future phase 7 — fleet reliability and launch evidence

Potential deliverables would include fleet migrations, HA, PITR, tenant
restore/move, SLOs, incident runbooks and load/failure/security/compliance
evidence. Code completion never implies launch approval.

## 11. Comprehensive future acceptance criteria

These apply only to a later authorized implementation.

### 11.1 Routing and database isolation

- Two tenant DBs with colliding organization/clinic/user/patient/provider/object
  IDs cannot cross-resolve.
- Tenant resolves before any data-plane session.
- Forged host/header/query/OAuth/webhook selectors cannot change tenant.
- Invalid lifecycle state never falls back to `default`.
- Engine single-flight, caps, eviction and rotation work under load.
- One failed tenant DB does not exhaust global capacity.
- Self-hosted single-tenant behavior remains compatible.

### 11.2 Authorization and support

- Platform roles cannot satisfy clinic/org permissions and vice versa.
- Organization membership alone does not grant clinic access.
- Permission/entitlement changes converge across replicas within an approved
  bound.
- Support records requestor, approver, reason, scope, start, expiry and every
  action; the customer sees a banner.
- Destructive/high-value actions require step-up protection.

### 11.3 Frontend and branding

- Owner UI meets responsive/accessibility standards without tenant workflow
  regressions.
- SSR resolves trusted-host brand before render.
- HTML/state/assets/favicon/email/PDF identity never cross tenants.
- Platform/tenant/clinic inheritance is deterministic.
- Asset validation, SVG safety and contrast rules are enforced.
- Clinic/org switches retain stale-state isolation.

### 11.4 Modules and entitlements

- Entitlement never substitutes for RBAC.
- Navigation, APIs, jobs, tools and integrations agree on effective state.
- Expiry/revocation does not drop schema/data.
- Grace/overrides are reversible and audited.
- Control-plane outage follows an approved policy.

### 11.5 Provisioning and lifecycle

- Every step retries without duplicate resources; partial failure is visible
  and recoverable.
- Activation waits for schema/admin/routing/health gates.
- Suspension preserves approved access/export/retention.
- Resume does not duplicate jobs/integrations.
- Stamp migration is resumable with atomic routing cutover.
- Delete honors legal hold, retention, backups and provider cleanup.

### 11.6 Commercial separation

- Platform subscription data is unreachable through patient billing
  permissions/reports.
- Patient payments cannot change subscription status; subscription webhooks
  cannot create patient payments/invoices.
- Provider events are verified, idempotent and reconciled.
- Trial/grace/dunning/refund/credit/override changes are audited.
- Tax/invoice responsibility matches approved jurisdictions/contracts.

### 11.7 Integrations

- Kapso, OpenRouter, email, SMS, telephony and calendar secrets never leak
  across tenants or into logs.
- Every inbound provider event resolves tenant before DB access.
- Signature/replay/OAuth/idempotency survives retry and replica concurrency.
- Shared-provider totals are never presented as one tenant's usage.
- Credential rotation and provider cleanup are isolated, idempotent and audited.

### 11.8 Jobs and events

- Durable messages carry immutable tenant and required clinic identity.
- Missing or invalid tenant identity fails closed.
- Replicas do not duplicate periodic/external work.
- Retries are idempotent; poison work is isolated and recoverable.
- Same-session transactional guarantees remain for atomic flows.
- Deploy/restart preserves durable work and fairness prevents starvation.

### 11.9 Storage, backup and recovery

- Identical object IDs in separate tenants yield disjoint keys/policies.
- Signed URLs cannot cross prefixes.
- One tenant restores into a new DB without overwriting another.
- DB/documents/media/integration config/secret references are recovered.
- PITR/object versioning/control-plane recovery meet approved RPO/RTO.
- Drills record timing, reconciliation and failures.
- Export/deletion is evidenced end to end.

### 11.10 Domains and certificates

- Verification prevents takeover/stale reassignment.
- Certificates issue only after current ownership proof.
- Renewal/failure/revocation/redirect state is observable.
- Cookies, CORS, CSRF and OAuth redirects work for approved domains.
- Removed domains cannot route to retained data.

### 11.11 Customer migration

- Preview/mapping/reconciliation is approved before cutover.
- Historical import suppresses unintended external sends.
- Retry is idempotent and foreign IDs cannot select another tenant.
- Financial/patient/appointment/document/media totals and samples reconcile.
- Partial failure follows approved rollback/restore.
- Acceptance and source-of-truth cutover are recorded.

### 11.12 Scale, security and compliance

- Load covers many idle tenants, peaks, large tenants, connection exhaustion,
  queue backlog and media throughput.
- Noisy-neighbor and one-tenant-failure isolation are demonstrated.
- Canary failure stops later migrations without harming healthy tenants.
- Failover, restore and tenant moves are rehearsed.
- Threat/security/penetration review covers platform auth, routing, domains,
  webhooks, support and deletion.
- DPAs, processor inventory, retention, breach and data-subject procedures meet
  approved jurisdictions.
- Chain of title and dependency/content/provider rights are documented before
  commercial launch.

## 12. Documentation drift found in this review

Related files are not modified by this bounded task:

- `saas-readiness-investigation.md` says organizations and clinic switching
  are missing; both now exist.
- It says clinic selection may default to the first membership; current code
  requires explicit selection when multiple memberships exist.
- It describes rate limiting as in-process; login limiting is PostgreSQL-backed.
- `multi-tenancy.md` calls the tenancy scaffold pending and references settings
  that do not exist; the scaffold exists but is not wired to sessions.
- ADR 0048 describes `X-Organization-Id`; current code uses an
  `organization_id` query parameter.
- ADR 0049 is superseded by ADR 0050 and no entitlement code was implemented.
- Backup runbook PostgreSQL version wording differs from current production
  Compose, although its matching-client principle remains valid.
- Environment-specific integration credentials/live behavior are not portable
  production proof.
- Compliance status must be revalidated before commercial claims.

This drift is recorded for future revalidation, not authorization to edit
those artifacts during the current repair program.

## 13. Mandatory revalidation before implementation

Before opening a future implementation issue:

1. Re-read this document and every evidence source against the then-current
   commit.
2. Re-inventory models, sessions, public routes, storage, jobs, events,
   credentials and deployment topology.
3. Reconcile the documented drift.
4. Confirm core repair, production-readiness and full verification sign-off.
5. Reconfirm commercial rights and provider terms.
6. Convert approved choices into new ADRs; never rewrite history.
7. Refresh threat/data-flow/capacity assumptions and acceptance matrix.
8. Obtain explicit authorization naming the first bounded future phase.

If repository, product, law, provider or deployment assumptions changed, this
specification must be revised before implementation.

## 14. Primary evidence index

- Hierarchy/RBAC: [`models.py`](../../backend/app/core/auth/models.py),
  [`dependencies.py`](../../backend/app/core/auth/dependencies.py),
  [`router_organizations.py`](../../backend/app/core/auth/router_organizations.py),
  [ADR 0048](../adr/0048-organization-scoped-rbac-extension.md).
- Tenancy/database: [`core/tenancy`](../../backend/app/core/tenancy/),
  [`database.py`](../../backend/app/database.py),
  [`multi-tenancy.md`](./multi-tenancy.md),
  [`saas-readiness-investigation.md`](./saas-readiness-investigation.md).
- Frontend: [`default.vue`](../../frontend/app/layouts/default.vue),
  [`useClinic.ts`](../../frontend/app/composables/useClinic.ts),
  [`useOrganization.ts`](../../frontend/app/composables/useOrganization.ts),
  [`useApi.ts`](../../frontend/app/composables/useApi.ts),
  [`OrganizationMembersPage.vue`](../../frontend/app/components/settings/pages/OrganizationMembersPage.vue).
- Modules/events/jobs: [`core/plugins`](../../backend/app/core/plugins/),
  [`core/events`](../../backend/app/core/events/),
  [`scheduler.py`](../../backend/app/core/scheduler.py),
  [ADR 0019](../adr/0019-transactional-event-handlers.md),
  [ADR 0020](../adr/0020-install-state-gates-runtime.md).
- Integrations: [`notifications/CLAUDE.md`](../../backend/app/modules/notifications/CLAUDE.md),
  [`whatsapp_kapso/CLAUDE.md`](../../backend/app/modules/whatsapp_kapso/CLAUDE.md),
  [`copilot/CLAUDE.md`](../../backend/app/modules/copilot/CLAUDE.md),
  [`sms_gateway/CLAUDE.md`](../../backend/app/modules/sms_gateway/CLAUDE.md),
  [`telephony/CLAUDE.md`](../../backend/app/modules/telephony/CLAUDE.md),
  [`calendar_sync/CLAUDE.md`](../../backend/app/modules/calendar_sync/CLAUDE.md).
- Storage/recovery/migration: [`media/storage`](../../backend/app/modules/media/storage/),
  [`backup-restore.md`](../workflows/backup-restore.md),
  [`migration_import/CLAUDE.md`](../../backend/app/modules/migration_import/CLAUDE.md).
- Deployment/security/legal: [`docker-compose.prod.yml`](../../docker-compose.prod.yml),
  [`Caddyfile`](../../Caddyfile),
  [`compliance-posture.md`](./compliance-posture.md),
  [ADR 0050](../adr/0050-closed-source-no-public-license-grant.md).

## 15. Stop condition

After this file passes documentation validation:

- do not implement any item in this specification;
- do not create schemas, migrations, modules, routes, pages or deployment
  changes from it;
- do not treat the proposed phases as the active roadmap;
- return to the existing Dentisflow core-system repair and verification
  program.

**Final status: DEFERRED — NOT AUTHORIZED FOR IMPLEMENTATION.**
