# End-to-end testing

Dentisflow ships a small [Playwright](https://playwright.dev/) suite
under `frontend/tests/e2e/` that drives the live dev stack. It is
deliberately narrow — **smoke only** — because the bulk of the
regression safety comes from the backend `pytest` suite. E2E exists
to catch whole-stack integration regressions that unit tests miss:
broken Nuxt-layer wiring, CORS issues, SSR-only crashes, nav
permission drift.

## Prerequisites

Playwright's precompiled Chromium needs glibc, so the suite runs on
the **host** (macOS / Linux), not inside the Alpine-based frontend
container. One-time setup:

```bash
cd frontend
npm install
npx playwright install chromium
```

## Running

```bash
# From repo root with docker-compose up + demo data seeded:
./scripts/e2e.sh              # full suite
./scripts/e2e.sh rbac         # single file
./scripts/e2e.sh --ui         # open Playwright UI runner
```

The script waits for `http://localhost:3000/login` to respond before
handing off to Playwright.

`setup.spec.ts` (first-run wizard) needs an **uninitialized** database
and is skipped unless `E2E_FRESH=1`. Run it through the dedicated
script, which resets the dev DB, runs only that spec and re-seeds the
demo afterwards:

```bash
./scripts/e2e-fresh.sh        # destroys the local dev DB — never point at prod
```

## What's covered

- `setup.spec.ts` — fresh install: `/setup` with country = Spain →
  seeded series / cabinet / catalog visible through the API, the
  getting-started card shows pending steps and *Omitir* persists
  across a reload (server-side state). Fresh DB only (see above).
- `invite-link.spec.ts` — admin creates a user without a password,
  opens the access link in a clean context, sets a password, lands
  signed in; the link is single-use. Also asserts a receptionist never
  sees the getting-started card.
- `smoke-navigation.spec.ts` — admin visits every route in the
  sidebar and asserts the page renders (status < 400 + a visible
  heading/link/button in main content). Catches broken
  `modules.json`, layer `components:` misconfig, SSR crashes.
- `smoke-patient-detail.spec.ts` — opens the first seeded patient,
  asserts identity + at least one content element. Guards against
  the Fase B.6 "empty tabs" regression class.
- `rbac.spec.ts` — logs in as hygienist / receptionist / dentist and
  asserts the sidebar exposes the expected subset of modules.

## Login strategy

`tests/e2e/_fixtures.ts` logs in by POSTing directly to
`/api/v1/auth/login` and setting the `access_token` cookie. The UI
form works fine in a real browser, but Chromium's cross-origin
fetch from Playwright sometimes flakes on the preflight. Skipping
the form saves a few seconds per test and sidesteps that.

All five seeded roles share `demo1234` as the password.

## Rate limiter

**Correction (GitHub #125/QA-LIVE-3):** this section previously said the
gate was `ENVIRONMENT=production`. It isn't — `auth/router.py`'s
`_limiter_enabled = not settings.TESTING` is keyed on `TESTING`, not
`ENVIRONMENT`. The full suite logs in 50+ times in a few seconds, well
over the 5/minute `/login` cap, so a dev stack started without
`TESTING=true` in its `.env` reproduces a ~189-failure rate-limit
cascade that looks like mass regressions but is a single config gap.
`./scripts/e2e.sh` checks this on the already-running backend before
starting the suite and refuses to proceed if it's wrong, rather than
letting the cascade happen silently — see the script's own check for
the exact remediation command.

## Nuxt DevTools must be off for `accessibility.spec.ts`

**Closed (GitHub #133, DF-129):** `nuxt.config.ts` already documented
`NUXT_DEVTOOLS=false` as a required pre-step for "a stable e2e run" (its
own floating overlay full-page-reloads and can abort a Playwright
`goto` mid-navigation, #260) — but nothing ever *enforced* it, unlike
the `TESTING` check above. A dev frontend left at the default
`NUXT_DEVTOOLS=true` silently contaminates every accessibility scan:
the overlay's own "ms" timing label measures a real axe `color-contrast`
violation (3.54:1, confirmed) on `nuxt-devtools-panel` — third-party
dev-tool chrome, not any real Dentisflow screen — and a prior
investigation initially misread 42 of these (plus a separate Nitro/Youch
dev-error-page rendering under the same conditions) as independent
application styling defects before the actual cause was traced.

`accessibility.spec.ts` now has its own `beforeAll` guard, matching
`scripts/e2e.sh`'s `TESTING` check in spirit: it loads `/login`, waits
for network idle (the overlay mounts asynchronously), and hard-fails the
whole suite with a `nuxt-devtools-frame` detection and a remediation
command if present, rather than letting every scan quietly inherit the
overlay's own contrast failure.

```bash
NUXT_DEVTOOLS=false docker compose up -d --force-recreate frontend
```

## Page identity before counting a scan (GitHub #132, DF-128)

`runScan` used to navigate, wait for network idle, and run axe straight
away — with no check that the navigation actually landed on the
requested screen. A login redirect (e.g. `/setup`/`/verify-email` once
the seeded demo environment is already past that stage), a shared
Nuxt/Nitro error page, or an unexpected 404 could acquire the requested
route's test name and be scanned (or silently pass) in its place.

`assertPageIdentity` (in `accessibility.spec.ts`) now checks, before any
axe scan runs: the navigation response's HTTP status (never `>= 400` —
including for `public-token` routes' deliberately-invalid-token case,
which this app always resolves with a `200` + an in-page graceful
error, never a transport-level error), the final route (no silent
redirect away), and the absence of both the Nitro/Youch dev-error-page
DOM signature and Nuxt's own default fatal-error page. A failure here
throws a distinctly-prefixed `BlockedScanError` ("BLOCKED: ...") rather
than either a false pass or a misattributed accessibility violation —
intentionally a different failure shape from a genuine axe violation
(`describeViolations`'s plain, unprefixed text), so report tooling can
eventually separate "coverage never established" from "the intended
screen has a real defect" once it exists (tracked separately, GitHub
#130/#134 — this file does not itself parse or aggregate suite output).

## Discovery failures must never look like legitimate skips (GitHub #131, DF-127)

`accessibility.spec.ts`'s own setup helpers — which modules are active
(gates whether an `authenticated`/`dynamic` route is even reachable),
which seeded row's id to substitute into a `dynamic` route's path —
used to collapse *every* kind of failure (a 401 that didn't clear after
retry, a 429, a 500, a malformed payload) into the exact same shape as
a genuinely empty, successful response. A caller then read that as
"module not installed" or "no seeded row available" and silently
skipped the route via `test.skip` — a real infrastructure failure got
mislabeled as a legitimate, uninteresting skip. Worse, the
active-module lookup is memoized for the whole run, so one bad
response permanently suppressed coverage for every
authenticated/dynamic route afterward, not just the one request that
failed.

`frontend/tests/e2e/_discovery.ts` now has one function,
`fetchJsonArray`, that every lookup goes through: a 401 gets exactly
one retry behind a forced re-login (the pre-existing, already-correct
behaviour); a 429 gets a few retries with backoff (rate limiting is
transient); any other non-2xx, or a 2xx whose body doesn't have the
expected array field, throws a clearly-labelled `DiscoveryError`
instead of returning something a caller could mistake for "the list
really is empty". A caller never needs to catch this — an uncaught
throw inside a test body's `await` fails that test loudly, with the
real cause in the message, instead of `test.skip`ing past it.
`discovery.spec.ts` covers every case named above (valid empty list,
populated list, 401-then-retry, persistent 401, 429-then-retry,
persistent 429, 500, and a malformed/non-JSON 2xx body) against a
throwaway local HTTP server rather than `page.route()` — the lookups
go through Playwright's Node-side `APIRequestContext`
(`page.context().request`), which never touches the browser's own
network stack, so route interception can't see these requests at all.

## Mocking boundary: route patterns must be regex, never bare glob strings (GitHub #389, 2026-12-23)

**Root cause, confirmed via real trace.zip network data across two separate CI
failures, not assumed**: Playwright's `page.route()`/`context().route()` accept
either a glob string or a `RegExp`. A glob string is matched **fully anchored,
start to end** — `'**/api/v1/whatsapp_kapso/connection'` with no trailing
wildcard only matches a URL that ends *exactly* at `connection`. The app's real
requests almost always carry a query string this app itself always appends
(`useApi.ts` adds `?clinic_id=<uuid>` — and `organization_id` when set — to
**every** authenticated call, GET or POST alike, unconditionally). A glob
pattern with no trailing `(\?.*)?` or `**` therefore never matches the real
request, for *any* HTTP method — the route handler silently never fires, the
real unmocked backend response reaches the page, and the test fails in a way
that looks like an app bug or flakiness, not a one-line pattern defect.

This was found, misdiagnosed once (switching `page.route()` to
`context().route()` and adding a `waitForResponse` wait — neither address root
cause, since the *route registration pattern itself* was never fixed), then
found for real by downloading the actual CI trace.zip and reading the recorded
network timeline instead of re-guessing locally.

**The fix, and the rule going forward**: write every mocked endpoint pattern as
a `RegExp` with the query string optional, e.g.:

```ts
// Wrong — fully anchored, breaks the instant the real request gains a query
// string (which this app's own useApi.ts adds to every authenticated call):
const CONNECTION_URL = '**/api/v1/whatsapp_kapso/connection'

// Right — matches regardless of a trailing query string, for GET or POST:
const CONNECTION_URL = /\/api\/v1\/whatsapp_kapso\/connection(\?.*)?$/
```

Confirmed not systemic beyond this one spec: a grep of the whole `tests/e2e/`
tree found no other file using `page.route()`/`context().route()` with a bare
glob string (`discovery.spec.ts` deliberately avoids `route()` entirely for an
unrelated reason — it drives Playwright's Node-side `APIRequestContext`, which
never touches the browser's network stack route interception can see). Any new
spec that mocks a backend endpoint should default to a regex pattern from the
start, not a glob string that happens to work until the endpoint gains a query
param.

## Mocking boundary: where to mock, backend vs. frontend (GitHub #389)

Two genuinely different kinds of "mocking a provider" exist in this codebase,
and conflating them is itself a source of flaky/misleading tests:

- **Backend business-logic tests** (`backend/tests/modules/<name>/test_*.py`)
  mock at the **provider-adapter boundary** — e.g. `whatsapp_kapso.client
  .send_message`/`list_phone_numbers` monkeypatched, never the app's own HTTP
  routes. This tests real routing/consent/tenant-isolation/persistence logic
  against a fake *external* API, which is the correct boundary: the thing
  under test is Dentisflow's own code, not Kapso's.
- **Frontend E2E specs** (`frontend/tests/e2e/*.spec.ts`) mock at the **app's
  own HTTP API boundary** (`page.route()`/`context().route()` against
  `/api/v1/...`) — this tests the Vue/Nuxt UI's handling of a given API
  response shape, never a live backend or live external provider. A spec that
  wants to prove real backend behavior (e.g. "does the capacity gate actually
  block onboarding past the configured limit") belongs in the backend pytest
  suite instead, driven through real DB state — not reproduced a second time
  as a frontend mock, which can only ever prove the UI renders a given
  *assumed* response correctly, never that the backend actually produces it.

When adding a new feature that touches both a backend endpoint and a frontend
page: write the backend test against real DB rows and a provider-adapter mock;
write the frontend test against a mocked `/api/v1/...` response shaped like
what that backend test already proved the endpoint returns. Never have the
frontend spec guess at a response shape the backend test doesn't already
assert.

## What the suite does NOT do

- CRUD smoke for every entity. The backend pytest suite covers that,
  and duplicating it in the browser is expensive + flaky.
- Visual regression. Out of scope for v1.
- Cross-browser. Chromium only; Firefox / WebKit can be added when
  the suite stabilises.

## Adding a test

```ts
import { test, expect } from './_fixtures'

test.describe('example', () => {
  test.use({ role: 'admin' })   // optional — default is admin

  test('does the thing', async ({ loggedIn }) => {
    await loggedIn.goto('/path')
    await expect(loggedIn.getByRole('heading', { name: /foo/i })).toBeVisible()
  })
})
```

Fixture choices:
- `role: 'dentist' | 'hygienist' | 'assistant' | 'receptionist' | 'admin'`
- `loggedIn: Page` — a Playwright Page already authenticated as
  `role`. Prefer this over raw `page` so specs stay independent.
