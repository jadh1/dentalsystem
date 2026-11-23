# Multi-clinic & organizations — targeted design correction (round 2)

**Mode: read-only.** Nothing modified. Scoped to exactly the four issues
raised against the Phase 0.5 reconciliation
(`2026-11-19-multi-clinic-organizations-reconciliation.md`). Everything
else in that document and in Phase 0 stands unchanged and is not
repeated here.

---

## 1. Cross-tab safety — corrected decision

**The `dp_clinic` cookie design from Phase 0.5 is withdrawn.** Tracing
the concrete failure mode: Tab B has an unsaved budget/billing form open,
rendered against clinic Y. The user switches clinics in Tab A. `useApi`
reads the cookie **at request time**, not at page-render time — so if Tab
B's user now submits that stale form, the write goes out carrying
`X-Clinic-ID` for whatever clinic Tab A most recently selected, not the
clinic the form was ever shown against. That is a silent cross-tenant
write, exactly the class of bug CLAUDE.md's "every query MUST filter
`clinic_id`" rule exists to prevent — just moved from the query layer to
the request layer. A shared, mutable, per-origin cookie cannot give the
"displayed clinic = submitted clinic" guarantee, no matter how it's read.

**Corrected mechanism: the clinic lives in the page's own URL, as a query
parameter, not in any shared storage.**

