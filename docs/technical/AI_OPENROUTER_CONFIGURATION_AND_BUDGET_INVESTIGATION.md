---
status: Stage 1 IMPLEMENTED and verified (2026-12-06); Architecture A approved; Stages 2+ documented, NOT implemented, NOT authorized
scope: OpenRouter integration, AI provider configuration, organization AI budget architecture
supersedes-in-part: DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md §263/§446/§458/§670, §Q.33 (E9 OpenRouter half)
---

# AI / OpenRouter Configuration & Organization Budget Investigation

## Stage 1 — implemented and verified (2026-12-06)

Approved scope: Architecture A (one centrally funded OpenRouter account,
shared platform key, optional org-owned keys); default-allowance target
confirmed at $10/month per organization for a later stage. This pass
covered **only** the default-provider repair and verifying the real
Copilot execution path — no allowance ledger, no AI enable/disable, no
platform-admin surface. Those remain §11/§12 below, unimplemented.

**Root cause fixed** (§1 below, unchanged as analysis): `COPILOT_PROVIDER_DEFAULT`
named `"openai"` with no `OPENAI_API_KEY` configured anywhere, while
`OPENROUTER_API_KEY` — the only credential this platform forwards — sat
unused. Changed the default to `"openrouter"`
(`backend/app/config.py`), reused the existing setting rather than adding
a new one, and closed the three places that previously undermined it:

1. **Compose/template consistency** — `docker-compose.yml` and
   `docker-compose.prod.yml` never forwarded
   `COPILOT_PROVIDER_DEFAULT` at all; `docker-compose.coolify.yml`
   forwarded it with the old value. All three now forward
   `${COPILOT_PROVIDER_DEFAULT:-openrouter}`. `.env.example` never
   documented the setting; `.env.prod.example` documented the old
   value. Both now say `openrouter`. Regression guard:
   `tests/test_copilot_provider_default_config.py` (new, mirrors the
   existing `test_copilot_max_tokens_config.py`/`test_copilot_compose_wiring.py`
   pattern) checks all three compose files and both templates against
   the live `Settings` default — not a restated literal.
2. **Existing orphaned organizations** — `cop_0008_provider_default_repair.py`
   (new Alembic migration, copilot branch) flips any clinic stuck on
   `provider="openai"` with no clinic-owned key to `"openrouter"` with
   its default model. It is a no-op whenever this deployment's own
   `OPENAI_API_KEY` is actually configured (that clinic is working, not
   orphaned) and never touches a clinic with its own key or an
   explicit non-default provider choice. Applied cleanly against the
   real dev database (18 migrations, no-op there — zero
   `copilot_settings` rows existed before this pass). Tested against a
   real Postgres connection in `tests/modules/copilot/test_provider_default_repair_migration.py`
   (6 cases: orphaned row repaired; own-key, non-default-provider, and
   already-openrouter rows all left untouched; the `upgrade()` skip
   guard verified both ways).
3. **No silent registry-order fallback** — rejected per explicit
   instruction. The fix is the default value itself, nothing cleverer;
   an unresolvable provider still raises the same actionable
   `LLMConfigError` it always did (`OpenAIProvider`/`OpenRouterProvider.__init__`,
   unchanged), surfaced as a clean SSE `error` frame or a `{success:
   false, error}` from the pre-existing `/settings/test` endpoint —
   never a silent switch to a different provider or credential.

**A second, previously-undocumented defect was found and fixed while
verifying this change**, not deferred: making `"openrouter"` the
default means every clinic now defaults to Dentisflow-managed AI, which
exposed a cross-tenant leak that was latent before. `GET/POST
/api/v1/copilot/provider-usage*` resolved "does this clinic have a key"
by falling back to the deployment-wide shared key when the clinic had
none, then reported *that shared key's own* OpenRouter balance as if it
were the clinic's personal usage — but that balance is the platform's
aggregate across every clinic funded off the same key. Fixed in
`_provider_usage_response` (`router.py`) and `refresh_provider_usage`
(`service.py`): usage/balance **reporting** is now clinic-owned-key-only;
a managed-AI clinic with no own key gets a clear "Dentisflow-managed AI —
configure your own key to see live balance" message instead of a real
number. Actual inference resolution (`get_provider()` in
`bridge.py`/the test-connection endpoint) is unchanged and correctly
still falls back to the shared key — that's what makes managed AI work
at all; only the display surface was leaking. Regression coverage:
two existing tests in `tests/test_copilot_provider_usage.py` encoded the
old (leaky) behavior as intended and were rewritten to assert the
opposite (`test_deployment_key_is_never_used_for_live_usage_reporting`,
formerly `test_deployment_key_is_used_when_clinic_has_none`); two new
tests added in `tests/test_copilot_provider_usage_router.py`.

