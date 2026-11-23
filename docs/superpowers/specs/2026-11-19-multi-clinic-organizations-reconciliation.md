# Multi-clinic & organizations — Phase 0.5 reconciliation

**Mode: read-only.** Nothing modified. Builds on
`2026-11-19-multi-clinic-organizations-investigation.md` (Phase 0) —
not repeated here except where this pass changes its conclusions.
Three of Phase 0's recommendations are **revised** below, each because
tracing the full lifecycle this pass demanded surfaced a concrete problem
the earlier, shallower answer didn't: the schema placement (§1), the
clinic-selection persistence mechanism (§3/§4), and the "silent first
membership" fallback (§4). Say so plainly rather than defend the earlier
answer.

---

## 1. Reconciliation of Phase 0 findings

Phase 0's evidence stands. Three of its *recommendations* don't survive
this deeper pass:

- **Schema placement reversed.** Phase 0 proposed a nullable
  `clinics.organization_id` owned by the optional module's migration.
  Tracing the actual uninstall mechanics (below) shows this silently
  destroys core data with no safety net. **New recommendation: a
  module-owned association table, `clinics` never altered.**
- **Clinic-selection persistence reversed.** Phase 0 proposed tab-local
  `useState` + full reload. Tracing SSR/hydration (below) shows a
  `useState`-only value cannot survive a full reload at all (it's reset by
  construction) and cannot be known by the server-rendered first paint.
  **New recommendation: a plain, non-HttpOnly cookie, read via Nuxt's own
  `useCookie`, which is already the exact pattern this codebase uses for
  `dp_csrf`.**
- **"Silent first membership" fallback retracted.** Phase 0 kept today's
  `memberships[0]` default for the no-selection case. The new directive
  explicitly forbids this for multi-membership users, and is right to:
  **new recommendation: a multi-clinic user with no resolvable selection
  gets an explicit "selection required" signal, never a guess.**

Everything else in Phase 0 (the module tenancy audit, the license finding,
the dormant `app/core/tenancy/`, the financial-reporting gaps) is
unchanged and not re-litigated here.

---

## 2. Final recommended entity relationship model

```
users ──< clinic_memberships >── clinics
  │                                  │
  │                                  │  (module-owned, see §1)
  └──< organization_memberships >── organizations ──< organization_clinics >── clinics
```

- `organizations` (module-owned): `id`, `name`, `settings JSONB`,
  timestamps.
- `organization_memberships` (module-owned): `id`, `user_id → users.id`,
  `organization_id → organizations.id`, `role`, timestamps. Unique
  `(organization_id, user_id)`. **Deliberately has no FK to
  `clinic_memberships`** — an organization member need not be a clinic
  member anywhere (answers §2's "can an org admin manage an organization
  without being a clinic member" — yes, by construction, because this
  table's only required relationship is to `users`, never to
  `clinic_memberships`).
- `organization_clinics` (module-owned, **replaces** the nullable column
  idea): `id`, `organization_id → organizations.id`, `clinic_id →
  clinics.id`, `UNIQUE(clinic_id)` (a clinic can appear at most once —
  i.e., belong to at most one organization — enforced by a unique
  constraint on the FK column, not by nullability on `clinics` itself),
  timestamps. `clinics` the core table is **never altered**.

Independent clinic = no row in `organization_clinics` referencing it.
Nothing about `Clinic`'s own shape changes.

---

## 3. Authoritative clinic and organization authorization flows

**Clinic-scoped (unchanged from Phase 0, re-affirmed):**

```
get_current_user → get_clinic_context(header/query/fallback) → require_permission(perm)
```

Still the only path to patient/financial/clinical data. Nothing in this
document adds a second way to reach it.

**Organization-scoped (new, independent):**

```
get_current_user → require_org_permission(perm)
  = module_registry.is_active("organizations")?           ── no → deny (fail closed)
      └─ yes → lazy import OrganizationMembership, OrganizationClinic
               → EXISTS organization_membership WHERE user_id=caller
                                                   AND role grants `perm`
                                                   AND (no clinic scoping at all, OR
                                                        organization_id = (SELECT organization_id
                                                                           FROM organization_clinics
                                                                           WHERE clinic_id = :target_clinic))
```