Considered path-segment routing (`/c/:clinicId/patients/...`) first,
since it's the more common pattern and was the user's own suggested
direction. Rejected it specifically for this codebase: product pages are
not centralized — they're authored per-module, across ~40 independent
Nuxt layers (`backend/app/modules/*/frontend/pages/**`), each owning its
own route tree today. Physically renesting every module's page directory
under a new `c/[clinicId]/` parent would touch every module layer at
once — the "unrelated architecture changes" this correction was told to
avoid, and a direct conflict with the project's module-isolation rule
(CLAUDE.md: "respect module isolation... do not create cross-module
dependencies"). A query parameter achieves the identical guarantee
(bound to the URL, therefore bound to the tab/history entry, therefore
immune to another tab's state) without moving a single existing page
file.

**Design:**

- Every authenticated route carries `?clinic=<id>` once a clinic is
  selected. The value is **never read from a cookie by `useApi`** — only
  from `useRoute().query.clinic` (client) / the request URL Nuxt already
  has (SSR, free, no new plumbing — this is the one place this design is
  *simpler* than the withdrawn cookie approach, since SSR already sees
  the full URL including its query string on the very first request, with
  no cookie-forwarding dance needed at all).
- One new global Nuxt middleware, `frontend/app/middleware/clinic-
  context.global.ts`, alongside the existing `auth.global.ts`/`module-
  gate.global.ts` (confirmed pattern, `frontend/app/middleware/`). On
  every navigation: if `?clinic=` is present, validate it's one of the
  user's known memberships (from `/me`'s `clinics[]`, already fetched) and
  let it through unchanged; if absent, re-attach the **current** tab's
  already-active clinic (read from the *previous* route's query, i.e. Vue
  Router's `from` object — not from any shared storage) so that ordinary
  in-app navigation (`<NuxtLink to="/patients/123">`, no module file
  touched) keeps carrying the same clinic forward automatically, exactly
  once, centrally. A multi-clinic user with literally no prior selection
  in this tab (fresh tab, nothing in `from`) and no `?clinic=` is routed
  to a clinic-picker page.
- `useApi` (`frontend/app/composables/useApi.ts`) sources `X-Clinic-ID`
  from `useRoute().query.clinic` on every call, client and server.
- **Switching clinics is a real navigation**, not a cookie mutation: the
  switcher action calls `navigateTo({ query: { ...route.query, clinic:
  newId } })` on the *current* route. Vue Router's navigation already
  does the right thing here — new URL, new data fetch, and (per Phase
  0.5's unchanged finding) a full reload is still triggered to flush the
  ~30 unnamespaced `useState` caches. This reload only ever affects the
  tab that performed the switch; Tab B's URL, and therefore Tab B's
  `?clinic=`, is untouched by construction — **there is no shared state
  left to leak through**, which is the actual fix, not merely a
  mitigation.
- **Downloads** (Phase 0.5 §4's special case) need no separate mechanism
  anymore: a download link built from a page that already carries
  `?clinic=` in its own URL simply reads the same `route.query.clinic`
  to construct its `?clinic_id=` query parameter on the API call — one
  code path instead of two.
- **"Last used clinic" convenience** (pure UX, not an authorization
  input): a `dp_last_clinic` cookie may still exist, but strictly as a
  **redirect hint** consulted only by the bare `/` entry route to decide
  where to send a user who hasn't picked anything yet in this tab. It is
  never read by `useApi`, never attached to any backend request, and
  never affects an already-open tab's behavior — demoting it from "the
  mechanism" (Phase 0.5) to "a landing-page nicety" closes the hole.

**Backend:** no change from Phase 0.5 — `get_clinic_context`'s
header/query/409-on-ambiguous contract is untouched; this correction is
entirely about how the frontend sources the value it was always going to
put in `X-Clinic-ID`/`?clinic_id=`.

**Tests (new, specific to this correction):**
- *Concurrent-tab:* Tab A on `?clinic=X`, Tab B on `?clinic=Y`; switch in
  A; assert Tab B's next request (simulated: a second independent route/
  composable instance) still carries `clinic=Y`.
- *Pending-write:* Tab B holds an unsaved form bound to `clinic=Y`; switch
  happens in A; submit from B; assert the request carries `clinic=Y`,
  never `X` or anything from A, and is accepted/rejected purely on B's
  own membership in Y.
- *Cache:* switching within one tab still triggers the full reload and
  every clinic-scoped list reflects the new clinic post-reload (Phase
  0.5's existing test, re-confirmed under the new mechanism).
- *Download:* a download link generated on a `?clinic=Y` page requests
  `?clinic_id=Y`, independent of any other tab's state.
- *Hydration:* SSR-rendered markup and client-hydrated markup agree on
  clinic with zero mismatch, because both read the identical request URL
  — assert no hydration warning and no double-fetch-with-different-
  clinic on mount.
- *Fresh tab, no prior selection, multi-clinic user:* lands on the
  picker, never silently resolves to a membership.

---

## 2. Organization permissions — precise authorization matrix

Mirrors the existing, trusted static-map pattern
(`backend/app/core/auth/permissions.py`'s `ROLE_PERMISSIONS`) instead of
inventing a new shape:

```python
ORG_ROLE_PERMISSIONS: Final[dict[str, list[str]]] = {
    "owner":    ["org.manage", "org.reporting.read"],
    "admin":    ["org.manage", "org.reporting.read"],
    "reporting_only": ["org.reporting.read"],
}
```

| Capability | Gate | Can this role also read patient/financial line-items? |
|---|---|---|
| Create org, invite/remove org members, assign org roles, manage branch list | `require_org_permission("org.manage")` | No — this permission string grants nothing clinic-side; no code path consults it in `require_permission`. |
| List branches/org metadata (names, ids, headcounts) | `require_org_permission("org.manage")` **or** `("org.reporting.read")` | No — response model carries no patient/financial fields (enforced below). |
| Consolidated aggregate report (e.g. total revenue by branch, this month) | `require_org_permission("org.reporting.read")` | **No — structurally, not just by convention.** See enforcement below. |
| Drill into one clinic's individual invoices/payments | `require_permission("billing.invoices.read")`, ordinary clinic-level, scoped to `ctx.clinic_id` | Requires an actual `ClinicMembership` + clinic role grant in that specific clinic. An org role, of any kind, satisfies none of this — `require_org_permission` and `require_permission` read disjoint tables (`organization_memberships` vs `clinic_memberships`); nothing bridges them. |
| View/search a patient record, odontogram, clinical notes, imaging | `require_permission("clinical.patients.read")`, clinic-level only | Same as above — no org role reaches this, by construction, not by a check that could be forgotten. |

**The structural control is the response schema, not just the
dependency.** The aggregate-reporting endpoint's Pydantic response model
is declared with only `clinic_id`, `clinic_name`, and pre-aggregated
numeric fields (`total_revenue: Decimal`, `invoice_count: int`, etc.) —
there is no `patient_id`, no `invoice_id`, no line-item list anywhere in
that model, so even a bug in the permission check could not leak a
record-level row through this endpoint; the shape of the data it's
capable of returning is the second, independent line of defense. The
query itself is a `GROUP BY clinic_id` aggregate against
`organization_clinics`-scoped clinic ids, never a row-level `SELECT *`.

**Org creation / ownership, re-affirmed from Phase 0.5, unchanged:**
atomic owner assignment at creation, `_refuse_if_last_admin`-shaped
last-owner protection scoped to `organization_memberships`, explicit
transfer action, immediate revocation on membership removal (no cache).

---

## 3. Membership lifecycle — invitation-and-acceptance is now the
preferred path

Phase 0.5 presented two tiers and defaulted to the no-schema one first.
Corrected: **invitation-and-acceptance (Tier 2) is the recommended design
for inviting an existing user into another clinic**, specifically because
instant admin-attach cannot give consent, and consent is the actual
requirement here. The schema it needs stays behind its own gate
(Gate 2), unchanged in position, just no longer framed as optional.

**Authenticated acceptance — the concrete bug this closes.** The
*existing* brand-new-user invite flow (`/set-password`) has no "current
user" to check against — there's no account yet, so trusting the token's
`sub` outright is correct there. An existing-user invite is different: an
attacker who intercepts the invite email/link could otherwise log into
**their own**, unrelated account and redeem someone else's clinic
invitation for themselves. The acceptance endpoint must therefore require
**both** a valid pending-invitation token **and** an authenticated
session, and explicitly check `token.invited_user_id ==
current_user.id`, 403 on mismatch. This is a new check with no analogue
in the existing invite flow — call it out explicitly in review, it's the
one place this design isn't just "reuse the existing pattern."

**Schema** (unchanged from Phase 0.5 §5, restated for completeness, still
Gate 2):

`clinic_membership_invitations` — `id`, `clinic_id`, `invited_user_id`,
`role`, `invited_by`, `status` (`pending`/`accepted`/`revoked`/`expired`),
`created_at`, `expires_at`, `responded_at`. Partial unique index
`(clinic_id, invited_user_id) WHERE status='pending'`.

**Concurrency, the correct way — mirrors the one test idiom this
codebase already trusts for exactly this shape of problem
(`test_set_password_race.py`):** accept locks the invitation row `SELECT
... FOR UPDATE`, re-checks `status=='pending'` under the lock, and only
then creates the `ClinicMembership` row and flips status, atomically. A
losing concurrent accept sees `status` already flipped and gets a clean
"already accepted/revoked" error, never a double membership. **Duplicate
concurrent invitations** (two admins, or one admin double-clicking) hit
the partial unique index — catch the `IntegrityError` and return a clean
409 ("already has a pending invitation"), explicitly **not** repeating
Phase 0's own finding #12 (the unhandled 500 on `create_user`'s duplicate-
email race) — this is the same bug class, now known, and must not be
reintroduced here.

**Role changes before acceptance:** admin may update a still-`pending`
invitation's `role` directly (simple gated `UPDATE`), no need to revoke
and reissue. Role changes **after** acceptance are the existing, already-
correct `update_user`/`ClinicMembership.role` path — invitations only
govern the pre-acceptance window.

**Expiry:** the JWT's own `exp` is the real security boundary (an expired
token fails to decode regardless of the DB row's `status`); the DB
`status` is reconciled lazily at accept-time (`expires_at < now()` →
treat and record as `expired`) for admin-facing "pending invitations"
list hygiene, not as a second security check.

**Revocation:** admin-gated, flips `status` to `revoked`, only while
still `pending` — the same row lock that protects concurrent acceptance
also resolves an accept-vs-revoke race (whichever transaction gets the
row first wins; the other's action correctly no-ops or errors).

**Account identity matching:** `invited_user_id` is resolved once, at
issuance, from the admin-provided email (same lookup `create_user`
already does) — not re-resolved by email at acceptance time, so a
post-invite email change on the account doesn't silently redirect the
invitation to someone else. Re-verify `is_active` on the resolved user at
acceptance (mirrors `set_password_from_invite`'s existing re-check,
`router.py:686`).

**Audit history:** every issue/accept/revoke/expire transition gets a
structured `logger.info`/`logger.warning` entry — same convention this
session's password-recovery work already established — no new audit
table; the invitation row itself plus these log lines are the trail.

---

## 4. Module uninstall safety for a populated organizations module

**Verified, concretely, not asserted:**

- `_dump_tables` (`app/core/plugins/processor.py:342-379`) runs `pg_dump
  --data-only --no-owner`, producing a genuine, replayable SQL file under
  a timestamped path, for exactly `_tables_for(module)` — the module's
  own declared models. Because §1's earlier correction (association
  table, `clinics` never altered) means **all** organization data lives in
  those three module-owned tables, this backup step — already proven and
  already wired into the uninstall pipeline *before* `migrate_down` runs
  (`processor.py:273-309`, sequential awaits: backup completes, then
  lifecycle hook, then `delete_data`, then the downgrade) — genuinely
  covers everything. This is the direct payoff of rejecting the nullable-
  column design: nothing organization-related is left uncovered.
- **Restoration is honest, not automated.** Grepped for a `restore`
  function across the plugin system: none exists. Recovering from a
  backup today is a manual operator procedure: reinstall the module
  (recreates the three empty tables via its own migration), then run
  `psql <DATABASE_URL> < <logged backup_path>.sql` by hand. State this
  plainly in any ops runbook — don't imply a one-click restore exists.
- **"Disable" is not currently wired to anything.** `ModuleState.DISABLED`
  exists in the enum (`app/core/plugins/state.py:14`) and is already
  handled safely by the orphan-detector (`service.py:367`), but grepping
  the entire plugin system turns up **zero code that ever transitions a
  module into it** — no processor method, no API route. Recommending that
  organizations rely on this state today would be recommending a feature
  that doesn't exist. **Correction stays deliberately out of the generic
  module lifecycle** (wiring up `DISABLED` would be exactly the kind of
  "unrelated architecture change" this round was told to avoid) and
  instead proposes a narrower, self-contained answer:

  **Recommended "disable" policy for v1: don't expose the organizations
  UI/routes.** Since `require_org_permission` already fails closed via
  `module_registry.is_active("organizations")` (§3 of the prior
  correction — confirmed this check already works correctly for *any*
  non-`INSTALLED` state, because `is_active()` is a plain in-memory set
  populated only for modules the registry actually activated,
  `registry.py:73-83`), simply not routing the frontend to org pages makes
  the feature fully inert with **zero data risk and zero new backend
  machinery** — nothing is dropped, nothing is migrated, it's just not
  reachable. This is the correct default "temporarily off" answer, not the
  heavier module uninstall.

**Policy, stated explicitly:**
1. **Soft disable (recommended, zero risk):** stop routing to org
   features. Fully reversible instantly. No schema, no data touched.
2. **Uninstall (existing mechanism, verified safe for this schema):**
   runs the real backup first (already sequenced correctly), then drops
   only the module's own three tables; `clinics` is never touched (§1 of
   the prior correction). Safe **specifically because** of the association-
   table design — would not have been safe under the withdrawn nullable-
   column design.
3. **Restoration:** manual — reinstall, then `psql` replay of the logged
   backup file. Document this precisely; do not claim more automation
   than exists.
4. **Membership-history note:** `organization_memberships` removal
   (ordinary, non-uninstall) is a hard delete, same as `ClinicMembership`
   today (Phase 0's own finding) — no new history table proposed (that's
   a separate, larger retention decision), but every create/role-change/
   removal gets a structured log line (same convention as §3's invitation
   audit trail) so there is at least a durable log-based trail even though
   the live table only reflects current state.

---

## Updated implementation sequence

Supersedes Phase 0.5 §8 only where it changes:

- **Gate 1 (Model A surface, no schema):** unchanged, plus the frontend
  mechanism is now query-param + global middleware (§1 here) instead of
  a cookie. No backend change either way.
- **Gate 2 (membership schema):** unchanged table design, **now the
  recommended path rather than optional**, with the authenticated-
  acceptance check (§3) as a hard requirement, not a nice-to-have.
- **Gate 3 (organization schema):** unchanged from the prior correction
  (association table, `clinics` untouched) — now additionally confirmed
  safe end-to-end against the real uninstall/backup mechanics (§4).
- **Gate 4 (organization features):** add the `ORG_ROLE_PERMISSIONS` map
  and the aggregate-endpoint response-schema control (§2) as explicit,
  testable acceptance criteria, not just a design note.

No code changes, migrations, commits, or deployments were made. Waiting
for approval before any gate opens.