**Real application-lifecycle verification** (§2's requirement — a
provider-level reply is insufficient): `tests/test_copilot_live_openrouter_e2e.py`
(new, skipped automatically with no `OPENROUTER_API_KEY` configured)
drives the actual authenticated HTTP stack a clinic admin hits — `GET
/settings` (confirms the fresh-clinic auto-resolution), `POST /sessions`,
`POST /sessions/{id}/messages` — and asserts on the real SSE response
body (`event: done`, `event: usage`, no `event: error`), real persisted
`CopilotConversation`/`CopilotMessage` rows with non-zero token counts
from the provider's own reported usage, and that a different clinic's
admin gets a 404 on the same conversation id (tenant isolation). Ran for
real against the dev environment's genuine OpenRouter key — synthetic
one-sentence prompt, `COPILOT_MAX_TOKENS` monkeypatched to 20 for the
run, real cost negligible. **Not performed**: a literal browser/Playwright
pass over the settings page and chat drawer UI — there was no safe way to
obtain a browser session without the operator's own login credentials
within this pass's scope, and creating one was judged out of scope for a
"minimal controlled diagnostic" authorization. The backend HTTP+SSE
contract this pass verified is what the frontend consumes unmodified in
this stage (no frontend files changed), so the gap is specifically
browser-level rendering/UX confirmation, not the underlying contract.

**Test suite**: full backend suite run after all changes —
**3148 passed, 2 skipped (pre-existing, unrelated), 0 failed** — no
regressions anywhere in the codebase, not just the copilot module.

