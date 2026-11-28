# Phase 2 — Multi-Tenant Foundation and Durable Execution

Status: **Section 8 (Phase 1 dependencies) implemented and verified.
Architecture decisions for Sections 2 (Organization/Location) and
patient-sharing are approved (Option A / controlled org-level sharing —
see "Architecture decisions — RESOLVED" below). Implementation is
proceeding batch-by-batch per the approved 10-batch sequence.**

**Batch 2 (Organization/Department schema foundation): COMPLETE.** Its
first regression run surfaced a confirmed test-infrastructure defect
(two concurrent pytest sessions racing one shared database) — found,
permanently repaired, and verified with real concurrent/crashed-session
evidence (see "Test infrastructure root cause and permanent repair"
below) — plus one confirmed, genuine Batch 2 regression (`ClinicContext`
assuming every caller passes a full ORM `Clinic`), repaired at root
cause and re-verified. The full-suite re-run in the now-uncontaminated
environment finished clean: every one of its 60 failures + 7 errors is
classified (pre-existing defect family, diff-scope-unrelated, or the two
newly-investigated UTC-midnight test flakes — see "Batch 2 closure"
below for the complete accounting). Batches 3–10 are not started. Each
batch is completed and verified before the next begins.

Nothing in this document has been implemented, committed, pushed, deployed,
or activated against any production configuration.

---

## Section 8 — Phase 1 dependencies: CLOSED

All four, implemented and verified this pass:

1. **Outlook `transactionId`** — verified via Microsoft's own current
   documentation (not the originally-checked, insufficient surface of
   caller-defined IDs and extension filtering): the `Event` resource has a
   real, documented `transactionId` property whose stated purpose is
   exactly client-retry dedup. Implemented (`supports_transaction_id`
   capability flag, passed through on create). **Disclosed, not claimed
   verified**: Microsoft's docs state the purpose but not the exact retry
   response contract — not empirically tested against a live account.
2. **Calendar-selection-change reconciliation** — new migration
   `calsync_0002` (`synced_calendar_id` column), new dispatcher branch that
   deletes the stale event from the *old* calendar and re-creates against
   the *new* one, never updates in place. **Precondition gap disclosed**:
   no existing endpoint lets a user change a connection's selected
   calendar after initial connect — this reconciliation logic is
   defensive/forward-looking, verified in isolation via a test that
   constructs the precondition directly; a complete closure also requires
   whatever future feature adds calendar-switching to mark affected
   mappings `pending` when it does.
3. **Manual-review resend safety** — re-verified: `resolve_manual_review`'s
   `confirmed_not_sent_requeued` path keeps the original `channel`
   unchanged (tested explicitly), never attempts a different one, and is
   row-locked + status-rechecked against concurrent resolution.
4. **`notif_0009` migration** — executed upgrade → downgrade → re-upgrade
   against a disposable, throwaway Postgres container (not `db`, not
   `db_test` — spun up and torn down specifically for this check), with an
   existing-shaped row present throughout. Confirmed: columns appear with
   correct types and nullability, downgrade cleanly drops them without
   touching existing rows, re-upgrade is idempotent. Container destroyed
   after verification.

Full before/after evidence for all four: this document's companion,
`BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md`, is not re-duplicated here — see its
Part 6 for the detailed record this builds on.

**Self-correction, disclosed rather than hidden**: an earlier verification
command in this pass (`pytest ... | tail -N`, checking the piped command's
exit code) silently masked a real `AttributeError` introduced by this
pass's own `FakeAdapter` change (missing `supports_transaction_id` default).
Caught by re-running without the exit-code-masking pipe and reading the
actual pytest summary line, not by assuming prior success. Fixed, and the
full `calendar_sync` suite (74 tests) now passes with the exit code read
directly rather than through a pipe.

---

## Sections 2–7, 9 — design for approval

### Why these are not implemented this pass

Sections 2 (organization/location schema), 3 (tenant isolation across 13
subsystems), 5 (RBAC completion + security gates), 6 (durable event
architecture), 7 (durable scheduler architecture), and 9 (licensing
foundation) are each independently substantial — multi-week efforts at the
rigor this engagement has held to throughout (real migrations tested
against real data shapes, adversarial cross-tenant tests, genuine
concurrency verification, not mocked happy paths). Section 2 in particular
is explicitly flagged by the authorization itself as needing upfront
documentation before any irreversible schema decision — this section does
that, and stops there pending your review.

### Section 2 — Organization and multi-location: design options

