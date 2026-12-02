# 0047 — SSR clinic resolution must complete before module nav fetch

- **Status:** accepted
- **Date:** 2026-12-01
- **Deciders:** Dentisflow core maintainer
- **Tags:** multi-tenancy, ssr, bugfix

## Context

Found while writing the Phase 6 browser-security E2E scenarios for clinic
switching (the first real test of this app with a genuinely multi-clinic
user — `admin@demo.clinic` previously only ever had one membership).
Every server-side render for that user logged:

```
useModules: backend fetch failed — [GET] "http://backend:8000/api/v1/modules/-/active": 400 Bad Request
```

Traced to a real initialization-order race in `layouts/default.vue`:
`useClinic()` (line 6) starts its own clinic resolution via an
`immediate: true` watcher whose callback is `async` — calling it does
**not** block the surrounding `<script setup>`, it just schedules the
callback, which runs up to its first `await` and then returns control.
`useModules().ensureLoaded()`, explicitly `await`ed on the server two
lines later (a deliberate fix for an earlier SSR-payload race, per that
code's own comment), had no ordering guarantee relative to the clinic
resolution — it could, and did, run while `useClinic()`'s
`currentClinic` was still `null`.

`useApi()`'s own clinic-scoping only injects `clinic_id` when
`currentClinic.value` is truthy; when null, the param is silently
omitted. With exactly one membership this was invisible — `/auth/clinics/
{id}` has an unambiguous single-membership fallback. Once an account has
more than one clinic, `get_clinic_context`'s K-3 fix (Q.20) correctly
400s: "clinic_id is required: this account has access to multiple
clinics." The failure degrades gracefully (`useModules.ts`'s own
`catch` falls back to the host-shell-only nav), so there was no crash —
just a silently broken sidebar (missing every module's nav items) on
every SSR render for any multi-clinic user, undetected until a real
multi-clinic account existed to test against.

## Decision

`layouts/default.vue` explicitly awaits `clinic.fetchClinic()` before
`ensureLoaded()` on the server, establishing the ordering the two
composables' own independent initialization never guaranteed. A
redundant resolution (the watcher's own call may already be in flight)
is an accepted, harmless duplicate `GET` — both resolve to the same
clinic; this is a correctness fix, not a performance one.

## Consequences

### Good

- Deterministic SSR ordering: `currentClinic` is guaranteed resolved
  before anything that depends on it reads it.
- Zero behavior change for single-clinic accounts (the only population
  that existed when this shipped) — the bug was invisible precisely
  because no account had ever had >1 membership until this pass's own
  E2E precondition script created one.

### Bad / accepted trade-offs

- A possible redundant `fetchClinic()` call per SSR request (the
  watcher's own `immediate` call and this explicit one can both fire) —
  cheap, idempotent, not worth the complexity of cross-request-safe
  promise-sharing to eliminate (a shared in-flight-promise approach was
  considered and rejected — see Alternatives).

## Alternatives considered

- **A shared in-flight promise so a second caller awaits the first's
  result instead of starting a redundant one.** Rejected — a
  module-level `let` holding a `Promise` would leak across concurrent
  SSR requests from *different* users in the same Node process (classic
  Nuxt SSR shared-mutable-state bug), and `useState` can't hold a
  `Promise` safely (devalue can't serialize it for hydration). The
  harmless-duplicate-GET trade-off is simpler and has no such risk.
- **Make the `immediate: true` watcher skip firing on the server
  entirely**, leaving the explicit layout call as the sole SSR trigger.
  Not pursued this pass — `useClinic()` is called from ~20+ other
  components across the app; changing its own internal behavior risks a
  wider blast radius than the two-line layout fix, for the same result.

## How to verify the rule still holds

- `frontend/tests/e2e/clinic-switching.spec.ts` — the real adversarial
  proof: a genuinely multi-clinic user, fresh SSR loads with no
  `useModules: backend fetch failed` console warning.
- Manual: `docker compose exec -T backend python scripts/seed_second_demo_clinic.py`
  then load `/` as `admin@demo.clinic` fresh (new tab, no client-side
  cache) and confirm the sidebar shows full module nav, not just
  Home/Settings.

## References

- `frontend/app/layouts/default.vue` — the fix
- `frontend/app/composables/useClinic.ts` — `fetchClinic`, the
  `immediate: true` watcher
- `frontend/app/composables/useModules.ts` — `ensureLoaded`, the
  catch-and-degrade path that masked this as a silent nav gap
- Q.20 / `RECONCILIATION_PROGRESS_LEDGER.md` §6.42 — the K-3 fix that
  made the previously-always-unambiguous default start requiring an
  explicit `clinic_id`, surfacing this pre-existing race