**Security**: see §10's amendment below — the API key accidentally
echoed to terminal during the original investigation still requires
rotation; this was not done as part of Stage 1 (credential rotation was
explicitly out of scope — "do not reproduce the key... or modify
production credentials"). See the new §10.1.

**Documentation updated this pass**: root `CLAUDE.md` (new "AI / Copilot
provider configuration" subsection), `backend/app/modules/copilot/CLAUDE.md`
(two new Gotchas entries), `backend/app/modules/copilot/CHANGELOG.md`
(`## Unreleased`), this document, and the master reconciliation
report / failure register / roadmap (see their own entries dated
2026-12-06).

**Not authorized or done this pass, per explicit instruction**: Stage 2+
(§11/§12 below — the $10 allowance ledger, AI enable/disable, managed/
own-key UI modes, platform-wide spend protection, automatic usage
monitoring, SaaS-dashboard integration, commercial-use confirmation), any
platform-admin role or superuser flag, any production credential change,
any commit/push/deploy. This repair makes Copilot *reachable*, not
commercially safe to run unmetered — do not treat Stage 1 as clearance
for unrestricted production AI usage; nothing in this pass added a
dollar-denominated spending limit, so an org without one is only bounded
by the (optional, nullable) token-count ceiling that already existed, if
an admin happened to set one.

## 0. Mandate and method

This pass was authorized for **investigation, documentation reconciliation, and
minimal controlled diagnostic inference only**. No architectural change, no
supervised-agent activation, no production credential change, no new provider
key, no commit/push/deploy was made. One diagnostic script was run against the
local dev stack (`docker-compose`) to execute a real, synthetic, non-patient,
low-token completion through the actual provider code path — not a balance
check. No secret value appears in this document; one was briefly echoed to the
operator's own terminal mid-investigation by an unredacted `grep` and is not
reproduced here (see §3).

---

## 1. Exact root cause of "AI is not working"

**Root cause: a deployment-wide default/credential mismatch, not a provider,
network, or budget failure.**

- `backend/app/config.py` hardcodes `COPILOT_PROVIDER_DEFAULT: str = "openai"`.
  This value is **not overridden** anywhere — not in `.env`, not in
  `docker-compose.yml`, not in `.env.example`/`.env.prod.example`.
- `OPENAI_API_KEY` is **unset** in this environment (confirmed at runtime
  inside the `backend` container: `len == 0`).
- `OPENROUTER_API_KEY` **is** set and valid (confirmed at runtime: `len == 73`,
  a real `sk-or-v1-...` key) — this is the credential the task description
  refers to as "already available."
- `copilot_settings` is **lazy-created** (`CopilotSettingsService.get_or_create`,
  `backend/app/modules/copilot/service.py:30`): no row exists for a clinic
  until the clinic first opens `/settings/integrations/copilot` or sends a
  chat message. At the time of this investigation the dev database contained
  **zero** `copilot_settings` rows — Copilot has never been successfully
  exercised end-to-end as a *feature* in this environment, only probed via
  its balance-check endpoint in an earlier pass (§9).
- When that first row is created, `get_or_create` resolves the provider from
  `COPILOT_PROVIDER_DEFAULT` → `"openai"` → `OPENAI_SPEC`. The very first real
  chat turn then calls `get_provider("openai", api_key=None)` →
  `get_configured_api_key(OPENAI_SPEC)` → empty string →
  `OpenAIProvider.__init__` raises `LLMConfigError("OpenAI provider requires
  OPENAI_API_KEY")` (`backend/app/core/llm/openai_provider.py:36`).
- The error **is** caught cleanly (`router.py`'s `_stream()` wraps the whole
  turn in `except Exception` and emits an SSE `error` frame — not a 500), so
  this is not a crash. But to a clinic admin it reads as "AI doesn't work,"
  with no indication that a different, already-configured, already-valid
  credential (OpenRouter) exists and would work if merely selected.

In short: **the only available credential in this environment is for
OpenRouter; the hardcoded default routes every new clinic to OpenAI instead,
which has no credential.** This is a configuration defect in the *default*,
not a defect in the OpenRouter integration itself (§9 proves the OpenRouter
path is fully functional once selected).

A secondary contributing factor: a prior investigation pass (master
reconciliation report, §Q.33, 2026-12-0x) manually `PATCH`ed one clinic's
`copilot_settings.provider` to `"openrouter"` to work around this exact issue,
then declared the integration "closed." That manual override did not survive
a subsequent dev-database reset (`scripts/reset-db.sh`) — consistent with the
zero rows found here — so the environment silently reverted to the broken
default. **A one-time manual DB edit is not a fix; nothing in code made
`"openrouter"` the effective default**, so the regression was inevitable.

---

## 2. Existing architecture and request lifecycle

### 2.1 Components

```
Nuxt layer (backend/app/modules/copilot/frontend/)
  CopilotSettingsPanel.vue  — provider/model/key, test-connection, usage, metrics
  CopilotDrawer.vue + CopilotComposer.vue — chat UI, SSE consumer
      │  POST /api/v1/copilot/sessions/{id}/messages   (SSE)
      │  GET/PATCH /api/v1/copilot/settings
      │  GET /api/v1/copilot/providers
      │  GET /api/v1/copilot/provider-usage [+ /refresh]
      │  POST /api/v1/copilot/settings/test
      ▼
FastAPI router (app/modules/copilot/router.py)
      │
      ▼
bridge.py: drive_turn() / resume_turn()
      │  — resolves provider: get_provider(conv.provider, api_key=<clinic's own key or None>)
      │  — builds PHI redactor (mandatory by default, copilot_settings.redaction_enabled)
      │  — wraps ClinicBudgetGuard (token-count check, SELECT ... FOR UPDATE)
      ▼
core/agents/orchestrator.py (run_turn) — vendor-neutral tool-calling loop
      │  — AgentContext carries RBAC permissions (RBAC parity with the calling user)
      │  — tool_registry: every module's get_tools(), filtered by permission
      ▼
core/llm/factory.py → get_provider(name, api_key=None)
      │  — spec = llm_provider_registry.get(name)      (registered in CopilotModule.on_activate())
      │  — resolved_key = api_key (clinic override) or settings.<PROVIDER>_API_KEY (deployment env)
      ▼
core/llm/openrouter_provider.py (OpenRouterProvider subclasses OpenAIProvider,
      base_url="https://openrouter.ai/api/v1/") — or openai_provider.py / anthropic_provider.py /
      gemini_provider.py / groq_provider.py / ollama_provider.py for the other 5 vendors
      │
      ▼
Real HTTPS call to the vendor (OpenRouter's OpenAI-compatible Chat Completions
      endpoint for OpenRouter) → streamed token deltas → Usage(input_tokens, output_tokens)
      │
      ▼
ClinicBudgetGuard.record() — increments copilot_settings.period_input_tokens/
      period_output_tokens + conversation totals (token-only, see §5)
      │
      ▼
copilot_messages row persisted in real (unredacted) space; SSE events
      (token/tool_call/tool_result/confirmation_required/usage/done/
      budget_exceeded/error) streamed to the frontend
```

### 2.2 Key-resolution precedence (as implemented today)

For a given clinic and its stored `provider`:

1. `CopilotSettingsService.decrypted_api_key(row)` — the clinic's own
   Fernet-encrypted key (`copilot_settings.api_key_encrypted`), if set.
2. Else `get_configured_api_key(spec)` — the **deployment-wide** env var
   (`OPENROUTER_API_KEY`, `OPENAI_API_KEY`, etc. in `app/config.py`), shared by
   **every clinic on this deployment** that hasn't pasted its own key.
3. Else `LLMConfigError`.

This precedence is sound as a *mechanism*, but it has no tenant-level
accounting layered on top of step 2: every clinic that relies on the
deployment key draws from the same pool with no per-clinic cost ceiling (§5).

### 2.3 Provider registry lifecycle

`OPENAI_SPEC`/`ANTHROPIC_SPEC`/`GEMINI_SPEC`/`OPENROUTER_SPEC`/`GROQ_SPEC`/
`OLLAMA_SPEC` are plain dataclasses in `core/llm/factory.py`. They are only
**registered** into the process-wide `llm_provider_registry` when the Copilot
module's `on_activate()` runs (module install/every boot while installed, per
ADR 0020). This is why a standalone script that imports `core/llm/factory`
directly sees `"supported: none"` until it also calls
`CopilotModule().on_activate()` — not a bug, just a module-lifecycle detail
worth documenting for anyone writing future diagnostics or tests.

### 2.4 Every AI consumer in this codebase, and gateway bypass check

| Consumer | Mechanism | Uses the LLM gateway? |
|---|---|---|
| **Copilot** (chat, morning digest, proactive nudges, "Pendientes" feed) | `core/agents` + `core/llm`, as above | **Yes — the only cloud-LLM consumer.** |
| **imaging_ai** (dental pano / nnU-Net segmentation) | Self-hosted CV models (`torch`/CUDA), invoked as a **subprocess** to an operator-provided checkout (`DENTISFLOW_PANO_APP`, `DENTISFLOW_NNUNET_WEIGHTS`); scheduler-driven job queue, draft-only artifacts | **No — by design, not a defect.** It is not an LLM at all; it never imports `core/llm`, never touches OpenRouter, has no API-key concept. Currently **uninstalled** in this dev environment (`core_module.state = 'uninstalled'`). |
| Every other module (`recalls`, `budget`, `patients`, …) | Expose `tools.py` entries consumed **by** Copilot through `tool_registry` | They are tool *providers*, not LLM callers — the only code path that ever calls a provider's `.complete()` is Copilot's `bridge.py`. No bypass found. |

**Conclusion: there is exactly one authoritative AI gateway (Copilot's
`core/llm` stack) and no consumer bypasses it.** imaging_ai is a legitimately
separate, non-LLM AI feature and is out of scope for the OpenRouter
budget/key-resolution work — do not conflate the two when designing the
organization AI settings UI (§6).

### 2.5 "AI agents" and the B12 supervised-mode deferral

`core/agents` is shared infrastructure (sessions, audit log, approval queue,
tool registry) that Copilot sits on top of. Today it has exactly one caller
— Copilot — and Copilot **only ever constructs agents in `AgentMode.AUTONOMOUS`**
(confirmed: no code path anywhere sets `supervised` mode). The backend
approval-queue path (`/agents/approvals`) and its frontend
(`AgentApprovalsPage.vue`) both exist but have **zero live callers** — this is
documented in the master reconciliation report as finding **B12**, closed as
an **explicit, dated deferral (2026-12-06)**, not an open defect: *"Supervised
mode remains present in `backend/app/modules/copilot` but with no live caller
wiring it up; revisit when a product need for it is identified."* This pass
preserves that deferral unchanged — nothing here activates supervised mode or
adds a live caller for it.

---

## 3. Environment configuration findings (no secrets exposed)

| Setting | `.env` (dev) | `docker-compose.yml` forwarding | Runtime (`backend` container) |
|---|---|---|---|
| `OPENROUTER_API_KEY` | present, real `sk-or-v1-...` value | `${OPENROUTER_API_KEY:-}` ✓ forwarded | **set**, length 73 |
| `OPENAI_API_KEY` | **absent** | `${OPENAI_API_KEY:-}` ✓ forwarded (if present) | **unset** (empty string) |
| `ANTHROPIC_API_KEY` / `GEMINI_API_KEY` / `GROQ_API_KEY` | absent | not injected at all in `docker-compose.yml`'s AI block | unset |
| `COPILOT_PROVIDER_DEFAULT` | absent | **not forwarded at all** | class default `"openai"` |
| `COPILOT_MAX_TOKENS` | — | `${COPILOT_MAX_TOKENS:-4096}` ✓ | `4096` |
| `OLLAMA_BASE_URL` | — | `${OLLAMA_BASE_URL:-}` ✓ | provider default |

Module install state (dev DB, `core_module` table): `copilot = installed`,
`budget = installed` (patient treatment-quote budgets — an unrelated feature,
see §5.0), `imaging_ai = uninstalled`, `integrations = uninstalled`.

**Operational note on this investigation itself:** one shell command in this
session (`grep -n "^OPENROUTER" .env`) was run without the redaction I used
everywhere else and briefly printed the real key value into this session's
terminal output. The value was not written to any file, report, log, or
frontend response, and is not reproduced anywhere in this document. Flagging
it here per the task's own secret-handling requirement, and as a concrete
argument for §7's "never grep secrets without piping through redaction"
operating rule.

---

## 4. Existing AI features and their actual verified status

| Feature | Backend | Status (this pass) |
|---|---|---|
| Chat (`POST /sessions/{id}/messages`, SSE) | `bridge.drive_turn` → orchestrator → provider | **Provider layer proven working end-to-end** (§9: real OpenRouter completion, synthetic prompt, "PONG" returned, `Usage(input_tokens=63, output_tokens=3)`). **Broken at the default-config layer** for any clinic that hasn't manually switched provider (§1). |
| Inline write confirmation | `confirmations/{cid}` endpoint, suspended `tool_use` block | Not exercised this pass; code path unchanged, no reason to doubt it independent of §1. |
| Provider/model/key settings (`GET/PATCH /settings`) | `CopilotSettingsService` | Working; this is the only place a clinic can currently fix §1 manually. |
| **Test Connection** (`POST /settings/test`) | `router.py:370` | **Already exists and already does exactly what task §9 asks for a new feature to do** — a real minimal completion call against candidate provider/model/key, returning a clean `{success, error}` pair, nothing persisted. This single endpoint, pointed at `provider=openrouter`, is sufficient today to self-diagnose §1 from the UI — it is simply never surfaced as "use this to fix a broken AI connection." |
| OpenRouter usage panel (`GET/POST .../provider-usage[/refresh]`) | `provider_usage.py: fetch_key_info` | Working, but **only ever calls OpenRouter's own `/key` endpoint** (account/key spending-cap balance) — never a completion. This is explicitly documented in the module's own `CLAUDE.md` as *not* a verification signal for non-OpenRouter providers, and §9 shows it must not be mistaken for proof that *inference* works even for OpenRouter. |
| Morning digest | `tasks.py::send_morning_digests`, no-LLM deterministic | Independent of the LLM path entirely (reads `agent_audit_logs`/tool calls, not the provider) — unaffected by §1. |
| Proactive nudges | Event-driven (`appointment.cancelled`), no-LLM | Unaffected by §1. |
| Metrics (`GET /metrics`) | Reads `agent_audit_logs` + `copilot_settings` counters | Working as observability; the token-budget bar it renders reflects §5's token-only model. |
| imaging_ai jobs | Self-hosted CV, not LLM | Uninstalled in this environment; unaffected by, and irrelevant to, the OpenRouter investigation. |
| Supervised-agent approval queue (B12) | Backend complete, zero live callers | Unchanged, deferred (§2.5). |

---

## 5. Existing organization AI budget — what actually exists

**There is no dollar-denominated AI budget anywhere in this codebase, and no
"$1" value exists in any source file or technical doc.** A full-text search of
`docs/technical/**` and `backend/app/**` for `$1`, "default allowance," and
"monthly allowance" returned nothing. The task's premise of "migrating from a
$1 to a $10 default" does not describe code that exists today — §8 below
designs it from scratch, not as a migration of an existing value.

What exists, per clinic, on `copilot_settings`:

- `monthly_token_limit: int | None` — **the only control that is actually
  enforced.** `ClinicBudgetGuard.check()` (`service.py:616`) takes
  `SELECT ... FOR UPDATE` on the clinic's settings row, refreshes
  `period_input_tokens + period_output_tokens` from the DB, and compares
  against this limit. `NULL` = unlimited (and is the default — every clinic
  is unlimited until an admin sets a number).
- `monthly_cost_limit_cents: int | None` — **stored and settable via `PATCH
  /settings`, but never read or enforced anywhere.** Grepped every reference
  in `app/modules/copilot/`: it appears only in the Pydantic schema and in the
  `update()` field-copy loop. No call site compares it to anything.
- `period_cost_cents` / `CopilotConversation.cost_cents` — **always `0`**.
  `service.py`'s own docstring is explicit: *"Cost accounting is token-based
  in v1 (cost_cents stays 0 without a pricing table)."* No per-model pricing
  table exists to convert tokens → dollars.
- `provider_usage_usd` / `provider_usage_limit_usd` /
  `provider_usage_limit_remaining_usd` — **not Dentisflow's budget at all**.
  These three columns cache OpenRouter's own answer to "what's left on this
  specific key's spending cap," fetched only on an explicit manual refresh.
  They say nothing about per-clinic allocation when multiple clinics share
  one deployment key, and nothing about aggregate platform spend.

**`budget` (the installed module, `app/modules/budget/`) is an unrelated
feature** — patient treatment-quote budgets (`budget.list_budgets` tool,
`/budgets/{id}` deep links) — not AI spend. Do not let the shared English
word collide when naming the new feature; call the new concept "AI
allowance" in code/UI, not "budget," to avoid exactly this confusion existing
engineers will otherwise hit.

### 5.1 The Copilot budget race condition — CONFIRMED FIXED (corrects the master report)

The task description references "the previously repaired Copilot budget race
condition," and current source confirms the repair is real and in place:
`ClinicBudgetGuard.check()` takes `SELECT ... FOR UPDATE` on the clinic's
`copilot_settings` row and refreshes the counters from the DB *before*
comparing, so two concurrent turns for the same clinic can no longer both
pass the check before either commits. This is documented in detail in both
`copilot/CLAUDE.md`'s "Gotchas" section and the `ClinicBudgetGuard` docstring
itself, citing `A2-dep.copilot-budget` / "Phase 1 reconciliation D.3/D.4."

This **supersedes** `DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md`
lines 263/446/458/670 — registered there as finding **`K-5`** / **`L-6`**
and tracking ID **`A2-dep.copilot-budget`** — which assert the opposite
("CONFIRMED CONCURRENCY-UNSAFE... plain read-then-increment with no SELECT
FOR UPDATE") based on a source read that predates this fix landing. The
per-clinic key override itself was wired in commit `18a3ff63` ("wire the
per-clinic API key into actual chat calls"), per the same report. That
report also states monthly_cost_limit_cents "ARE read/enforced... (4 call
sites)" — **this is incorrect** per the direct grep above: only
`monthly_token_limit` is enforced; `monthly_cost_limit_cents` has zero
enforcement call sites. Both corrections should be folded into the master
report on its next revision pass (updating `K-5`/`L-6`'s status to
**closed**); this document does not edit it directly (reconciliation only,
per mandate).

Two related open items from that same report remain genuinely open and are
carried forward into this investigation's defect list (§6):

- **`B30`** — "OpenRouter automatic usage-monitoring" — registered **NOT
  STARTED**, still true today: `provider-usage/refresh` is manual-only
  (§4), there is no scheduled job watching spend.
- Reconciliation item 10 flagged, and explicitly left **untraced**, what
  should happen when OpenRouter's own key-level cap
  (`provider_usage_limit_usd`) and Dentisflow's internal cap
  (`monthly_cost_limit_cents`) disagree. Since `monthly_cost_limit_cents` is
  presently dead code (zero enforcement, above), this isn't inherited
  baggage to resolve — it's a live design question for the new ledger in
  §8: once a real internal allowance exists, it **will** disagree with
  OpenRouter's own key cap sometimes, and the new design must state which
  one wins (recommendation: the internal allowance should always be the
  binding ceiling — it's the one Dentisflow actually bills the organization
  against — with OpenRouter's own key cap treated purely as an
  external backstop/sanity check, never the primary gate).

### 5.2 No platform-administrator role exists yet

`FUTURE_SAAS_OWNER_DASHBOARD.md` (status: deliberately deferred until
`BASE_SYSTEM_REPAIR_PLAN.md` Phase 8 sign-off) records as open findings:
**C1** — no platform-admin / cross-clinic super-admin role exists at all;
**C2** — no commercial multi-tenant SaaS control-plane/billing/metering layer
exists independent of the running application. This matters directly for
§8/§6 below: "platform administrators can increase or decrease individual
organization allowances" has **no actor to perform that action as**, today.
The repair plan (§10) must either introduce a narrow, explicitly-scoped
interim mechanism (e.g. a backend-only superuser flag gating one endpoint) or
defer the *admin-adjustment UI* while still shipping the *schema* that a real
platform-admin role can use later — it must not quietly grow into the
full SaaS owner dashboard, which Phase 8 has not cleared.

---

## 6. Confirmed defects and missing functionality (severity-ordered)

1. **(Config defect, High)** `COPILOT_PROVIDER_DEFAULT="openai"` with no
   `OPENAI_API_KEY` makes every brand-new clinic's first Copilot interaction
   fail by default in any deployment whose only configured credential is
   OpenRouter (or any non-OpenAI vendor) — §1. No fallback logic picks a
   provider that actually has a credential.
2. **(Missing feature, High)** No organization-level dollar allowance,
   platform-funded vs. org-owned-key distinction, renewal cycle, or
   platform-wide spend cap exists (§5). `monthly_cost_limit_cents` is a dead
   field that looks implemented in the schema/UI-adjacent code but does
   nothing — worse than absent, because it's misleading.
3. **(Missing feature, Medium)** No AI-enabled/disabled toggle per
   organization (task requirement: "Organizations can disable AI entirely").
4. **(Missing feature, Medium)** No distinction in the settings UI between
   "Dentisflow-managed AI" and "your own key" — today it's just "pick any
   provider, optionally paste a key," with no explicit mode concept, no
   messaging about whose money is being spent.
5. **(Missing feature, Medium)** No platform-wide spend ceiling across all
   clinics sharing the deployment-wide key — a single clinic (or the sum of
   many) could exhaust the whole platform account; nothing in §5 prevents it,
   because nothing accounts for spend in dollars at all yet.
6. **(Process defect, Medium)** A prior verification pass (master report
   §Q.33/E9) marked "OpenRouter... CLOSED" based solely on the `/key` balance
   endpoint, never an actual completion call — exactly the anti-pattern this
   task's mandate warns against. §9 of this document is the first actual
   inference-based verification on record.
7. **(Stale documentation, Low–Medium)** Master report's concurrency and
   cost-limit-enforcement claims are out of date (§5.1) — needs a doc fix,
   not a code fix.
8. **(Platform gap, informational)** No platform-administrator role exists
   (§5.2) — blocks any admin-override UI until a scoped interim decision is
   made.
9. **(Missing automation, Low, `B30`)** No scheduled job monitors OpenRouter
   usage — `provider-usage/refresh` is manual-only (§4). Registered
   **NOT STARTED** in the master report and still true.
10. **(Open design question, carried forward from reconciliation item 10)**
    No stated precedence between OpenRouter's own key-level cap
    (`provider_usage_limit_usd`) and Dentisflow's internal allowance once
    one actually exists and is enforced (§8) — resolve in the approved
    design, don't leave it implicit a second time.
11. **(Not a defect — confirm by design)** imaging_ai's complete independence
   from the LLM gateway (§2.4) is correct and should stay that way; do not
   fold its (currently uninstalled) AI jobs into the new AI-settings/budget
   surface.

No evidence was found of: streaming failures, timeout/retry-related double
billing, tool-execution boundary violations, or RBAC bypass in the existing
Copilot path — these remain untested *for the reason that the feature has
never been exercised end-to-end* (§1), not because they were tested and
passed.

---

## 7. Shared-key vs. managed-key architecture — recommendation (not yet approved)

**Architecture A — one shared platform key, Dentisflow-side accounting**
(extend `CopilotSettings`-style per-clinic counters into a dollar ledger with
atomic reservation/reconciliation, §8).
- *Pros:* no dependency on OpenRouter's Management API; works today with the
  single key already configured; simplest to build first; the existing
  per-clinic-key-override mechanism (step 1 of §2.2) composes with it
  unchanged for orgs that bring their own key.
- *Cons:* a single compromised backend process/credential exposes the whole
  platform's spend; all tenant isolation for spend is enforced in
  Dentisflow's own code (no vendor-side backstop); "platform-wide spend
  protection" (§6 item 5) must be built, not inherited.

**Architecture B — one platform OpenRouter account, per-organization
provisioned/limited keys via OpenRouter's Management API.**
- *Pros:* OpenRouter itself enforces each key's spending cap as a hard
  backstop independent of Dentisflow's own bookkeeping being correct; a
  leaked per-org key has a bounded blast radius; `provider_usage_*` (already
  built, §4) becomes the *actual* ground truth per org instead of a
  secondary balance check.
- *Cons:* new dependency on an external provisioning API (lifecycle: create,
  rotate, revoke, resize-cap, orphan-cleanup on org deletion — none of which
  exists today); doubles the number of credentials in play; `api_key_setting`
  resolution in `factory.py` would need a second tier (platform-issued
  per-org key vs. deployment-wide key vs. org's own key) that doesn't exist
  in the current `ProviderSpec` shape.

**Recommendation: start with Architecture A, design the ledger schema (§8) so
Architecture B can slot in later as the "platform-funded" credential source
without a second budget system** — i.e., the dollar ledger should be keyed by
`(clinic_id, period)` and agnostic to *which* credential funded a given
request, so swapping "one shared key" for "one key per org, provisioned via
OpenRouter's API" later is a credential-resolution change, not a
budget-schema change. This is a recommendation for approval, not a decision
to act on in this pass.

---

## 8. Required allowance-system changes (design, not implemented)

Since no dollar allowance exists today (§5), this is new construction, not a
migration:

- New fields (exact home — new table vs. extending `copilot_settings` — is an
  implementation decision for the approved plan, not this document) per
  clinic: `ai_enabled: bool`, `ai_mode: Literal["platform_managed",
  "own_key"]`, `allowance_cents: int` (**config-driven default, not
  hardcoded** — a single `AI_DEFAULT_MONTHLY_ALLOWANCE_CENTS` setting in
  `config.py`, read once at row-creation time the same way
  `COPILOT_PROVIDER_DEFAULT` is today, so changing the platform default never
  requires a code deploy), `allowance_override_cents: int | None` (explicit
  admin override, `NULL` = use the platform default), `renewal_period:
  Literal["monthly"]` (configurable enum, even though only one value exists
  at launch), `period_spent_cents: int` (Decimal-backed, not float —
  §5 already got this right for `cost_cents`'s *type*, just never populated
  it), audit trail table for admin adjustments (`actor_id`, `delta_cents`,
  `reason`, `created_at`).
- **Preserve existing data**: zero existing `copilot_settings` rows carry any
  dollar value today (§5), so there is nothing to backfill *for cost* — the
  only preservation requirement is **not to drop
  `period_input_tokens`/`period_output_tokens`/`monthly_token_limit`**, which
  stay as a secondary, optional ceiling independent of the new dollar
  allowance (a clinic could in principle hit either first).
- Pricing: token→dollar conversion needs a per-model price table (input/output
  rate) keyed at minimum by `(provider, model)` — this does not exist at all
  today (§5's "no pricing table" note) and is required before
  `period_spent_cents` can be anything but another always-zero field.
- Atomicity: extend the existing `SELECT ... FOR UPDATE` pattern (§5.1,
  already correct for tokens) to cover a reservation taken **before** the
  provider call and reconciled **after** with the provider's own
  reported usage — not estimated from the request alone — so a request that
  times out *after* the provider already billed it is still accounted (the
  task explicitly calls this out as a scenario to handle; today's token
  counter only records on a *completed* turn, so a timed-out-but-billed
  request would currently be invisible to Dentisflow's own counter — a gap
  the new ledger must close, inherited from the current design rather than
  newly introduced).

---

## 9. Diagnostic inference executed this pass (evidence, not a balance check)

Ran directly inside the running `backend` container (no HTTP layer, no demo
user credentials existed to log in with — only this environment's own
account exists in the dev DB, so the diagnostic called the provider layer
in-process rather than attempting to guess or brute-force a password):

```
CopilotModule().on_activate()           # registers provider specs, mirrors real boot
provider = get_provider("openrouter")   # resolves the deployment-wide OPENROUTER_API_KEY
await provider.complete(
    system="You are a connectivity test...",
    messages=[... "Synthetic diagnostic ping: reply with the word PONG ..."],
    model="meta-llama/llama-3.3-70b-instruct",
    max_tokens=20,
)
```

Result: `error: None`, `response_text: "PONG"`,
`usage: Usage(input_tokens=63, output_tokens=3)`, `stop_reason: "stop"`.

This is a real, billed, non-mocked completion — synthetic prompt, no patient
data, 3 output tokens, well under any reasonable cost ceiling. It proves,
independent of §1's config defect: the key is valid, the network path to
OpenRouter works, the model id is available, and `OpenRouterProvider`'s
OpenAI-compatible wire mapping works end-to-end including usage reporting.
**This is the first inference-based (not balance-based) confirmation of the
OpenRouter path on record for this environment.**

---

## 10. Security and commercial risk notes

### 10.1 Credential rotation required (outstanding)

During the original investigation session, one unredacted shell command
(`grep -n "^OPENROUTER" .env`) briefly echoed the real deployment
OpenRouter key value to the operator's own terminal. It was never
written to any file, log, report, or frontend response, and is not
reproduced anywhere in this repository. **This Stage 1 pass did not
rotate it** — credential rotation requires issuing a new key through the
OpenRouter dashboard and updating the deployment's `.env`, which is a
production-credential change explicitly out of this pass's authorization
("do not... modify production credentials"). **Action required before
this is considered closed**: the operator rotates the exposed
`OPENROUTER_API_KEY` (and confirms the old one is revoked on OpenRouter's
side) independent of any further Stage 2+ work — this has no code
dependency and can happen at any time.

- Encrypted credential storage: confirmed — `copilot_settings.api_key_encrypted`
  uses the same Fernet scheme (`app/core/email/encryption.py`) as
  `whatsapp_kapso`/`sms_gateway`. The key is write-only over the API
  (`has_api_key: bool` is the only thing ever returned, never the key).
- RBAC: `copilot.configure` gates settings read/write and test-connection;
  `copilot.supervise` gates `/metrics`; both namespaced and checked at the
  router dependency layer, consistent with the rest of the codebase.
- PHI redaction: mandatory by default (`redaction_enabled`), tokenized
  per-conversation with a per-conversation salt; tools flagged
  `exposes_free_text` are excluded from the cloud path — unchanged by this
  investigation, not independently re-verified this pass (no chat turn was
  run with any patient-shaped data — the diagnostic in §9 used a hardcoded
  synthetic string specifically to avoid needing to touch the redactor at
  all).
- **Commercial licensing — still unresolved, consistent with the task's own
  framing.** No written OpenRouter terms-of-service confirmation exists
  anywhere in this repository for any of: using OpenRouter as Dentisflow's
  underlying inference gateway, offering a platform-funded allowance to
  customers, or (under Architecture B, §7) provisioning per-org keys via
  OpenRouter's Management API. This document does not — and cannot — certify
  OpenRouter's terms permit commercial resale-shaped usage; that requires
  actual review of OpenRouter's current commercial terms (and likely written
  confirmation from OpenRouter) before any paid allowance product ships,
  independent of the technical readiness established above. Do not mark this
  resolved on the strength of this document.

  *Do not conflate this with a different, already-closed finding*: the
  reconciliation docs separately record an "entitlement/licensing
  foundation" item marked **Moot (2026-12-03)** per ADR 0050 — that is about
  Dentisflow's own internal license-tier/entitlement system (the project
  went closed-source, so no internal tiering was ever needed). It says
  nothing about OpenRouter's provider terms and must not be cited as if it
  did.
- Platform-admin gap (§5.2) is itself a security-relevant finding: until a
  real platform-admin role exists, any interim "increase an org's allowance"
  endpoint must be scoped as narrowly and explicitly as possible (e.g. a
  single superuser flag, not a new broad role) to avoid becoming a second,
  undocumented admin surface.

---

## 11. Permanent repair plan (Stage 1 done; Stages 2+ proposed, not approved)

1. ~~Make the default provider configuration-driven and credential-aware~~
   **DONE (Stage 1, see the status box at the top of this document).**
   The registry-order-fallback option this step originally floated was
   explicitly rejected at approval time ("do not silently select another
   provider based on arbitrary registry order") — the shipped fix is
   just the default *value* itself (`openai` → `openrouter`), nothing
   cleverer, plus the compose/template consistency fixes and the
   `cop_0008` repair for already-orphaned clinics. Kept here, struck
   through, so the earlier (superseded) option isn't mistaken for what
   was actually built.
2. Design and build the dollar-denominated allowance ledger (§8), config-driven
   default, admin-override field, Decimal arithmetic, pre-call reservation +
   post-call reconciliation against provider-reported usage, idempotent
   accounting for timeouts/retries.
3. Add the AI-enabled/disabled toggle and the platform-managed/own-key mode
   switch to `copilot_settings` and the settings UI, built around the
   already-existing Test Connection endpoint (§4) rather than a new one.
4. Add platform-wide spend ceiling (aggregate across all clinics on the
   shared deployment key) as its own guard, independent of per-clinic
   allowances.
5. ~~Fix the two stale master-report claims (§5.1)~~ **DONE (Stage 1)** —
   `K-6`/`L-7` added to `DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md`,
   plus the matching `E9` correction in
   `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md` and two new rows in
   `BASE_SYSTEM_FAILURE_REGISTER.md`.
6. Defer Architecture B (§7) and the full SaaS owner dashboard (§5.2)
   explicitly; design §8's schema so B can slot in later without a second
   budget system.
7. Resolve commercial licensing (§10) before any paid allowance ships,
   independent of and in parallel with the engineering steps above.

## 12. Verification and acceptance criteria (for the approved plan, once built)

- Mocked unit tests: budget ledger arithmetic (Decimal, not float), atomic
  reservation under simulated concurrency, idempotent reconciliation on
  retry.
- Real-provider tests (synthetic data only, low token caps): the §9 pattern,
  extended to cover an invalid key, an expired/exhausted key, and a missing
  key, each asserting the specific actionable error surfaces through
  `/settings/test` and through a live chat turn's SSE `error` event.
- Concurrency test: two simultaneous turns for one clinic at the allowance
  boundary — assert exactly one succeeds once the boundary is crossed, same
  shape as the existing token-limit `with_for_update()` behavior (§5.1).
- Tenant isolation: clinic A can never read clinic B's allowance, usage, key,
  or the platform key itself; platform-admin endpoints (once a role exists)
  are unreachable by an ordinary clinic admin.
- Browser E2E: settings page shows enabled/disabled, mode, allowance,
  remaining, renewal date, usage history, test-connection, add/replace/remove
  own key — none of it exposing the platform key or other orgs' data.
- Acceptance gate: this plan does not ship until (a) steps above pass review,
  (b) commercial licensing (§10) is resolved or explicitly accepted as a
  tracked risk, (c) the master report corrections (§5.1) are folded in.

---

**Reconciliation, 2026-12-06 (appended, not rewritten):** every technical claim in this baseline
doc was re-verified against the working tree as part of the outstanding-requirements investigation
program's §2 pass — all checked out (default-provider fix, the cross-tenant usage-leak fix, the
no-real-key-in-git finding, token-level concurrency guard, etc.). What this doc's own framing
("B30: automatic usage monitoring") undersold is the size of the still-unbuilt mandatory feature
behind it: a per-organization $10/month dollar allowance is not a single monitoring task, it is 7
distinct unbuilt sub-requirements (org AI enable/disable, managed-vs-own-key mode concept, the
allowance field itself, a platform-wide spending cap, B30 monitoring, real dollar-based usage
accounting, and dollar-based enforcement) that share one ledger and should be built together. Full
detail: `DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` §Q.38.
