# Multi-clinic & multi-branch organizations — Phase 0 investigation

**Mode:** read-only. Nothing in this investigation modified code, schema, or
config. **Commit:** `c5a3542f` on `main` (working tree had 21 pre-existing
uncommitted files from unrelated earlier work — not touched, not caused by
this investigation).

## A. Executive summary

**Model A (one user, many independent clinics) is further along than it
looks.** The DB schema already allows it (`ClinicMembership` has no
per-user cardinality limit), the authorization layer already resolves and
enforces it correctly per-request (`get_clinic_context` + `require_permission`
are clinic-aware and already honor a `clinic_id` selector), and the one
genuine cross-clinic-escalation checkpoint in the whole codebase
(`create_user`'s `data.clinic_id` branch) is correctly defended. **What's
missing is entirely surface, not foundation:** no API attaches an existing
user to a second clinic, `/auth/clinics` hardcodes a one-item response, and
the frontend has zero clinic-switching UI and ~30 unnamespaced `useState`
caches that would show stale data the instant switching existed. This is a
few weeks of surface work on a sound base, not a re-architecture.

**Model B (organizations owning branches) does not exist in any form.**
Confirmed by exhaustive search — no table, model, module, ADR, or frontend
scaffolding. It needs new schema. The recommended design (§D/§E) reuses the
existing `Clinic`/`ClinicMembership` pattern one level up
(`organizations` + `organization_memberships`, one nullable
`clinics.organization_id`) rather than inventing a new paradigm, and is
additive enough to ship with zero behavior change for every existing
single-clinic install.

**One real landmine, found and defused:** `app/core/tenancy/` already
exists on disk (`TenantContext`, `SingleTenantResolver`, a `TenantResolver`
Protocol — real, substantive code per ADR 0012, not a stub). It solves a
**different problem** — which *database* a request hits, for a future
externally-hosted SaaS product — and its own docs state "tenant ≠ clinic."
It is completely unwired into the request pipeline today (zero imports
outside its own directory), so it has no bearing on Model A or B, but a
future "organization" design must not reuse the word "tenant" or touch this
module, or the two concepts will get conflated by the next reader.

**One licensing fact, not an engineering blocker:** Dentisflow's BSL 1.1
grant permits production use, self-hosted or Licensor-operated, but
prohibits a *third party* from offering Dentisflow itself as a hosted
commercial SaaS "substantially similar" to the Licensor's own. Building
Model A/B is unrestricted; *who* may later operate it as hosted SaaS is a
business question, addressed once in §F and not revisited.

Net audit result across every product module checked (14 modules,
clinical + financial + integrations): **clinic-scoping discipline is
uniform and good.** One defense-in-depth gap found (budget's internal
event consumer trusts a `budget_id` from a same-process event payload
without re-checking `clinic_id` — not exploitable today, but inconsistent
with the stricter pattern used one module over in `recall_reminders`).
Nothing else rose above "design decision required."

## B. Evidence matrix

Condensed; full citations are in the per-area sections below and in the
six investigation transcripts this report was compiled from.

| # | Finding | Classification | Confidence |
|---|---|---|---|
| 1 | `ClinicMembership` permits N rows per user across different clinics; no DB constraint blocks it | Verified working | High |
| 2 | `get_clinic_context` already resolves a specific clinic via an (currently undocumented) `clinic_id` query parameter and enforces membership | Verified working | High |
| 3 | No API exists to attach an *existing* user to a second clinic | Missing | High |
| 4 | `/auth/clinics` returns only the current context's single clinic, not the full membership list | Confirmed defect (scope gap) | High |
| 5 | `/auth/me` / `/auth/refresh` already build a correct multi-clinic list; frontend never reads it | Partially implemented | High |
| 6 | No frontend clinic switcher exists; no `clinic_id` ever sent by the frontend | Missing | High |
| 7 | ~30 frontend `useState` caches (patients/invoices/appointments/budgets/payments/catalog/recalls/...) are not clinic-namespaced | Confirmed defect (dormant — only manifests once switching ships) | High |
| 8 | The staff access-token's `clinic_id` claim is set at login but never read for authorization anywhere | Confirmed dead code path | High |
| 9 | One choke point (`create_user`) is the only place a client-supplied `clinic_id` affects authorization; it's correctly defended (target-clinic admin check) | Verified working | High |
| 10 | No membership-level active/inactive state (only global `User.is_active` and hard row deletion) | Design decision required | High |
| 11 | Admin-created users get instant membership; there is no invite accept/decline step anywhere in the codebase | Verified (as a fact about current behavior) | High |
| 12 | Duplicate-email race on `POST /auth/users`: DB unique index prevents a duplicate row, but the second concurrent request gets an unhandled 500, not a clean 409 | Confirmed defect (minor, data-safe) | High |
| 13 | Email case-insensitivity is enforced by convention (a shared `StaffEmail` validator) at every insert path, not by a DB expression index | Verified working, fragile-by-convention | Medium-high |
| 14 | RBAC permission-grant cache (`_role_set_cache`, `_role_perms_cache`) is correctly invalidated on every mutation, single-instance; would go stale across multiple backend instances (no shared store) | Verified working (single instance) / Design decision required (multi-instance) | High |
| 15 | No process-global mutable "selected clinic" state anywhere; `set_request_context` is logging-only | Verified working | High |
| 16 | No "Organization" / branch-of-a-company concept exists anywhere (code, migrations, docs, frontend) | Missing | High |
| 17 | `app/core/tenancy/` exists, is substantive, and is completely unwired into the request pipeline (zero external imports) | Verified (corrects an initial fork miscall) | High — directly confirmed by direct `find`/`grep` |
| 18 | 14 clinical/financial/integration modules audited: clinic-scoping uniform and correct | Verified working | High |
| 19 | `budget`'s internal event-consumer handlers trust `budget_id` from an event payload without re-checking `clinic_id` (not exploitable today — same-process, same-transaction source only) | Design decision required (defense-in-depth) | High |
| 20 | `recall_reminders`'s event consumer *does* re-validate clinic_id from its event payload — the stricter sibling pattern `budget` should match | Verified working | High |
| 21 | Two inbound public webhooks (Razorpay, WhatsApp/Kapso) resolve clinic identity server-side (signature/phone-lookup), never from caller-asserted input | Verified working | High |
| 22 | No consolidated/cross-clinic financial reporting exists anywhere | Missing | High |
| 23 | No exchange-rate/multi-currency infrastructure exists anywhere | Missing | High |
| 24 | Event bus payloads carry `clinic_id` by convention (documented per event type), not by structural/type enforcement | Partially implemented | Medium-high |
| 25 | Patient model: strict one-clinic ownership (`Patient.clinic_id` non-nullable FK), zero cross-branch matching/dedup/sharing code anywhere | Verified working | High |
| 26 | BSL 1.1's Additional Use Grant permits production use but bars a third party from offering Dentisflow as commercial hosted SaaS "substantially similar" to the Licensor's own | Verified (direct license quote) | High |
| 27 | Adding fields to `/auth/clinics`/`/me`/`/refresh` response shapes is backward-compatible (no frontend code assumes array length 1 except `useClinic.fetchClinic` itself) | Verified working | High |
| 28 | Unknown/absent JWT claims don't break decode on either old or new tokens during a rolling deploy (`.get()` with defaults throughout) | Verified working | High |
| 29 | DB is single shared Postgres, row-scoped by `clinic_id` — not DB-per-tenant; organizations is a rows-within-one-DB concept, consistent with existing architecture | Verified working | High |
| 30 | `app/core/email/service.py`'s `create_provider_for_clinic` already does a **lazy, guarded import** of an optional module's model (`from app.modules.notifications.models import ClinicSmtpSettings`, inside the function body) when core needs to optionally consult it | Verified working — this is the existing precedent §E's resolution relies on | High |

## C. Current architecture

**Identity.** `User` is a single global row (`backend/app/core/auth/models.py:56-77`);
`email` is unique, enforced by a plain DB unique index plus a shared
`StaffEmail` pydantic validator (`.lower()`) used at every insertion path
(`UserCreate`, `UserUpdate`, `SystemSetup`, and the `migration_import`
mapper). No per-clinic duplication of identity is possible.

**Membership.** `ClinicMembership` (`models.py:186-217`) joins `User` to
`Clinic` with a `role` string and `is_professional` flag, unique on
`(clinic_id, user_id)` — one row per pair, unlimited pairs per user. Three
code paths create rows: `/auth/setup` (first admin), `/auth/users`
(always alongside a brand-new `User`), and `migration_import`'s bulk
mapper. **There is no path that adds an existing user to a second
clinic.** Updates (role/professional flag) and deletes (remove from
clinic) are both admin-gated and correctly scoped (`update_user`,
`delete_user`); `_refuse_if_last_admin` is correctly scoped per-clinic,
not globally.

**Authorization.** `get_current_user` validates the JWT and
`token_version` (global kill-switch, already proven to revoke every
access and refresh token on bump — this is the mechanism the password-
recovery work from the prior session also relies on). `get_clinic_context`
then re-queries **all** of the caller's memberships fresh from the DB every
request and picks one: an optional `clinic_id` parameter if given
(FastAPI silently exposes this as a `?clinic_id=` query parameter today,
undocumented and unused by any client), else `memberships[0]` — DB row
order, no deterministic business rule. `require_permission` then checks
the resolved `(clinic_id, role)` against DB-backed RBAC
(`has_permission_for`/`has_permission_in_clinic`), correctly cached and
invalidated per-mutation. **The access token's own `clinic_id` claim,
baked in at login from the first membership, is never read by this
pipeline at all** — confirmed dead for authorization purposes; the only
other JWT claim readers (`verifactu`, `recall_reminders`, `agenda/checkin`)
decode an entirely separate token type/secret.

**Frontend.** `useClinic.fetchClinic()` calls `/auth/clinics`, takes
`data[0]`, done. No switcher, no multi-clinic awareness, no `clinic_id`
ever sent. `/me` and `/refresh` already return every membership as a
`clinics[]` array — unused. Every clinic-scoped list/detail composable
(invoices, appointments, budgets, payments, catalog, patient timeline,
recalls, notifications, ...) uses a flat `useState` key with no clinic
identity in it — this is dormant risk today only because switching
doesn't exist yet.

**Module tenancy.** Fourteen modules audited (patients, patient_relationships,
gdpr, odontogram, periodontogram, treatment_plan, budget, agenda,
schedules, documents, media, imaging_viewer/imaging_ai, prescriptions,
recalls/recall_reminders, notifications, billing, treasury, payments,
verifactu, payment_gateways/razorpay, migration_import, plus a sample of
copilot tools). All derive clinic context from `ctx.clinic_id` or an
explicitly-passed `clinic` object; all foreign-clinic ID lookups are
followed by (or preceded by) an explicit `clinic_id` equality check; every
event publish site sampled carries `clinic_id` in its payload by
convention. One gap (§B.19) and one structural softness (§B.24, event
payloads aren't type-enforced to carry `clinic_id`) are the only findings
above "clean."

## D. Proposed target architecture

**Entity model** (additive only — nothing existing changes shape):

```
users ──< clinic_memberships >── clinics ──? organization_id ──> organizations
                                      │                                │
                                      └──< (none, FK only) ─┐          │
                                                             └─────────┤
                                users ──< organization_memberships >───┘
```

- `organizations`: `id`, `name`, `settings` (JSONB, mirrors `Clinic.settings`
  shape), timestamps. No FK to anything.
- `organization_memberships`: `id`, `user_id → users`, `organization_id →
  organizations`, `role` (org-scoped: e.g. `owner`, `admin`,
  `reporting_only`), unique on `(organization_id, user_id)` — exact same
  shape as `ClinicMembership`, deliberately.
- `clinics.organization_id`: new nullable FK, **unique per clinic** (one
  clinic belongs to at most one organization; `NULL` = independent clinic,
  today's entire install base). No existing query changes — every one of
  the 40+ `clinic_id`-scoped queries CLAUDE.md mandates is untouched,
  because `organization_id` is never a filtering key for clinical/financial
  data, only for the new org-level endpoints.

**Authorization flow addition:**

```
request → get_current_user → get_clinic_context(clinic_id?)   [unchanged]
                                      │
                                      ├─ clinical/financial endpoint →
                                      │     require_permission(perm)        [unchanged]
                                      │
                                      └─ org-scoped endpoint (new) →
                                            require_org_permission(perm)    [new, independent]
                                              = EXISTS organization_membership
                                                WHERE user_id = caller
                                                  AND role grants `perm`
                                                  AND organization_id = clinic.organization_id
```

`require_org_permission` is a **second, independent** dependency, never a
substitute for `require_permission`. An org-scoped endpoint (e.g.
consolidated reporting, branch management) depends on **both** — it still
resolves `ctx.clinic_id` through the existing pipeline to know which
clinic's rows it's touching, and separately confirms org-level authority.
This is what makes "org owner ≠ automatic clinical access" true
structurally, not by convention: the clinical `require_permission` gate on
every patient/billing/imaging endpoint is never bypassed, touched, or
given an org-level escape hatch.

**Resolving the module-vs-core placement tension:** the org data
(`organizations`, `organization_memberships`) and its own CRUD endpoints
can live in a genuinely optional module (own Alembic branch, `removable:
True`, exactly like any other module), so a standalone single-clinic
install never pays for it. But `require_org_permission` has to be
*reachable* from core, since any module might eventually want an
org-scoped endpoint, and core cannot hard-depend on an optional module's
table existing. **This already has a working precedent in this exact
codebase**: `app/core/email/service.py`'s `create_provider_for_clinic`
does a guarded, in-function `from app.modules.notifications.models import
ClinicSmtpSettings` to optionally consult an optional module's table when
present, falling back cleanly when it isn't. `require_org_permission`
should do the same — a core helper that lazily imports the organizations
module's model and no-ops (falls through, grants nothing beyond the
existing clinic-level check) if the module isn't installed. No new
pattern invented; the one the codebase already trusts for exactly this
shape of problem.

**Clinic-context selection addition:** add `x_clinic_id: Annotated[UUID |
None, Header(alias="X-Clinic-ID")] = None` to `get_clinic_context`,
precedence **header > query param > first-membership fallback**, JWT
claim deliberately excluded (it's already dead; resurrecting it as a third
precedence source reintroduces exactly the inconsistency this design
removes). The query param stays accepted (nothing currently sends it, but
it's zero-cost to keep) rather than being a breaking removal; new clients
use the header.

**Frontend:** `useApi` attaches `X-Clinic-ID` from a tab-local
`useState('clinic:selected')` on every request, defaulting to omitted
(preserves today's single-clinic behavior exactly). A switcher component
replaces the static clinic-name span already present in
`layouts/default.vue`'s sidebar footer. On switch: call `auth.fetchUser()`
(reuses the exact reactivity path the refresh-token flow already
exercises for permissions/nav) **and** force a full client-side
navigation/reload. A full reload — not per-key namespacing — is the
recommended fix for the ~30 unnamespaced caches: retrofitting every
module's `useState` key to `clinic:${id}:...` is a large, cross-module,
error-prone change (each key is owned by a different module's frontend
layer, and CLAUDE.md's module-isolation rule means this can't be done
centrally); a reload achieves the same guarantee (zero stale data) in one
place, for free, forever, including for every module added after this
ships.

**Why header over a selected-clinic cookie:** session cookies are shared
across tabs (HttpOnly, ADR 0023); a cookie-stored "selected clinic" would
mean switching in one tab silently changes another tab's next request too
— surprising for a user deliberately keeping two clinics open side by
side. A tab-local `useState` read into a per-request header keeps
selection genuinely per-tab with no server-side session mutation needed.

## E. Alternatives and tradeoffs

**Clinic-context source (where does "which clinic" come from):**

| Option | Verdict |
|---|---|
| JWT claim, re-activated | Rejected — would require re-minting tokens on every switch (defeats stateless JWT access tokens), and the claim is already proven unused/dead; resurrecting it adds a third source of truth exactly when the directive wants fewer. |
| Query parameter only (what already silently works) | Rejected as the final contract — accidental, undocumented, and not visible in OpenAPI as an intentional feature; fine as a secondary/back-compat input, not the primary one. |
| **Header (`X-Clinic-ID`), header > query > fallback** | **Recommended.** No conflict with the existing query mechanism, no new session state, explicit and documented, trivially backward-compatible (no current client sends either). |
| Request body field | Rejected — `get_clinic_context` is a dependency shared by GET and POST/PUT/DELETE alike; a body-only mechanism can't cover reads. |

**Organization schema:**

| Option | Verdict |
|---|---|
| A — nullable `organization_id` directly on `Clinic`, no new tables | Rejected alone — doesn't give organization-level roles/permissions anywhere to live; the moment "org admin ≠ clinic admin" is required (it explicitly is), a membership table is needed anyway. Half a design. |
| **B — `organizations` + `organization_memberships` + nullable `clinics.organization_id`** | **Recommended.** Mirrors the existing, working `Clinic`/`ClinicMembership` shape exactly — same cardinality pattern, same uniqueness-constraint idiom, same "membership row = identity + role" idea the whole RBAC system already assumes. Ships as an optional module per §D. |
| C — polymorphic/merged clinic-organization entity | Rejected — would touch every one of the 40+ `clinic_id`-filtered queries CLAUDE.md mandates, for no stated benefit over B. |

**Cardinality: one clinic ⇒ at most one organization**, not many-to-many.
Branches are owned by one company in the stated business requirement;
many-to-many would force every org-permission check into a set-membership
query instead of a single FK join, for a business case that doesn't exist
here.

**Cache strategy for org permissions:** no cache at all (same discipline
the existing `_role_set_cache` already follows: keyed narrowly, invalidated
on every mutation). An org-permission check is one indexed-FK-join query;
adding a cache here would reintroduce exactly the staleness risk the
directive explicitly worries about, for a query that doesn't need one.

## F. Database impact

**No migration is authorized or applied in this investigation.** If the
above design is approved, the required schema change is:

1. **New table `organizations`** — `id UUID PK`, `name VARCHAR(200)`,
   `settings JSONB DEFAULT '{}'`, `created_at`/`updated_at` (standard
   `TimestampMixin`). No FKs out.
2. **New table `organization_memberships`** — `id UUID PK`, `user_id UUID
   FK → users.id`, `organization_id UUID FK → organizations.id`, `role
   VARCHAR(20)`, `created_at`/`updated_at`. Unique constraint on
   `(organization_id, user_id)`. Index both FK columns (project
   convention).
3. **Alter `clinics`** — add nullable `organization_id UUID FK →
   organizations.id`, indexed. No default, no backfill: every existing
   row gets `NULL`, meaning "independent clinic," which is the correct
   semantic for every clinic that exists today.

**Why existing tables can't absorb this:** `ClinicMembership.role` is a
clinic-scoped string tied to clinic-level `RolePermission`/
`ClinicRoleOverride` resolution; overloading it with organization-scoped
roles would conflate two independent authorization axes the design
explicitly needs to keep separate (§D's "org owner ≠ clinical access"
invariant depends on these being different tables with different
checkers).

**Cardinality:** `users 1—N organization_memberships N—1 organizations`;
`organizations 1—N clinics` (via nullable FK, not a join table, since one
clinic belongs to at most one organization).

**Authorization implications:** none for existing endpoints — nothing
reads `organization_id` until new org-scoped endpoints are added in a
later phase. Zero-behavior-change on arrival.

**Backfill:** none required. `NULL` is the correct value for every
existing row; an operator who later wants to group existing clinics into
an organization does so explicitly through a new endpoint, never via a
migration-time guess.

**Effect on existing single-clinic installs:** zero. Two new unused tables
and one new always-`NULL` nullable column.

**Forward/rollback:** forward = additive `CREATE TABLE` x2 + `ADD COLUMN`
(all reversible, no data transformation). Rollback = `DROP COLUMN`/`DROP
TABLE`, safe at any point before a later phase starts writing real data
into them (and per the module system's own uninstall-safety contract,
rollback-by-uninstall is the existing supported path if this ships as a
module).

**Concurrency:** none of these are hot-path tables for existing traffic;
no lock contention concern on an additive migration.

**Deployment ordering:** schema migration ships and sits inert before any
endpoint/UI referencing it ships — matches the project's own existing ADR
0012 precedent of "ship interfaces, zero behavior change, defer the rest."

**Risk estimate:** low. The entire change is additive; nothing existing is
altered, dropped, or backfilled.

## G. Security threat assessment

| Threat | Assessment |
|---|---|
| Cross-clinic privilege escalation | One checkpoint exists today (`create_user`'s client-supplied `clinic_id`), correctly defended by a target-clinic-admin check. No other endpoint in the audited tree accepts a client-supplied `clinic_id` for an authorization decision. The new `X-Clinic-ID` header must land through the *same* `get_clinic_context` membership check — no new trust surface if implemented as designed in §D. |
| IDOR (IDs from other clinics) | 14 modules audited; all foreign-ID lookups are clinic-checked. One gap: `budget`'s event consumer (§B.19) — recommend adding the same re-validation `recall_reminders` already does, for consistency, even though not exploitable today. |
| Tenant/clinic data leakage | Strict `clinic_id` scoping confirmed uniform. Patient records are strictly single-clinic (§B.25) — no cross-branch leak path exists because no cross-branch read path exists yet. |
| Stale permissions after revocation | Membership removal is immediate (not cached). Role/override changes are correctly cache-invalidated, single-instance. **Gap:** no shared cache store, so a multi-instance deployment could serve a stale grant from an instance that didn't receive the invalidation call — not a problem today (single instance), becomes one the moment horizontal scaling or SaaS is pursued. |
| Race conditions | Password-reset/set-password concurrent redemption already proven safe (row lock + version bump, prior session's work). Duplicate-email creation race: data-safe (DB unique index holds), but surfaces as an unhandled 500 instead of a clean 409 — low severity, UX only. |
| Background-job context confusion | The two patterns found (verifactu re-deriving clinic set live at execution time; recall_reminders re-validating a payload-carried `clinic_id`) are both correct. Formalize this as the explicit contract for all future async work (§D note); the event bus doesn't structurally enforce it today (§B.24), which is the one place a future event type could regress silently. |
| Patient privacy / cross-branch sharing | No sharing mechanism exists; strict isolation is the status quo and the recommended default going forward. Do not build Model B's "shared record" variants without a separate, explicitly approved design (per the directive's own instruction). |
| Session fixation / stale sessions after clinic removal | Covered by existing `token_version` mechanism for global revocation; per-clinic removal (`delete_user`) correctly leaves other-clinic sessions live and only blocks the removed clinic's membership check on next use — consistent with the directive's "removing a membership must revoke future access" requirement (it does, immediately, via the membership row's absence, not via token invalidation). |

## H. Module impact matrix

See §C's module list and §B.18-21 for the full per-module findings; no
module needs structural rework. Only two items carry forward into an
implementation backlog: `budget`'s event-consumer defense-in-depth gap
(§B.19), and formalizing clinic_id-in-payload as an enforced (not just
conventional) event contract (§B.24). Financial reporting and
multi-currency consolidation (§B.22-23) are **new subsystems**, not module
fixes — scope them as their own future investigation if/when organization
reporting is prioritized, not as part of this phase.

## I. Implementation phases

**Phase 0 (this document).** Investigation only. Stop here for approval.

**Phase 1 — Surface the multi-clinic capability that already works (Model A).**
Scope: `POST /auth/users/{id}/clinics` (or similar) to attach an existing
user to another clinic the caller administers (mirrors `create_user`'s
existing target-clinic-admin check, §B.9); fix `/auth/clinics` to return
every membership, not just `ctx.clinic`; add the `X-Clinic-ID` header to
`get_clinic_context` per §D. No schema change. Security controls: reuse
the existing membership check verbatim, add no new trust surface. Tests:
one user with two memberships + different roles, switching via header,
unauthorized clinic_id rejected, single-clinic behavior unchanged,
existing invite/set-password flow regression suite untouched. Acceptance:
a user can be added to a second clinic and the API correctly scopes
requests to whichever clinic the header names. Rollback: endpoint/header
are purely additive; remove the route if needed, zero data impact.

**Phase 2 — Frontend clinic switching.** Scope: switcher component in
`layouts/default.vue`, `useApi` header attachment, switch action calling
`auth.fetchUser()` + full reload (§D). No schema change. Security
controls: none beyond Phase 1 (frontend trusts the backend's own
authorization, doesn't duplicate it). Tests: switch triggers a reload and
every clinic-scoped list reflects the new clinic (no stale data),
permissions/nav update, multi-tab doesn't cross-contaminate. Acceptance:
a two-clinic demo user can switch in the UI and see correct, non-stale
data. Rollback: hide the switcher behind a feature flag if needed.

**Phase 3 — Organizations schema + module (Model B, data only).** Scope:
the migration in §F, shipped as an optional module per §E, zero behavior
change, zero new endpoints yet. Security controls: n/a (nothing reads the
new tables). Tests: existing single-clinic install migrates cleanly with
all-NULL `organization_id`; module installs/uninstalls cleanly per the
existing module contract. Acceptance: schema exists, nothing changes for
any existing install. Rollback: module uninstall drops the tables per the
existing uninstall-safety contract.

**Phase 4 — Organization endpoints + `require_org_permission`.** Scope:
org CRUD, org-membership CRUD, `require_org_permission` in core via the
lazy-import pattern (§D), first org-scoped endpoint (e.g. branch listing).
Security controls: org permission check is independent of and additive to
clinic-level `require_permission`; explicit test that an org owner
without a clinic membership still cannot read that clinic's patient data.
Tests: full organization test matrix from the directive's §13 (org admin
manages only authorized branches, cannot touch unrelated organizations,
independent clinics keep working, membership removal revokes org access
immediately, clinic ownership change doesn't silently grant patient
access). Acceptance: organizations exist and are governed independently
of clinical data access. Rollback: feature-flag the new endpoints off;
schema already proven reversible in Phase 3.

**Phase 5 — Consolidated reporting (deferred, separate investigation).**
Explicitly out of scope until Phase 4 ships and until multi-currency
handling is designed from scratch (§B.22-23) — do not attempt a "just sum
the invoices" shortcut.

## J. Explicit decisions requiring approval

**Product decisions:**
- Should admin-added-to-a-second-clinic be instant membership (matching
  today's `create_user` behavior, §B.11) or introduce an accept/decline
  step that doesn't exist anywhere in the codebase today? This is a real
  product choice, not a technical one.
- Is a membership-level active/inactive state (§B.10) wanted (suspend a
  user in one clinic without deleting history), or is hard removal
  (today's behavior) sufficient?
- Confirm: one clinic belongs to at most one organization (not
  many-to-many) — matches the stated business requirement but is worth
  one explicit sign-off since it's a hard constraint going into the schema.

**Technical decisions:**
- Approve the §F schema (two new tables + one nullable column) — the
  actual migration is gated on this approval and will not be written
  before it's given.
- Approve `X-Clinic-ID` as the selection contract, with query-param kept
  as a secondary accepted input and the JWT claim deliberately retired
  from consideration.
- Approve organizations shipping as an optional module (data) with a core
  lazy-import permission helper (§D), rather than putting the tables
  directly in core.
- Approve "full reload on clinic switch" as the frontend cache strategy
  over a larger per-module `useState` namespacing refactor.

## K. Final recommendation

Ship Model A's missing surface first (Phases 1-2) — it's low-risk,
no-schema-change, and makes an already-correct backend capability
actually usable. Treat Model B (Phases 3-4) as a separate, explicitly
approved follow-on once Model A is live and proven, using the optional-
module + core-lazy-import pattern this codebase already trusts for
exactly this shape of problem, rather than introducing a new
multi-tenancy paradigm next to the dormant (and unrelated) ADR 0012
tenancy work already on disk.