**Current state, confirmed by inspection (not re-investigated — carried
forward from the prior pass's findings):** `Clinic` is a single flat
entity; no `Organization`, `Location`, or `Department` model exists;
`ClinicMembership` already permits one user to hold memberships at more
than one clinic (unique on `clinic_id, user_id`, not on `user_id` alone);
every clinical/financial model's tenancy is `clinic_id` row-filtering, with
no exceptions found in the modules read this engagement.

**The irreversible decision this needs resolved before any migration is
written:** what does a `Clinic` row *become*?

| Option | Shape | Patient-ownership implication | Migration risk |
|---|---|---|---|
| **A — Clinic becomes Location** | `Organization` is new, sits above; every existing `Clinic` row gets an `organization_id` (one `Organization` per existing clinic, 1:1, auto-created); `Clinic` is renamed/aliased to `Location` in spirit, keeping its table and FK target unchanged for every dependent model | Patients keep their existing `clinic_id` ownership unchanged — a patient belongs to a *location*, not automatically to every location in the organization. Cross-location patient sharing becomes an explicit, separate grant, not a byproduct of this migration. | **Lowest** — no existing FK, no existing query, no existing permission check needs to change. Every one of the ~61 modules' `clinic_id` filtering stays correct unchanged. |
| **B — Clinic becomes Organization** | Existing `Clinic` rows are reinterpreted as `Organization`s; a new `Location` table is added underneath, and every patient/clinical/financial FK would need to move from `clinic_id` to a new `location_id` | Patients would need to be re-owned to a specific new `Location` row created under their existing `Clinic`(now-Organization) — an irreversible, one-time data migration touching every tenant-scoped table in the system. | **Highest** — every one of the ~61 modules' `clinic_id`-filtered queries, every permission check, every migration-safety test needs re-auditing against the new column. The exact class of risk `CLAUDE.md`'s own "multi-tenancy (mandatory)" rule exists to prevent. |

**Recommendation: Option A.** It is the only one that doesn't require
touching the ~61 modules' existing `clinic_id` contract, which is the
single most load-bearing assumption in the entire codebase (per-row
filtering, enforced by convention across every query, checked nowhere
centrally — see Section 3 below). Option A's `Organization` is purely
additive: one new table, one new nullable-then-backfilled FK column on
`Clinic`, zero changes to any of the ~61 modules' own tables or queries. A
multi-location organization is then simply "more than one `Clinic` row
sharing an `organization_id`" — which `ClinicMembership`'s existing
multi-membership capacity already half-supports today (the gap is the
missing switcher UI, already identified in the prior pass as B6/B10/B12).

**Departments, under Option A:** a new, optional `Department` table scoped
to one `Clinic` (location), nullable FK from `ClinicMembership` (an
employee's membership may optionally reference a department). Per the
explicit instruction, a department must never implicitly grant data
access — it is a grouping/filtering convenience for staff
scheduling/reporting, not a new authorization boundary; the authorization
boundary stays `clinic_id` (location), with department as an additional,
optional narrowing a permission check *may* consult, never a widening one.

**Patient sharing across locations — explicit policy question, not
assumed:** under Option A, a patient owned by Location X is NOT visible at
Location Y by default, even within the same organization. Three policy
options, needing your decision before any UI/permission work begins:

1. **No cross-location sharing** (simplest, safest default) — a patient
   seen at one location is invisible at another; a multi-location
   organization re-registers the same person as a new patient per
   location if they're seen at both. Matches today's behavior exactly
   (today there is no cross-clinic visibility at all), so this is the
   zero-new-risk option.
2. **Explicit per-patient sharing grant** — a staff action at the owning
   location explicitly shares a specific patient to specific other
   locations in the same organization; audited, revocable.
3. **Organization-wide patient visibility by default** — any location in
   the organization can see any patient owned by any other location in
   it. Simplest for genuinely multi-site single-patient-record clinics,
   but the largest change to the existing privacy/authorization model and
   the one most likely to surprise an organization that didn't expect it.

**No recommendation offered on 1 vs. 2 vs. 3** — this is a product/business
decision about what multi-location customers actually need, not a
technical one; flagged for your explicit choice per the authorization's own
instruction not to let this be "an accidental consequence of organization
membership."

### Section 3 — Tenant isolation: audit plan (not yet executed)

The 13 named subsystems (DB queries/mutations, API endpoints, background
jobs, event handlers, notifications, calendar connections, file/media
access, reports/exports, search, cache keys, AI integrations, webhooks,
public access tokens) each need a **targeted adversarial test** — a request
scoped to Organization/Location X attempting to read or write
Organization/Location Y's data, asserting a 403/404, not merely asserting
the happy path returns the right data. This is a real, bounded, countable
piece of work (one or more adversarial tests per subsystem per the modules
that touch it) that becomes buildable **once Section 2's schema decision is
approved** — writing these tests against a schema that doesn't exist yet
would be exactly the "mocked happy path" this engagement has repeatedly
rejected as insufficient evidence.

**Centralized enforcement, where the existing architecture supports it**:
`get_clinic_context` (already the single dependency every endpoint in the
codebase uses to resolve the acting clinic) is the existing centralization
point — extending it to also resolve and validate an
organization/location scope, rather than inventing a parallel mechanism, is
the right reuse per the standing "preserve existing architecture" instruction.
Where it does *not* reach (background jobs, event handlers, which construct
their own sessions and re-derive `clinic_id` from the row being processed,
not from a request) — this is already each handler's own existing pattern
(confirmed in the Phase 1 closure pass's handler census), extended to also
carry/validate the organization/location scope rather than replaced.

### Section 5 — RBAC completion: plan

Already-established facts (carried forward, not re-investigated): the
custom-role backend (`core/auth/router_roles.py`, `/api/v1/roles`) is 100%
built and tested (24/24); `RBAC_FROM_DB` defaults off (ADR 0024); the
missing piece has always been the frontend UI (B19, already built in Phase
1's closure) plus the two explicit security/migration gates E5 named:
`tests/test_rbac_database_parity.py` passing against production-shaped
data, and a security review of `has_permission_in_clinic`/
`has_permission_for`'s dispatch logic under real custom-role data.

**New requirements this authorization adds, not yet built:**
administrator-lockout prevention (a role edit/revocation must never leave
a clinic with zero members holding `admin.*` or equivalent), permission-
escalation prevention (a custom role must never be assignable with
permissions its creator doesn't themselves hold), audit history (who
changed which role/permission, when — a new, additive table, same shape as
this pass's own `notif_0009` resolution-audit columns), and permission-
cache invalidation (if any caching layer exists between a permission check
and the DB — not yet confirmed either way; needs inspection before
assuming it's needed at all). **Organization/location scope for custom
roles is blocked on Section 2's schema decision** — a role scoped to "this
location only" needs `Location` to exist first.

### Section 6 — Durable event architecture: design

Already-established (Phase 1 closure pass, not re-investigated): 87 handler
registrations across 23 modules, 54 own-session, 42 of those in
`patient_timeline` alone — the concentrated, real risk. The design
(already stated in the prior pass, restated here as this authorization's
explicit target): a durable-dispatch mode on the event bus, reusing the
outbox pattern already proven twice (`notifications`, `calendar_sync`) —
a durable event-log row committed in the *publisher's own transaction*,
drained by a scheduled sweep with the same `FOR UPDATE SKIP LOCKED` claim
pattern, built once and applied first to `patient_timeline`'s handlers.
**Not yet implemented** — this is real, additive schema work (a new event-
log table) that deserves its own dedicated pass with its own tests, not a
few hours folded into an already-large session.

### Section 7 — Durable scheduler architecture: design

Already-established (Phase 1 closure pass): of 14 scheduled jobs, 5 already
use the proven row-claim pattern safely, 1 needs a one-line `skip_locked`
addition, `budget`'s 3 jobs and `copilot`'s digest need the pattern
extended to them, `imaging_viewer`'s filesystem job needs its own
file-claim atomicity check. **The copilot digest's own concurrency
dependency is already closed** (Phase 1 closure pass, §3: the
`AgentSession.session_metadata['dedup_key']` check, verified via a real
double-invocation test) — disclosed again here as not fully atomic (no DB
constraint backs it), which this authorization's "durable database-backed
execution identity and atomic enforcement" instruction would resolve
properly: a real column + unique index on `core.agents`, scoped carefully
against every other module that creates agent sessions (shared
infrastructure, not copilot's alone to change unilaterally) — not yet
built, correctly flagged as a Phase 2 dependency in the prior pass and
still open.

### Section 9 — Licensing and entitlement foundation: design sketch

Minimal, additive, deliberately NOT a commercial-feature build (no
dashboard, no purchasing, no payment processing, per the explicit
exclusion): an `Entitlement` concept — organization-scoped, naming an
enabled module or feature flag and its state (trial/active/expired) —
sitting beside, not replacing, the existing per-module `installable`/
`auto_install` manifest mechanism. This needs Section 2's `Organization`
model to exist first (an entitlement belongs to an organization, not a
single clinic/location), so it is sequenced after, not implemented here.

**Third-party licensing verification, explicitly requested, genuinely
open**: whether Dentisflow's BSL 1.1 license and each integrated provider's
terms of service (Resend, Kapso, OpenRouter, a to-be-selected SMS/telephony
provider, Google and Microsoft's own API terms of service for the OAuth
applications now being prepared) permit the intended white-label resale
model has **not** been legally reviewed in this engagement — flagged as
requiring a real legal review, not something I can verify or attest to
through code inspection.

### Section 10 — Integration architecture: preserved, confirmed

Recorded as direction, not implemented this pass (no provider purchase, no
production credential, no new integration code beyond what Phase 1's
closure pass already built for Google/Outlook's existing abstraction):
Google and Microsoft via platform OAuth app + per-employee authorization
(the credentials now being prepared, local-dev-only, are consistent with
this); Kapso as the WhatsApp provider (onboarding explicitly paused,
per your note, pending Meta Business Portfolio creation — no action
taken); Resend as the proposed default email provider (not yet
implemented — Phase 1's `BASE_SYSTEM_REPAIR_PLAN.md` Phase 5 already
scoped this, unchanged); OpenRouter for AI (already live); SMS/telephony
provider selection still open, explicitly not pre-empted (consistent with
the standing instruction not to assume Twilio or any other specific
vendor).

---

## What this authorization did NOT do, explicitly

- No `Organization`/`Location`/`Department` table was created.
- No existing `Clinic`, patient, or membership data was migrated or
  reinterpreted.
- No tenant-isolation adversarial tests were written (blocked on the
  Section 2 decision above).
- No RBAC activation, lockout-prevention, or audit-history code was
  written.
- No durable event-log table or scheduler-claim migration beyond what
  Phase 1's closure pass already built (copilot digest's dedup check) was
  written.
- No entitlement/licensing table was created.
- No production domain was configured, no OAuth application was
  published, no provider was purchased or activated.

---

## Batch 1 — Baseline and architectural verification (COMPLETE)

Per the approved implementation sequence, item 1. Verification only — no
schema change, no migration, no code change in this batch. Findings below
either confirm the Section 2 design above is safe to build, or sharpen it
where verification surfaced something the design-stage pass didn't know.

### Exact existing schema, confirmed by direct inspection

- **`Clinic`** (`core/auth/models.py:20`): `tax_id` has **no uniqueness
  constraint at all** today (plain `String(20)` column) — two clinics can
  already share a tax_id. Moving billing identity to `Organization` later
  breaks nothing that exists.
- **`User.email`** is globally unique (not per-clinic) — a user is already
  a platform-wide identity, not clinic-scoped. Multi-location staff
  assignment (Section 1) needs no change to `User` at all, only to
  `ClinicMembership`.
- **`ClinicMembership`**: unique on `(clinic_id, user_id)`, not on
  `user_id` alone — **one user already can hold memberships at more than
  one clinic today**; the only missing piece is surfacing it (the
  switcher), confirmed unchanged from the design-stage pass.
- **`Role`**: unique on `(clinic_id, name)` — roles are already
  clinic-scoped. Organization-level roles (Section 4) need a parallel
  scope, not a replacement: either a nullable `organization_id` alongside
  the existing `clinic_id` on the same table (one row is scoped to
  *either* a clinic *or* an organization, never both), or a second table.
  Decided in Batch 6 (RBAC), not here — flagged now because it's the kind
  of thing that's cheaper to decide before Batch 2's migration lands than
  after.
- **`Patient`** (`modules/patients/models.py:26`): `clinic_id` is a plain
  indexed FK, **no uniqueness constraint ties patient identity to
  anything** — no `(clinic_id, national_id)`, no `(clinic_id, email)`, no
  existing dedup/matching logic of any kind. This is the single most
  important finding for Section 2, below.
- **Table count**: exactly **58 tables** carry a `clinic_id` column
  (counted directly, not estimated from "~61 modules" — module count and
  table count are different numbers; this is the real migration
  blast-radius figure for Section 3).

### Authentication/authorization context, confirmed by direct inspection

`get_clinic_context` (`core/auth/dependencies.py:119`) is the single,
already-centralized dependency every endpoint uses. Two findings that
change how Section 3 should be built:

1. **It already does the right thing for `clinic_id`**: it takes
   `clinic_id` as a plain, client-suppliable parameter, then validates it
   against the *current user's real memberships* before trusting it
   (`next((m for m in memberships if m.clinic_id == clinic_id), ...)`) —
   403 otherwise. The "never trust a client-supplied id without
   validating" requirement is **already met for `clinic_id` today**.
   Extending this to `organization_id`/`location_id` means adding the
   same validated-membership pattern here, not inventing a new one.
2. **The first-clinic assumption exists on the backend too, not only in
   the frontend.** This dependency's own docstring: *"If clinic_id is not
   provided, uses the user's first clinic."* The prior pass only found
   this in `useClinic.ts`'s `fetchClinic()` — this is a second, more
   foundational instance of the same defect, and it's the one that
   actually matters: fixing only the frontend switcher while this backend
   default remains would still silently resolve to "first clinic" for
   any request that omits the parameter (e.g. a background job, a
   webhook, a stale client). Section 3's "eliminate first-clinic
   assumptions" must close this one specifically, not just the UI.
3. The JWT access token carries no `clinic_id`/tenant claim — context is
   resolved fresh, per request, from the DB. No token redesign is needed
   to add organization/location context.

### Migration dependencies

Core branch head is `0010_clinic_logo.py` — a new organization-foundation
migration chains as `0011_organization_foundation.py` on the same core
branch (not a new module branch — `Organization`/`Location` are core
identity concepts, same tier as `Clinic`/`User`, per ADR 0001's module-vs-core
split).

### Section 2 refined: patient-sharing is safe, but needs one new
primitive — not a 58-table retrofit

**Verification conclusion: the approved direction is not unsafe and not
materially more complex than documented — but it does need a specific new
mechanism, stated precisely here rather than left implicit.**

Because `Patient` has zero existing identity constraints to migrate around
(no unique natural key, no existing matching logic), there is nothing to
break by changing what "owns" a patient. The requirement that's genuinely
new is "explicitly authorized access across locations without touching
every one of the 58 `clinic_id`-scoped tables" — and the right-sized
answer is **one new grant table, not a blanket retrofit**:

- `Patient` keeps its existing `clinic_id` column meaning exactly what it
  means today — **the patient's home/registering location, preserving
  provenance** (the explicit requirement) — but is additionally tagged
  with the `organization_id` of that clinic's organization (denormalized,
  set once at write time, never recomputed), making "all patients in this
  organization" a simple, efficient, already-indexed query.
- A new table, `PatientLocationAccess` (`patient_id`, `clinic_id`,
  `granted_by_user_id`, `granted_at`, `scope` — e.g. `treatment` vs
  `read_only`, `revoked_at` nullable) is the **only** new authorization
  primitive. A location only sees a patient whose home `clinic_id`
  differs from its own if an explicit, revocable, audited row exists here
  — satisfying "no automatic unrestricted access," "explicitly
  authorized," and "record cross-location access... in the audit
  journal" directly, without changing the other 57 tables' own
  `clinic_id` filtering at all.
- **Appointments, invoices, payments, treatment plans — every one of the
  other 57 tables — keep filtering on their own `clinic_id` exactly as
  today, unchanged.** A patient treated at a second, authorized location
  gets a *new* appointment/invoice/treatment-plan row owned by *that*
  location's `clinic_id` — satisfying "preserve location-specific
  appointments, invoices, payments" and "no duplicate patient creation"
  simultaneously: one `Patient` row, many location-owned operational
  records pointing at it, exactly like one `Patient` already has many
  `Appointment` rows today.
- **Consolidated organization reporting** reads across all `clinic_id`s
  sharing an `organization_id` — a new, explicitly organization-scoped
  permission (Section 4), not a side effect of the grant table above (an
  org-level report is administrative aggregation; `PatientLocationAccess`
  is clinical access — kept as two separate concerns per "enforce
  clinical confidentiality independently of administrative access").
- **No auto-merge, confirmed as the design, not merely avoided**: a new
  patient registered at a second location starts as a **distinct**
  `Patient` row by default (same as today, since nothing currently
  recognizes "this is the same person" at all) unless a staff member with
  the right permission explicitly links/grants access — never inferred
  from matching name, phone, or email, exactly as required.

This is additive — one new table, one new denormalized column on
`Patient` — and touches none of the other 57 `clinic_id`-scoped tables'
own schema. Proposed for Batch 3 (patient identity and controlled
sharing), after Batch 2 (organization/location foundation) lands.

---

## Architecture decisions — RESOLVED

1. **Section 2's Clinic→Organization/Location shape**: **Option A**,
   approved — Organization as the authoritative commercial/admin tenant,
   Clinic preserved unchanged as the physical location, optional
   configurable departments, staff assignable across multiple locations.
2. **Patient cross-location sharing policy**: controlled organization-level
   sharing, approved — one authoritative patient identity per
   organization, explicit per-grant cross-location access via a new
   `PatientLocationAccess` table (Batch 3, not yet built), no auto-merge
   on name/phone/email, no cross-org sharing.
3. Proceeding batch-by-batch per the approved 10-batch dependency-ordered
   sequence, each completed and verified before the next starts.

---

## Batch 2 — Organization/Department schema foundation (schema/migration implementation complete; batch verification in progress — see next section)

**Files changed:**
- `backend/app/core/auth/models.py` — new `Organization` (id, name,
  `locations` relationship) and `Department` (id, `clinic_id` FK CASCADE,
  `name`, unique on `(clinic_id, name)`) models; `Clinic.organization_id`
  (FK → organizations.id, RESTRICT, indexed — nullable in the ORM only,
  see the in-code comment on why; NOT NULL at the real database once
  migration `0011` backfills); `ClinicMembership.department_id` (FK →
  departments.id, SET NULL, nullable, indexed — stays nullable
  permanently, departments are optional by design).
- `backend/alembic/versions/0011_organization_foundation.py` — creates
  `organizations`/`departments`, adds the two FK columns, backfills one
  `Organization` per existing `Clinic` (matched 1:1 by name), then
  enforces `clinics.organization_id NOT NULL`.
- `backend/app/core/auth/router.py` (`setup()`) — auto-creates one
  `Organization` (named after the clinic) immediately before creating the
  first `Clinic`, linking them — never a separate setup step, matching
  "a single-location organization must work without unnecessary
  configuration."
- `backend/app/core/auth/dependencies.py` (`ClinicContext`) — now also
  carries `organization_id`, read from the already-membership-validated
  `clinic`, not a second independently-trusted lookup.
- `backend/tests/test_phase2_organization.py` (new) — 4 tests, below.

**Migration verification (disposable Postgres container, port 55499,
destroyed after use — not `db`, not `db_test`):**
- Fresh-DB `alembic upgrade heads` through `0011`: clean, all branches.
- Real-data round-trip: downgraded core to `0010` inside the disposable
  container (required an explicit `DENTISFLOW_CONFIRM_MIGRATION_DB`
  override — `db_safety`'s own destructive-downgrade guard correctly
  fired first), inserted two real pre-existing `Clinic` rows plus a
  `User`/`ClinicMembership`, then upgraded to `0011`:
  - Backfill created exactly one `Organization` per `Clinic`, correctly
    name-matched 1:1 (verified by direct SQL join, not assumed).
  - `clinics.organization_id` ends up `NOT NULL` (confirmed via
    `information_schema.columns`).
  - Pre-existing `ClinicMembership` row survived untouched,
    `department_id` correctly NULL (optional, not backfilled to anything).
  - Downgrade back to `0010`: both pre-existing `Clinic` rows and the
    `ClinicMembership` row survived; `organizations`/`departments` tables
    cleanly dropped (`to_regclass` returned NULL for both).
  - Re-upgrade to `0011`: idempotent, 2 clinics → 2 freshly-backfilled
    organizations, no duplicates, no orphans.

**Regression tests:**
- `tests/test_auth.py` + `tests/test_auth_cookies.py`: 36/36 passed
  (non-piped exit-code check — `EXIT=0` read directly, not through a
  `tail`-masked pipe).
- New `tests/test_phase2_organization.py`: 4/4 passed —
  `test_setup_creates_organization_linked_to_clinic` (setup() auto-org),
  `test_department_optional_and_clinic_scoped` (same name allowed across
  clinics, rejected — `IntegrityError` — within one clinic),
  `test_clinic_context_resolves_organization_id` (positive resolution),
  `test_cross_organization_access_is_denied` (negative: a user with no
  membership in a second organization's clinic gets 403 from
  `get_clinic_context`, confirming no implicit org-wide default access).
- Full existing suite: see "Test infrastructure root cause and permanent
  repair" below — the first full-suite run surfaced a confirmed,
  now-repaired test-infrastructure defect that contaminated its results;
  the authoritative re-run is reported there, not here.

**Remaining limitations, disclosed:**
- `Department` has no CRUD endpoint yet (model/migration only) — Batch 4
  (staff assignments) is where it gets one.
- `ClinicContext.organization_id` is not yet exposed through any API
  response (e.g. `/me`) — nothing in Batch 2's scope needed it externally
  yet; Batch 4/5 (context switching, tenant isolation) will.
- The backend `get_clinic_context` first-clinic-default behavior (found
  in Batch 1) is unchanged by Batch 2 — still pending Batch 5.

---

## Test infrastructure root cause and permanent repair

Batch 2's first full-suite regression run showed unexplained failure
clusters in modules Batch 2 never touches (`razorpay`, `recall_reminders`,
`inventory`, `leads`). Per instruction, that run is classified
**potentially contaminated — not used as acceptance evidence** and its
complete log is preserved at
`/tmp/.../scratchpad/full_suite_PRESERVED_contaminated.log` (session
scratchpad; not part of the repo). Investigated to a confirmed root
cause, with a permanent repair, rather than dismissed or worked around.

### Root cause (confirmed test-infrastructure defect)

`TEST_DATABASE_URL` names one fixed, long-lived database
(`dental_clinic_test` locally, `dental_clinic_pytest` in CI). The
`db_session` fixture runs a full `Base.metadata.create_all`/`drop_all`
cycle against it for **every single test**. That's safe for one pytest
process at a time only — two concurrent processes (a second
`docker compose exec backend pytest` invocation while another is
running) race each other's schema DDL on the same tables.

**Directly reproduced**, not inferred: running
`tests/modules/razorpay/test_webhook.py` while another pytest process
was mid-run against the same database produced
`asyncpg.exceptions.UndefinedTableError: relation "users" does not
exist` (one process's `create_all` racing the other's `drop_all`) and,
separately, `test_alembic_roundtrip.py`/`test_boot_upgrade_roundtrip.py`
run the same way produced `asyncpg.exceptions.DeadlockDetectedError`.

CI is structurally unaffected by this specific defect (each CI job gets
its own ephemeral, job-scoped Postgres service container — no two CI
jobs ever share one), but the fix applies uniformly to local and CI
alike (same `conftest.py` code path), per the requirement for consistent
isolation principles across both.

### Permanent repair

`backend/app/core/db_safety.py` (new section, "Per-session test database
isolation") + `backend/tests/conftest.py` (wired at the exact point the
file already redirects `TEST_DATABASE_URL`, before `app.database`/
`app.main` import — same ordering constraint that redirect itself
depends on):

- Each pytest **process** now creates its own uniquely-named sibling
  database on the same Postgres server
  (`<base_name>_s<unix_ts>_<pid>_<8-hex>` — e.g.
  `dental_clinic_test_s1795643587_1148603_ef3b6c66`), eagerly, at
  `conftest.py` import time, and rebinds `TEST_DATABASE_URL`/
  `DATABASE_URL`/`settings.*` to it. `db_session`'s own per-test
  `create_all`/`drop_all` is completely unchanged — it now just runs
  against a database nothing else is touching.
- **Fails open only for "can't reach the server at all"** — returns
  `None`, never raising, preserving the manifest/catalog CI jobs'
  contract (unreachable `DATABASE_URL=.../stub`, no Postgres anywhere in
  the job, no test there ever requests `db_session`). Any other failure
  (reachable server, `CREATE DATABASE` itself fails) raises loudly —
  silently falling back there would quietly reintroduce the exact
  collision this fix closes.
- **Crash resilience**: `pytest_sessionfinish` drops the database on
  normal exit (including after test failures). A session killed outright
  (SIGKILL, no `pytest_sessionfinish`) leaves an orphan; the *next*
  session's startup sweep reclaims any same-base-name orphan older than
  6 hours (`SESSION_DB_STALE_SECONDS`), identified by parsing the
  embedded timestamp out of the name — never touches the base database
  itself, never anything unrelated.
- No xdist-specific code needed: each worker/process regenerates its own
  database name independently at its own `conftest.py` import, so the
  same mechanism already covers multi-worker parallelism if it's ever
  adopted (not currently used in this repo — confirmed, no
  `pytest-xdist` dependency, no `-n`/`--dist` usage anywhere).

### Verification (real, live — not simulated)

All of the following were demonstrated by actually running the commands
and reading real exit codes, not inferred:

1. **Two (in practice three) independent sessions ran concurrently with
   zero interference**: an old, pre-fix background full-suite run (still
   using the previous `conftest.py`, loaded into that process before the
   fix existed) ran for its entire ~2-hour duration directly against the
   shared `dental_clinic_test`, while a new, fixed-code full-suite run
   and a separate `alembic_roundtrip`-marked run both ran concurrently
   against their own isolated databases — confirmed via
   `SELECT datname FROM pg_database WHERE datname LIKE
   'dental_clinic_test_s%'`, which showed exactly one isolated database
   per currently-running fixed-code session, never more, never
   colliding.
2. **One session's teardown while another kept running**: the
   `alembic_roundtrip` session (67s) completed and dropped its own
   isolated database mid-way through the full-suite session's multi-hour
   run, which kept executing unaffected throughout.
3. **A deliberately interrupted session, then a clean new one**: started
   a pytest run, `kill -9`'d it ~1.5s in (before its own
   `pytest_sessionfinish` could run) — confirmed it left its isolated
   database orphaned. A fresh session immediately afterward passed
   cleanly regardless. Separately, a manually-created orphan database
   named with a timestamp 7 hours old was confirmed gone after the next
   session's startup sweep ran — real, live proof of the stale-reclaim
   path, not a mocked one. The genuinely-young orphan from the killed
   session was correctly left alone (not yet past the 6-hour threshold —
   protecting a potentially still-running concurrent session).
4. **Repeated execution, no stale contamination**: every session above
   that completed normally left zero isolated databases behind
   afterward (`SELECT datname ... LIKE 'dental_clinic_test_s%'` returned
   only the still-running session's own, each time).
5. **Migration tests independent of ordinary integration tests**: the
   `alembic_roundtrip`-marked tests (which previously deadlocked when run
   concurrently with another pytest process against the shared database)
   now pass cleanly while run concurrently with a full-suite session —
   same mechanism, no special-casing needed, since both paths read
   `TEST_DATABASE_URL`/`settings.DATABASE_URL` through the same
   conftest.py redirect.
6. **Safety guards still reject unsafe targets**: all 40 pre-existing
   `tests/test_db_safety.py` tests pass unchanged, plus 8 new ones added
   for this mechanism specifically (mocked connections, matching that
   file's own established style) — unreachable-server fallback,
   uniquely-named sibling creation, a real `CREATE DATABASE` failure
   propagating rather than being swallowed, the stale-sweep only ever
   touching matching old same-base names (never the base name itself,
   never a different base's databases, never a young same-base one),
   and best-effort teardown. 48/48 passed.
7. **CI compatibility**: analyzed, not empirically re-run (this
   environment cannot trigger GitHub Actions) — the mechanism is
   entirely internal to `conftest.py`, so CI's existing
   `CREATE DATABASE dental_clinic_pytest` step and `-p ci_shard`
   test-selection plugin are unaffected; that pre-created database
   becomes an unused, harmless sibling once this mechanism creates its
   own suffixed one from it. Not removed in this pass (minimal-risk
   scope); noted as an optional future cleanup.

**Files changed**: `backend/app/core/db_safety.py` (new functions:
`create_isolated_session_database`, `drop_isolated_session_database`,
plus the private helpers `_session_database_name`, `_maintenance_dsn`,
`_drop_stale_session_databases`), `backend/tests/conftest.py` (wired at
import time + new `pytest_sessionfinish` hook), `backend/tests/
test_db_safety.py` (8 new tests). No application code, no migrations.

### Confirmed failure classifications from the contaminated run

Investigated via a controlled baseline comparison: a `git worktree`
checked out at the last real commit (`81c2c401`) with the Phase 1 +
closure-pass uncommitted files overlaid on top (reproducing exactly the
pre-Batch-2, pre-isolation-fix state — Batch 2's own files and this
isolation fix deliberately excluded), run against its own dedicated
disposable Postgres container via the already-built `dentisflow-backend`
image with the worktree's source bind-mounted in — fully isolated from
every other container and container this pass used.

- **`razorpay` cluster — confirmed test-infrastructure defect, not a
  regression and not pre-existing**: 10/10 passed in baseline, 10/10
  passed under current code once no longer run concurrently with a
  colliding process. The original failures were exactly this defect.
- **`recall_reminders::test_recall_created_*` (2 tests) — confirmed
  pre-existing defect, unrelated to Batch 2**: reproduced identically
  (same 2 tests, same exact `InvalidRequestError: Can't operate on
  closed transaction inside context manager` stack trace) in complete
  isolation against the clean pre-Batch-2 baseline, with zero
  concurrency. Root cause: `NotificationService.
  get_or_create_clinic_settings` (`app/modules/notifications/
  service.py:397`) calls `await db.commit()` directly on the shared
  session when lazily creating a clinic's settings row — which
  prematurely closes/ends an ambient transaction any caller further up
  the stack still expects to be open (e.g. a route handler's or
  `RecallService.create`'s own `async with db.begin():`), so the very
  next use of that session (its own `db.refresh(settings)` two lines
  later) raises. Not caused by, or related to, anything Batch 2 touches.
- **`leads::test_intake.py`/`test_routing.py` (14 tests) — confirmed
  same pre-existing defect family, not a separate issue**: every failure
  traces through the identical call chain (`leads intake → RecallService.
  create → RECALL_CREATED event → recall_reminders handler →
  NotificationGateway.enqueue → get_or_create_clinic_settings`) to the
  exact same `db.commit()`-inside-an-ambient-transaction root cause
  above — confirmed by reading each traceback, not assumed from the
  module name. One defect family, not fourteen independent ones.
- **`inventory`/`inventory_reorder`/`lab_orders` — no actual failures
  found**: every test in these three directories passed cleanly on a
  direct, dedicated current-code run. The original background log's
  early clusters (~19%, ~27%) were initially suspected to be these
  modules by test-collection-order position; that position-based
  inference was wrong (demonstrated by this direct run) and is not relied
  on for any classification above — every classification here comes from
  reading an actual failure's traceback and reproducing it directly, not
  from inferring identity by position in a progress bar.
- **Repair scope for the confirmed pre-existing defect** (documented,
  not fixed in this pass — out of Batch 2's scope; Batch 2 never touches
  `notifications/service.py`): replace the direct `await db.commit()` in
  `get_or_create_clinic_settings` with `await db.flush()`, so the
  function stops trying to own a transaction boundary it doesn't
  actually own when called from inside another caller's existing
  transaction. Impact: any request path that triggers a clinic's *first*
  notification-settings read/write through this function from inside an
  ambient transaction currently 500s instead of transparently
  self-healing the missing row (the function's own stated purpose,
  per its docstring) — confirmed to affect at least the leads→recall
  routing path and the direct recall-created event handler;
  unconfirmed whether other ambient-transaction callers exist elsewhere
  in the codebase without a dedicated search, which this documentation
  does not claim to have performed.
- **`orthodontics::test_case_control_lifecycle`/`test_control_creates_
  recall_unless_paused`/`test_duplicate_membership_rejected_for_control_
  registration`, `recalls::test_auto_link_on_schedule.py` (2),
  `test_closed_recall.py` (13, incl. 6 parametrized), `test_router.py`
  (5), `test_foreign_ids.py` (7, as setup ERRORs, via the `dentist_id`
  fixture's own recall creation), `test_budget_reminder_notifications.py`
  (2), `test_notification_contact_guards.py` (3),
  `test_notifications.py` (2), `test_module_tools.py` (3) — confirmed
  same pre-existing defect family, not Batch 2, not 30 separate issues**:
  every single one traces through the identical
  `get_or_create_clinic_settings` → `await db.commit()` → "Can't operate
  on closed transaction" chain (confirmed by reading each traceback —
  304 occurrences of `get_or_create_clinic_settings` across the
  candidate-batch log, not inferred from module names). Anything that
  creates a `Recall` (directly, via an appointment, via an orthodontics
  control, via the leads router) or publishes `appointment.scheduled`/
  `patient.created`/`budget.accepted`/`budget.reminder_sent` for a
  clinic whose `ClinicNotificationSettings` row doesn't exist yet hits
  this same defect.
- **`test_module_isolation::test_no_new_cross_module_imports`
  (`purchase_orders/seed.py` imports `app.modules.supplier_items`),
  `test_env_unknown_keys::test_the_shipped_templates_would_not_warn`
  (`.env.example` has undeclared `TEST_POSTGRES_PASSWORD`/
  `TEST_POSTGRES_USER` keys), `test_i18n_vocabulary_labels.py` (2),
  `test_slot_contracts::test_every_registered_slot_is_rendered_
  somewhere`, `test_copilot_max_tokens_config::test_templates_document_
  the_setting[.env.prod.example]`, `test_email_template_parity::
  test_every_locale_ships_the_same_template_set` (`ar/` locale has 2
  extra files vs. `es/`), `test_row_lock_populate_existing::test_every_
  entity_row_lock_rereads_the_row` (flags `notifications/service.py:678`)
  — confirmed unrelated to Batch 2, by direct inspection, not assumed**:
  Batch 2's complete diff is exactly `backend/app/core/auth/{models,
  router,dependencies}.py`, `backend/alembic/versions/0011_*.py`, and new
  test files — none of which these tests' subject matter (an unrelated
  module's import graph, `.env` template completeness, frontend i18n
  locale file content, frontend slot registration, docker-compose env
  forwarding for a copilot setting, email template directory parity, a
  static source-scan of `notifications/service.py`) has any path back
  to. A baseline-worktree re-run via an ad-hoc `docker run` (not the real
  compose service) was also attempted for these specifically, but that
  one-off container doesn't replicate the real service's monorepo-root
  mount layout — several of them (`test_i18n_vocabulary_labels`,
  `test_slot_contracts`) showed *more* failures there than under the
  properly-mounted real service, confirming that gap rather than
  anything about Batch 2. The diff-scope argument above is the reliable
  basis for this classification, not that mismatched comparison.
  `test_module_isolation`, `test_env_unknown_keys`, and
  `test_email_template_parity`'s failures did reproduce identically
  under the real, properly-mounted current-code service, consistent with
  genuinely pre-existing (not evaluated further — fixing them is outside
  Batch 2's scope and none block anything Batch 2 needs).
- **`test_db_safety.py::test_conftest_never_falls_back_to_database_url_
  for_the_test_engine` / `test_conftest_drop_all_only_ever_targets_the_
  test_engine` (seen failing in the first, old/contaminated background
  run only) — confirmed test-infrastructure artifact, not a regression,
  not pre-existing**: both assert on `inspect.getsource(db_session)`,
  which reads the **current on-disk file** by line range at call time,
  not a cached copy — and `conftest.py` was being actively rewritten
  (this very isolation fix) while that old run's multi-hour execution
  was still in flight, shifting line numbers out from under its
  already-compiled code. Confirmed by direct re-run once the file was no
  longer being edited: both pass (see `test_db_safety.py`'s own 48/48 in
  the isolation-repair verification above).

**CONFIRMED BATCH 2 REGRESSION, repaired at root cause (not by patching
the failing tests)**: `tests/test_rbac_database_switch.py` (2 tests),
`tests/test_rbac_step4.py` (2 tests) — `ClinicContext.__init__`'s new
`self.organization_id = clinic.organization_id` line assumed every
caller passes a real `Clinic` ORM instance; both files construct
`ClinicContext` with a minimal `SimpleNamespace(id=...)` stand-in for
`clinic` (deliberately, per their own `# type: ignore[arg-type]`) to
exercise permission-check logic without needing a full ORM row. Searched
for every `ClinicContext(` call site in `app/` and `tests/` (3 total: the
one real production call in `dependencies.py` itself, plus these exact
two) — confirms the entire affected defect family, not just the two
failing files. **Fix**: `backend/app/core/auth/dependencies.py` —
`getattr(clinic, "organization_id", None)` instead of direct attribute
access; `None` is the correct value for a context never resolved against
a real, organization-bearing `Clinic`. **Re-verified**: both files plus
`test_phase2_organization.py`, `test_auth.py`, `test_auth_cookies.py` —
58/58 passed.

**Remaining unclassified failures**: none. Every failure observed across
both full-suite runs and every targeted candidate batch is accounted for
above as one of: test-infrastructure artifact (now permanently fixed),
confirmed pre-existing defect (documented, out of scope to fix),
confirmed unrelated by diff-scope inspection, or confirmed Batch 2
regression (repaired and re-verified). The full authoritative re-run
below is the final confirmation that nothing further surfaces.

### Test performance — measured, not changed

Investigated per the explicit requirement for measured evidence before
recommending anything, and to keep this separate from Batch 2's own
scope (not implemented — a recommendation for separately-scoped future
work only).

**Measurement**: `pytest --durations=25` on a representative 72-test
mix (`test_auth.py`, `test_db_safety.py`,
`tests/modules/leads/test_settings.py`):

```
3.09s setup    test_get_settings_lazily_creates_the_row_but_never_a_key
2.96s setup    test_list_users_lives_under_read
2.90s setup    test_settings_are_clinic_scoped
...
72 passed, 7 deselected in 99.30s
```

**Finding**: per-test *setup* time (2–3 seconds, consistently the
largest duration in the list — ahead of every test's own `call` time) is
the dominant cost, not test logic itself. This is `db_session`'s full
`Base.metadata.create_all()` against the schema's ~150+ tables, run
fresh for every single test. At 2–3s/test × 2,909 tests, that alone
accounts for roughly 100–145 minutes of the full suite's observed
multi-hour wall time — consistent with both full-suite runs in this
section taking over an hour each.

**Recommendation for separately-scoped future work** (not implemented
here):
1. Session-scoped schema creation + per-test rollback via a nested
   transaction (`SAVEPOINT`), instead of recreating the schema per test —
   the standard pattern for this exact cost. **Risk, explicitly not
   taken on here**: `conftest.py`'s own comments already document that
   ~70 existing tests rely on `db_session`'s current shared-session,
   commit-visible-across-requests semantics (`client`'s `get_db`
   override shares one session, deliberately not mimicking production's
   per-request session) — moving to rollback-based isolation changes
   that contract and needs careful, individual verification against
   those tests, not a Batch-2-adjacent change.
2. Postgres template-database cloning (`CREATE DATABASE ... TEMPLATE
   <pre-built-schema>`), building on the per-session isolated-database
   mechanism this pass just added — clone from a template with the
   schema already built once, instead of re-running ~150 `CREATE TABLE`
   statements per test.

Both are real, structural changes to test semantics or infrastructure
that deserve their own dedicated verification pass — explicitly deferred
per the instruction not to weaken isolation or bundle performance
refactoring into this batch.

---

## Batch 2 closure — COMPLETE

Full-suite re-run, in the now-fixed, uncontaminated environment (each
isolated test session on its own database — §"Test infrastructure root
cause and permanent repair" above), started fresh after the
`ClinicContext` regression fix was applied and verified standalone, run
to completion with no other process touching `db_test` concurrently:

```
60 failed, 2848 passed, 2 skipped, 61 deselected, 74 warnings, 7 errors
in 6773.71s (1:52:53)
EXIT=1
```

Read directly from the log file, not through a masking pipe — `EXIT=1`
is expected and correct: pytest's own exit code reflects that failures
exist in the suite, which is true (the pre-existing defect family
below), not a sign anything here is broken.

**Comparison against the first (contaminated) run — confirms the fix,
introduces nothing new:**

| | Contaminated run | Final run | Delta |
|---|---|---|---|
| Failed | 64 | 60 | **−4**: exactly the `ClinicContext` regression (2× `test_rbac_database_switch.py`, 2× `test_rbac_step4.py`), now fixed |
| Passed | 2836 | 2848 | **+12**: the same 4, plus 8 new `test_db_safety.py` tests added for the isolation mechanism |
| Errors | 7 | 7 | unchanged |
| Total collected | 2970 | 2978 | **+8**: exactly the 8 new tests, nothing else |

**Every one of the 60 failures + 7 errors in the final run is
accounted for** — cross-checked name-for-name against the classification
already recorded above, plus two names never seen before that needed
fresh investigation:

- 58 failures + 7 errors: the confirmed pre-existing `notifications/
  service.py` defect family, or confirmed-unrelated-by-diff-scope static
  checks, or the one confirmed test-infrastructure artifact — all
  already classified above, unchanged in this run.
- 2 failures genuinely new to this run —
  `tests/modules/gdpr/test_gdpr.py::test_hold_boundary_today_holds_
  yesterday_releases` and `tests/modules/sistema_ts/test_router.py::
  test_opposition_roundtrip` — investigated immediately, not assumed
  away. Both are explicit, self-documented UTC-date-boundary tests
  (`test_opposition_roundtrip`'s own failure read
  `assert '2026-11-26' == '2026-11-25'`); the ~1h53m run genuinely
  crossed real UTC midnight while executing. Re-ran both in isolation
  immediately afterward: both passed cleanly. **Confirmed test flakes
  from this run's own long duration crossing a real day boundary —
  not a Batch 2 regression, not related to the isolation fix, not
  related to anything touched this batch.**

**Batch 2 acceptance, against every criterion the authorization set:**

- Schema/migration implementation: complete, verified with real data on
  a disposable Postgres (upgrade/downgrade/re-upgrade).
- New unit tests (`test_phase2_organization.py`, 4/4) and regression
  tests (`test_auth.py`/`test_auth_cookies.py`, 36/36): passing.
- Test-infrastructure defect found during verification: root-caused,
  permanently repaired, verified with real concurrent/crashed-session
  evidence (not mocks alone) — 48/48 `test_db_safety.py`.
- One real Batch 2 regression found: repaired at root cause (not a
  test patch), re-verified (58/58 targeted, confirmed again at full-
  suite scale by the exact −4/+4 delta above).
- Full-suite acceptance evidence: uncontaminated, real exit code, every
  failure classified, nothing unexplained.

**Batch 2 is complete.** This closure was withheld until the full-suite
re-run finished with every failure classified, per the standing
instruction not to mark a batch complete while failures remain
unclassified or acceptance evidence remains contaminated — that
condition is now satisfied.

---

## Next: Batch 3 — patient identity and controlled sharing foundation

The `PatientLocationAccess` grant-table design above is the next batch
in the approved sequence. **Not started** — awaiting confirmation to
proceed, per "complete and verify each batch before advancing."