**Explicitly authorized cross-clinic (new, composed from both):** an
endpoint that needs to act across every branch of one organization (e.g.
consolidated reporting) depends on **both** `require_org_permission` *and*
a loop over `require_permission`-equivalent checks for each clinic in
scope — it must enumerate the organization's clinics via
`organization_clinics` and still run the ordinary clinic-level permission
check per clinic, never a blanket bypass. This is what makes "org owner
does not automatically get clinical access" true as code, not policy: the
clinical gate (`require_permission("clinical.patients.read")`, etc.) is
never short-circuited, conditionally skipped, or given an org-role
escape hatch anywhere in this design.

**Fail-closed, corrected from Phase 0's sketch.** Phase 0 proposed reusing
`app/core/email/service.py`'s `create_provider_for_clinic` lazy-import
pattern (`from app.modules.notifications.models import
ClinicSmtpSettings`, inside the function body) as the precedent. Re-
reading it for this pass: **that existing function has no guard at all**
— it unconditionally imports and queries an optional module's table with
no `module_registry.is_active(...)` check first, and no
try/except around the query. If `notifications` were ever uninstalled,
that call would raise an unhandled DB error (`relation does not exist`),
not fail closed gracefully. That's a pre-existing fragility worth noting
to the project separately — but it means this design must **not** copy it
verbatim. `require_org_permission` adds the guard the precedent lacks:
check `module_registry.is_active("organizations")` (confirmed available,
`app/core/plugins/registry.py:82`) **before** the lazy import/query, and
treat "not active" exactly like "no matching membership" — deny the
org-level grant, fall through to whatever the clinic-level check alone
would have decided. A missing module degrades to "no org powers," never
to "unauthorized, let it through."

**Organization lifecycle:**
- **Creation / initial owner:** whoever creates an organization becomes
  its first `organization_memberships` row with an `owner` role, in the
  same transaction (mirrors `/auth/setup` creating the first admin
  membership atomically with the clinic, `router.py:206-234`).
- **Last-owner protection:** same shape as `_refuse_if_last_admin`
  (`router.py:701-724`), re-implemented for `organization_memberships`
  scoped to `role == "owner"` — an organization can never be left
  ownerless, same invariant, same pattern, new table.
- **Ownership transfer:** an explicit action (promote another member to
  `owner`, then optionally demote self) — never implicit, never a side
  effect of a clinic-level operation.
- **Membership removal:** deletes the `organization_membership` row; no
  cache to invalidate (the org-permission check is never cached, per §5
  of Phase 0's own cache-discipline finding — every check is a live,
  indexed-join query), so revocation is immediate by construction.
- **Privilege escalation check:** an organization role grants nothing
  beyond what `require_org_permission` explicitly tests for; it cannot
  reach `require_permission`'s grant set, because no code path
  constructs a `ClinicContext`/role string from an organization role —
  they remain structurally disjoint types.

---

## 4. Definitive frontend clinic-switching strategy

Tracing the full lifecycle exposed the actual problem with Phase 0's
tab-local `useState` idea: a full reload is a fresh page load, which
resets every `useState` to its default **by definition** — so "store the
selection in `useState`, then reload" loses the selection on the very
action meant to apply it. And even before reload: on first SSR render,
the server has no access to client memory at all, so `useState` alone can
never tell the server which clinic to render.

**Revised mechanism: a plain cookie, not `useState`.**

- `dp_clinic` — non-HttpOnly (JS must set it directly), `SameSite=Lax`
  like the other session cookies, holds just the selected clinic's UUID.
  Read/write via Nuxt's own `useCookie<string | null>('dp_clinic')` —
  **already the exact mechanism this codebase uses for the CSRF cookie**
  (`frontend/app/composables/useSessionRequest.ts:15`,
  `const csrf = useCookie<string | null>('dp_csrf')`). `useCookie` is
  isomorphic by design: on the server it resolves from the incoming
  request's `Cookie` header, on the client from `document.cookie` — no
  new SSR plumbing needed, and specifically **not** the `useSsrCookies.ts`
  rotation-relay machinery (`mergeCookieHeader`/`applySetCookies`), which
  exists only because the *session* cookies get rotated mid-render by a
  server-side refresh (`useSsrCookies.ts:1-13`); `dp_clinic` is never
  rotated by the backend, only ever written by the client, so none of
  that complexity applies.
- **Switch action:** set `dp_clinic` to the new clinic id, then force a
  full navigation reload (`window.location` replace of the current
  route). The browser sends the updated cookie with that reload request.
