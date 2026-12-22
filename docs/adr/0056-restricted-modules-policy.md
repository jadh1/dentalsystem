# 0056 — Exclude and defer eight modules from every plan, with no activation path

- **Status:** accepted
- **Date:** 2026-12-22
- **Deciders:** Product owner (GitHub #208, "Final product decision")
- **Tags:** modules, product-scope, rbac

## Context

Eight modules shipped in this codebase cover functionality the product has decided not to offer
today: `india_gst`, `nav_online`, `sdi_it`, `sistema_ts` and `verifactu` are country-specific
fiscal/compliance integrations outside current scope; `razorpay` is a payment provider outside
scope; `sms_gateway` and `telephony` are deferred to a future release. All eight already shipped
`auto_install=False` (optional, admin-activated) before this decision, so no existing clinic had
one installed by default — but nothing stopped an admin from installing one through the normal
Settings → Modules flow, a bulk action, or the CLI, and nothing made an *already*-installed
instance (from a prior manual install, or a direct DB edit) inactive at runtime.

GitHub #208 investigation (static review, confirmed directly against the current codebase):
no other module in this repo declares a `depends` edge on any of the eight, and the generic
`payment_gateways` infrastructure, other payment providers, billing, general taxation, payments,
invoicing, accounting exports, email notifications and shared messaging are all structurally
independent of them already. The blast radius of restricting them is exactly these eight modules'
own activation path — nothing else.

## Decision

A module named in `backend/app/core/plugins/restricted.py`'s `RESTRICTED_MODULES` can never be
activated, through any path, regardless of `force` — and is never mounted at runtime regardless of
its persisted `core_module.state`. The eight modules' own code, models, migrations, tests, and
`installable`/`auto_install`/`removable` manifest values are left completely unchanged; this is an
additional gate in front of them, reusing the existing install/uninstall/mount machinery rather
than a new entitlement system or per-plan exception list.

Enforcement, all funneling through two chokepoints:

- `ModuleService.install()` and `.upgrade()` (`backend/app/core/plugins/service.py`) reject a
  restricted module — or any dependency chain containing one — before `force` is even consulted.
  Every activation path (the `/modules/{name}/install` route, bulk install — which is just N
  sequential calls to the same route per `useModuleAdmin.ts` — and the `dentisflow modules
  install`/`install-all` CLI commands) funnels through this one function.
- `core.plugins.loader.mount_modules()` never mounts a restricted module — no router, event
  handlers, tools, or `on_activate()` call — regardless of its DB state. This is what makes an
  already-installed instance from before this policy existed inactive at runtime without rewriting
  its state column: "preserve historical state and records" is explicit in the issue, so the fix
  lives at the one place every module becomes live, not in a migration.

`frontend/app/config/restrictedModules.ts`'s `RESTRICTED_MODULE_IDS` mirrors the same eight names
for the UI-hiding half: `useModuleAdmin.ts`'s `refresh()` filters them out of the modules list
before it ever reaches search, category filters, bulk-action selection, or pagination. Their
settings pages (where one exists) 404 through the same existing module-gate middleware every other
inactive module's pages already go through — no new frontend gate was needed for that part.

## Consequences

### Good

- One shared policy, two backend chokepoints, one frontend list — no new entitlement system, no
  per-plan exception table, matching the issue's own "reuse the existing module architecture"
  requirement.
- `force=True` cannot bypass it, unlike the pre-existing `installable=False` check.
- Zero data loss: no uninstall, no table drop, no migration, no code deletion. Reactivation is
  removing the name from both `RESTRICTED_MODULES` lists — an explicit, reviewed, two-line engineering
  change — never a runtime flag, subscription change, or admin action.
- `ModuleService.doctor()`'s dependency-health check (`backend/app/core/plugins/service.py`,
  closed alongside GitHub #149/#150 in the same session) already distinguishes "genuinely missing
  dependency" from "dependency is itself optional/restricted and inactive by design" — restricted
  modules don't pollute that report as false "problems."

### Bad / accepted trade-offs

- `backend/scripts`/CLI's `modules install-all` (used for CI route-catalog/accessibility-scan
  coverage, see its own docstring) now always reports these eight as "Blocked" with a non-zero
  exit code — intended (their screens are no longer meant to be exercised), but anyone reading that
  CI step's output for the first time needs this ADR to know it's expected, not a regression.
- The restriction list is a second, hand-maintained copy on the frontend (TypeScript can't import a
  Python constant). Kept in sync by code review — not worth a generated-JSON build step for eight
  static strings.

## Alternatives considered

- **A new `ModuleState.DISABLED` row value, set on these eight at migration time.** Rejected: the
  issue explicitly says "treat previously installed... as inactive at runtime," not "rewrite their
  persisted state" — `DISABLED` already exists in the enum but is set by nothing today, and using it
  here would mean a migration touching rows across every existing deployment for a policy that's
  enforced identically by a pure name check. The name-check approach needs no migration and treats
  every deployment (none, one, or many of the eight already "installed") identically.
- **A new commercial entitlement/plan-exception table.** Rejected per the issue's own instruction —
  the SaaS entitlement/plan system (`S0x` ticket series) isn't built yet, and this policy applies
  regardless of plan, so it doesn't need one.

## How to verify the rule still holds

- `backend/tests/test_restricted_modules.py` — install/upgrade rejection (with and without
  `force`), no partial DB changes on rejection, mount-time inactivity even when passed explicitly,
  and a structural guard that fails if any other module ever declares a `depends` edge on one of
  the eight.
- `backend/tests/test_cli_modules.py::test_cli_install_all_*` — the CLI's bulk path reports the
  eight as blocked, never schedules them, and every other installable module still succeeds.
- `backend/tests/test_module_manifests_consistency.py` — the eight are excluded from the
  manifest-vs-legacy-RBAC-table comparison (comparing "what the manifest would grant if active"
  against "what's granted now that it's permanently inactive" stopped being a meaningful
  comparison for these eight specifically).
- `frontend/tests/composables/useModuleAdmin.test.ts` — `refresh()` filters all eight out of
  `admin.modules`.

## References

- `backend/app/core/plugins/restricted.py`
- `backend/app/core/plugins/service.py` (`install`, `upgrade`)
- `backend/app/core/plugins/loader.py` (`mount_modules`)
- `frontend/app/config/restrictedModules.ts`
- `frontend/app/composables/useModuleAdmin.ts`
- GitHub #208