- **SSR:** reads `dp_clinic` via `useCookie`, attaches `X-Clinic-ID` on
  its own outgoing backend calls for that render — **the correct clinic's
  data renders on the very first paint, no flash, no hydration
  mismatch**, which is exactly the property Phase 0's `useState`-only
  design could not provide.
- **Hydration:** the client reads the same cookie value Nuxt already
  serialized into the SSR payload (`useCookie`'s normal behavior) — no
  separate client-side correction step needed, because the server and
  client agree on the value from the same source.
- **`useApi` (`frontend/app/composables/useApi.ts`):** reads the
  `dp_clinic` cookie and attaches `X-Clinic-ID` on every outgoing request,
  client and server alike, same call site that already attaches
  `csrfHeaders()`/`cookieHeaders()` today.
- **Auth state / permission refresh:** after the reload completes, the
  page's own normal bootstrap (`auth.init()` → `fetchUser()`) runs fresh
  against the new clinic, which is also when `/me`'s permissions get
  recomputed for the *selected* clinic (§5 below) — no separate refresh
  action needed, the reload *is* the refresh.
- **Pending requests:** a full navigation reload cancels all in-flight
  requests by browser default (the page is being torn down) — no manual
  cancellation logic needed.
- **All clinic-scoped caches:** every one of the ~30 unnamespaced
  `useState` keys Phase 0 found is reset by the same reload, for free, in
  one place, including every module added after this ships — still the
  simplest fix, now for the right underlying reason (the reload isn't
  just "nice for cache hygiene," it's the only way the new clinic
  actually takes effect on SSR at all).
- **Browser back/forward:** the cookie persists across history navigation
  (it's not tied to a particular history entry), so back/forward within
  the same clinic selection works normally; switching clinics is always a
  deliberate action (not a history event), so there is no "back button
  un-switches my clinic" surprise to design around.
- **Multiple tabs:** **this is a real, accepted trade-off, not an
  oversight.** A cookie is shared across tabs — switching in tab A does
  affect tab B's next request. This matches how session cookies already
  work in this app (ADR 0023 — auth is already shared cross-tab), and
  matches how comparable products (Slack workspace switch, GitHub org
  switch) behave: "current context follows you across tabs" is the common
  pattern, not the exception. A user who deliberately wants two different
  clinics open in two tabs simultaneously is a real but narrow case this
  design does not solve, and solving it would require a tab-scoped session
  model this app's auth doesn't have today either — out of scope, named
  explicitly rather than silently unaddressed.
- **Membership revocation mid-session:** if the cookie names a clinic the
  user no longer belongs to, `get_clinic_context` already 403s on it
  (unchanged, Phase 0 confirmed this works) — the frontend's response
  interceptor should catch that specific 403 and clear `dp_clinic`,
  re-triggering the "selection required" flow (§5's `/me` behavior)
  rather than showing a generic error.

**Download links** (media/documents — confirmed in Phase 0 to require an
authenticated, clinic-scoped request every time, no signed URLs) are
plain `<a href>`/navigation requests, which **cannot carry a custom
header**. For these specifically, the frontend must append `?clinic_id=`
to the URL (reading the same `dp_clinic` cookie value) — this is not a
competing selection mechanism, it's the documented channel reserved for
requests that structurally can't use a header (see §4 of the next
section).

---

## 5. Secure membership lifecycle

**Two honest tiers, not one — this is the direct answer to "determine
whether a secure implementation is possible without schema changes, and
identify precisely which capabilities would require migrations":**

**Tier 1 — admin-attaches, no schema change.** An admin of clinic B adds
an existing user (by email) as an instant, active member of clinic B.
Reuses the existing `ClinicMembership` table and the existing
target-clinic-admin check already proven correct in `create_user`
(`router.py:554-568`) — the smallest-diff endpoint Phase 0 already
sketched. Notification of the added user reuses the existing email
infrastructure (no schema needed for that either). **What this tier does
not solve:** the added user never affirmatively consents before gaining
access — membership is live the instant the admin acts, identical in
spirit to how `create_user` already grants a brand-new account instant
membership today (Phase 0, §B.11) so this isn't a new weakening, just the
same existing trust model extended to existing accounts. Enumeration risk
is unchanged from today's `create_user`: this stays an authenticated,
admin-only, already-elevated-trust action, not a public email-lookup
surface — the enumeration concern the directive raises is better read as
a *consent* concern (should the user get a say before being enrolled),
not a *privacy-leak* concern (an admin already has standing to know
whether an email is registered, the same as today).

**Tier 2 — invite-and-accept, requires one new table.** If consent before
access is required (the directive's "preventing unwanted silent
enrollment" reads as wanting exactly this), the membership row must not
exist until the invited user accepts. That needs somewhere to hold a
*pending* grant distinct from an active one — `ClinicMembership` has no
such state (Phase 0, §B.10) and overloading it with a status column
would make every existing query that assumes "row exists = active
member" (every one of them, today) need an extra `WHERE status='active'`
clause everywhere, which is a worse, more error-prone change than a new
table. **New table required:** `clinic_membership_invitations` — `id`,
`clinic_id`, `invited_user_id`, `role`, `invited_by`, `status`
(`pending`/`accepted`/`revoked`/`expired`), `created_at`, `expires_at`,
`responded_at`. Unique partial index on `(clinic_id, invited_user_id)
WHERE status='pending'` prevents duplicate concurrent invitations for the
same pair (answers "concurrency and duplicate invitations" directly —
same idiom as the existing `uq_clinic_memberships_clinic_user`
constraint, just scoped to the pending subset). Acceptance consumes a
signed token exactly like the existing invite-token JWT
(`create_invite_token`, `service.py:270-284`) with a new `type:
"clinic_invite"` claim and the row-lock-then-consume pattern already
proven in `set_password_from_invite` (`router.py:653-698`,
`test_set_password_race.py`) — the **`ClinicMembership` row is created
only on acceptance**, inside that same locked transaction, which is what
actually prevents silent enrollment (nothing exists until the user acts).
Revocation of a pending invite = flip `status` to `revoked` before
acceptance — trivial, and gives an admin something to list/revoke, which
a bare stateless JWT alone never could (this is *why* the table is needed
even though the JWT pattern alone is otherwise sufficient for the
cryptographic part — Phase 0 and this directive both separately ask for
"pending invitations" and "revocation of pending invitations" as visible,
admin-manageable things, which requires a row to exist, not just a token
in someone's inbox). Suspension-vs-removal and last-admin protection are
unchanged — they're `ClinicMembership`-level concerns, orthogonal to
whether the row was created via Tier 1 or Tier 2. Audit history: both
tiers should log a security-style event (`logger.info`, same convention
established in the password-recovery work this session) — invitation
issued, accepted, revoked, expired.

**Recommendation:** ship Tier 1 first (no schema, smallest diff, matches
existing trust model exactly); treat Tier 2 as its own explicitly-approved
schema addition if/when "consent before enrollment" is confirmed as a
real product requirement rather than assumed.

---

## 6. Comparison of rejected alternatives

| Area | Rejected | Why |
|---|---|---|
| Org schema | Nullable `clinics.organization_id` (Phase 0's own proposal) | `alembic downgrade <module>@-N`'s uninstall path (`docs/technical/creating-modules.md:502-520`) walks only the module's own migrations; the backup step that precedes it dumps only `_tables_for(module)` — the module's own declared models (`processor.py:275,280`). A column the module's migration bolted onto `clinics` is covered by neither the branch isolation nor the backup — uninstall would drop it with zero safety net, silently discarding every clinic's organization assignment. `clinics` must never be touched by the optional module's migrations. |
| Clinic selection | Tab-local `useState` + reload (Phase 0's own proposal) | `useState` is reset by a full reload by construction, and is invisible to SSR's first paint regardless. Cannot actually satisfy "survives the reload" — the literal question this pass was asked to answer. |
| Clinic selection | Selected-clinic cookie, but keep the fallback silent | The new directive explicitly forbids silently picking `memberships[0]` for a multi-clinic user; a cookie alone doesn't fix that, it only fixes persistence. Needed both changes together. |
| Org-permission guard | Copy `create_provider_for_clinic`'s lazy-import pattern as-is | That function has no `is_active` guard and no exception handling around the query — it is not actually fail-closed today. Copying it verbatim into an authorization path would propagate a latent crash-on-uninstall bug into security-critical code. Added the missing guard instead. |
| Membership lifecycle | Single tier, always instant (admin-attach only) | Satisfies "no schema change" but not "preventing unwanted silent enrollment" if that's a real requirement — presented both tiers so the product decision is explicit, not defaulted. |
| Membership lifecycle | Single tier, always invite-and-accept | Would add schema-change friction to the common, lower-risk case (admin already manages this clinic, wants to add a known colleague) for no benefit when consent isn't actually a concern for that admin's use case. |
| X-Clinic-ID conflict handling | Header silently wins over query when both present and disagree | Rejected in favor of an explicit 400 — consistent with the directive's broader "do not silently choose" principle; a client sending two disagreeing values is a client bug worth surfacing, not quietly resolving. |

---

## 4b. Explicit clinic-context contract (full answer)

- **Precedence:** header (`X-Clinic-ID`) > query (`?clinic_id=`) >
  cookie-derived-header (same as header, since the frontend's `useApi`
  *is* what turns the cookie into the header — there is no third
  backend-side input, only two: header and query).
- **Conflict (header and query both present, disagree):** `400` —
  "Conflicting clinic selection" — not silently resolved either way.
- **No selection, exactly one membership:** resolve automatically, zero
  behavior change from today — there is no ambiguity to hide.
- **No selection, multiple memberships:** **do not** fall back to
  `memberships[0]`. Return `409` with a machine-readable body (e.g.
  `{"error": "clinic_selection_required", "clinics": [...]}`) so the
  frontend can prompt instead of guessing. This is the direct fix for
  the directive's "do not silently choose a nondeterministic first
  membership" instruction.
- **Invalid/unauthorized clinic id:** unchanged, existing `403`
  (Phase 0 confirmed this already works correctly).
- **Endpoints that must not require clinic selection:** `/auth/login`,
  `/auth/refresh`, `/auth/logout`, `/auth/setup`, `/auth/forgot-password`,
  `/auth/reset-password` — none of these depend on `get_clinic_context`
  today and none should start. `/auth/me` already doesn't depend on it
  either (`get_me` depends only on `get_current_user`,
  `router.py:460-464`) — it's the one endpoint a multi-clinic user with no
  selection yet can always call to learn their `clinics[]` list and pick.
- **`/auth/me` / `/auth/refresh` role behavior:** today's "use
  `memberships[0]`'s role for permissions" (the router's own "MVP"
  comment) must change the same way `get_clinic_context` does — if a
  selection (header/query/cookie) is present, compute `permissions` for
  that clinic; if the user has multiple memberships and no selection,
  return `permissions: []` plus the full `clinics[]` array (already
  present) rather than silently defaulting — same principle as the 409
  above, applied to this endpoint's own quieter version of the same
  silent-default problem.
- **CORS:** no change needed — `allow_headers=["*"]`
  (`backend/app/main.py:165`) already permits a new custom request
  header.
- **Downloads:** covered in §4 — query param is the required channel
  here, not a legacy fallback, because plain navigation can't set custom
  headers. Name it the same way (`clinic_id`) for consistency.
- **WebSockets / real-time:** not applicable — confirmed no WebSocket
  infrastructure exists anywhere in this codebase (`grep -rn websocket`
  across `app/` and `frontend/app` returns no real hits).
- **Deprecation policy:** revise Phase 0's framing. The query parameter
  is not a deprecated legacy path to phase out — it's the permanent,
  necessary channel for non-fetch requests (downloads). Header is the
  channel for fetch/XHR. Two permanent, complementary channels for two
  different request mechanics, not primary + legacy.

---

## 7. Exact list of proposed schema changes (unapplied, pending approval)

**Gate 2 (membership, Tier 2 only — optional, see §9):**
- New table `clinic_membership_invitations` as specified in §5.

**Gate 3 (organizations):**
- New table `organizations`.
- New table `organization_memberships`.
- New table `organization_clinics` (`UNIQUE(clinic_id)`).
- **`clinics` itself: zero changes.** This is the corrected position from
  Phase 0.

No change under Gate 1 (Model A surface work needs no schema at all —
reconfirmed).

---

## 8. Phased implementation plan

**Phase 1 (Gate 1 — no schema).** Attach-existing-user-to-clinic endpoint
(Tier 1, §5); `/auth/clinics` returns every membership; `X-Clinic-ID`
header + query precedence + 409-on-ambiguous-selection in
`get_clinic_context`; `/me`/`/refresh` stop defaulting to
`memberships[0]`'s role when ambiguous. Frontend: `dp_clinic` cookie,
switcher UI, `useApi` header attachment, reload-on-switch, download-link
query param. **Tests:** two memberships, different roles, header
switches correctly; no-selection 409 for multi-membership, auto-resolve
for single; conflicting header+query → 400; revoked-mid-session 403
handled; SSR renders the cookie-selected clinic on first paint (no
flash); every existing single-clinic regression test unchanged.
**Rollback:** every change here is additive (new endpoint, new optional
header, widened response arrays); remove/hide behind a flag with zero
data impact.

**Phase 2 (Gate 2 — membership schema, only if Tier 2 is approved).**
`clinic_membership_invitations` table + issue/accept/revoke/expire
endpoints, reusing the JWT+row-lock pattern already proven for
set-password. **Tests:** full matrix from §5 (duplicate pending invite
rejected, concurrent accept race mirrors `test_set_password_race.py`,
revoked invite can't be accepted, expired invite rejected, audit log
entries for each transition). **Rollback:** drop the one new table; no
other table is touched.

**Phase 3 (Gate 3 — organizations schema).** The three new tables from
§7, shipped as an optional, `removable: True` module with its own
Alembic branch, zero new endpoints yet. **Tests:** fresh install
round-trips clean (install → uninstall → "DB returns to pre-install
schema," the project's own existing smoke-test bar,
`creating-modules.md:1456-1457`); `clinics` is provably untouched by the
module's migrations (schema diff before/after install is empty on the
core table). **Rollback:** standard module uninstall — this is the
scenario §1 specifically re-derived a safe design for.

**Phase 4 (Gate 4 — organization features).** `require_org_permission`
(with the fail-closed guard from §3), org CRUD, org-membership CRUD
(create/last-owner-protect/transfer/remove per §3), first org-scoped
endpoint. **Tests:** org owner without any clinic membership still gets
403 on every clinical endpoint; org admin of org A gets 403 on org B;
uninstalling the module mid-use degrades org-level checks to "deny" (not
an unhandled error) on the next request; independent (non-organization)
clinics are provably unaffected end to end. **Rollback:** feature-flag
the new endpoints off; schema already proven reversible in Phase 3.

**Deferred, unchanged from Phase 0:** consolidated/cross-currency
reporting — still a from-scratch subsystem (no exchange-rate
infrastructure exists anywhere), still its own future investigation, not
part of any gate above.

---

## 9. Remaining product decisions

- **Tier 1 vs Tier 2 for existing-user invitations** (§5) — does consent-
  before-enrollment matter enough to justify the extra table? This is the
  single biggest remaining product call.
- **Organization role set** — what exactly can `owner` vs `admin` vs
  `reporting_only` do at the organization level? Sketched illustratively
  in §2/§3, not finalized.
- **Is a 409 "selection required" acceptable UX**, or should login itself
  ask a multi-clinic user to pick before landing anywhere? (Either is
  compatible with the backend design in §4b; this is a frontend-flow
  choice, not an architecture one.)
- **Cross-tab "current clinic follows you"** (§4) — confirmed as the
  accepted trade-off here; flagging once more explicitly since it's a
  real UX change for anyone who currently expects tab independence (no
  one does today, since switching doesn't exist yet, but worth a
  deliberate yes).

## 10. Explicit approval gates

- **Gate 1 — Model A surface, no schema.** §8 Phase 1. Can proceed
  independently of every gate below.
- **Gate 2 — membership-related schema.** §8 Phase 2, only if Tier 2
  (§5) is chosen. Independent of Gate 3/4 — does not require
  organizations to exist.
- **Gate 3 — organization schema.** §8 Phase 3. Requires Gate 1 to have
  shipped first only in the sense that it reuses the same
  `require_permission`/`ClinicContext` primitives Gate 1 exercises more
  thoroughly; not a hard technical dependency, a sequencing preference.
- **Gate 4 — organization features and reporting.** §8 Phase 4. Hard
  dependency on Gate 3 (needs the tables). Consolidated/multi-currency
  reporting explicitly **not** included in this gate — still deferred,
  still its own future investigation.

No implementation changes were made. No migrations were created or
applied. Approval from Phase 0 is not assumed to carry forward to the
schema specified here — Gates 2 and 3 each need their own explicit
sign-off per the schema in §7.
