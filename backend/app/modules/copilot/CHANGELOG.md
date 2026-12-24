# Changelog — copilot module

## Unreleased

- fix(GitHub #384, Schemathesis QA gate): `fetch_key_info` could crash with an unhandled
  `UnicodeEncodeError` instead of the documented `OpenRouterKeyInfoError` family when a stored
  clinic API key contains non-ASCII characters — `PATCH /settings`' `api_key` field has no
  charset restriction, so a malformed/fuzzed stored key reaches `POST /provider-usage/refresh`'s
  real outbound call, where httpx's own header encoding raises `UnicodeEncodeError` (a
  `ValueError` subclass, not `httpx.HTTPError`) while building the `Authorization` header —
  previously uncaught, surfacing as a bare 500 instead of the graceful-degrade error path this
  service exists to guarantee. Fixed by widening `fetch_key_info`'s exception handling to also
  catch `UnicodeEncodeError` and translate it into `OpenRouterUnavailableError`, honoring the
  function's own documented contract. See `provider_usage.py`'s `fetch_key_info`.

- feat(GitHub #206, simplified scope): default OpenRouter model is now DeepSeek
  (`deepseek/deepseek-v4.1-flash`, `app/config.py:COPILOT_MODEL_CHAT_OPENROUTER`) instead of
  Llama 3.3. No new code: `OpenRouterProvider` already forwards any model string unchanged
  (it's `OpenAIProvider` pointed at OpenRouter's endpoint), and `copilot_settings.model` was
  already a free-text per-clinic override — any DeepSeek model already worked before this
  change. This only moves the *fallback* a brand-new clinic gets. Clinical diagnosis, imaging
  and MedGemma/Vertex AI remain explicitly out of scope — see the GitHub issue's updated body.
- fix(GitHub #37, DF-36): real dollar-based AI cost accounting + concurrency-safe spending
  enforcement, superseding the always-zero `cost_cents`/`period_cost_cents` and the completely
  unenforced `monthly_cost_limit_cents` (confirmed by grep before this: zero write sites for
  the former, zero enforcement call sites for the latter — `ClinicBudgetGuard.check()` only
  ever read `monthly_token_limit`, so a clinic with no token limit but a configured dollar
  limit was never actually restricted, regardless of real spend).
  - **Real cost, not a static per-model price table**: `core.llm.base.Usage` gains
    `cost_usd: float | None`, populated in `openai_provider.py` from OpenRouter's own
    `usage.cost` field (confirmed against OpenRouter's current docs, 2026-12-22 — included
    automatically on every Chat Completions response, streaming or not, no opt-in parameter
    needed). Threaded through `orchestrator.TurnUsage`/`BudgetGuard.record()` end to end. Other
    providers that don't report cost (Anthropic's native API, etc.) correctly leave it `None`
    — never a guessed figure standing in for a real one. Because the number comes from the
    provider's own per-request accounting, switching models mid-period doesn't desync
    enforcement the way a locally-maintained price table would.
  - **Columns renamed and widened** (migration `cop_0009`): `cost_cents`/`period_cost_cents`/
    `monthly_cost_limit_cents` → `*_micro_usd` (cents was far too coarse for a call that often
    costs a fraction of a cent) and from `Integer` to `BigInteger` (caught by a test, not
    inspection: a 32-bit column caps a running total at ~$2,147, which a long-lived
    conversation or an uncapped clinic can realistically exceed — `whatsapp_kapso`'s own
    `provider_usage_charge_micro_usd` already used `BigInteger` for the identical reason). New
    `copilot_messages.cost_micro_usd` for per-turn granularity (that table's existing
    `input_tokens`/`output_tokens` were, independently, also never populated by any code path —
    now fixed alongside the cost fix in `bridge.py`'s `_persist_tail`, which zips each
    `TurnUsage` event onto its one corresponding assistant message).
  - **`ClinicBudgetGuard.check()` now evaluates the token limit and the dollar limit
    independently** — the exact defect this ticket reports: the old version returned `True`
    unconditionally whenever `monthly_token_limit` was `None`, even with a real dollar ceiling
    configured. Both are now checked under the same existing `SELECT ... FOR UPDATE` row lock
    (A2-dep.copilot-budget), so simultaneous requests/retries can't jointly exceed either cap —
    proven with a genuine two-connection race test, mirroring the existing token-concurrency
    regression.
  - **The $10/month managed-AI default** (CLAUDE.md SC-1, explicitly authorized 2026-12-13) is
    seeded on `CopilotSettingsService.get_or_create` for every brand-new clinic — but **never
    applies to a clinic using its own API key**, regardless of the stored value, reconciling the
    managed allowance with the customer-owned-key policy (ADR 0055 explicitly defers that
    reconciliation to SC-1's own scope). Honestly scoped per-clinic, not per-organization as
    CLAUDE.md's wording literally says — a true shared per-organization pool (mirroring
    `whatsapp_kapso.WhatsappOrganizationQuota`'s own multi-stage build) is separately-scoped
    follow-up work, not attempted here.
  - **An optional, OFF-BY-DEFAULT platform-wide cap** across every managed-AI clinic's combined
    spend (`PlatformSetting` key, best-effort unlocked aggregate — a coarse safety net, not a
    per-transaction guarantee) — deliberately never defaulted to an invented number ("do not
    introduce unapproved platform-funded allowances"); absent configuration, there is no
    additional ceiling beyond each clinic's own.
  - **Automatic provider-usage monitoring** (`tasks.refresh_all_provider_usage`, every 6h):
    live-checks OpenRouter's own `/key` endpoint for every clinic with its own configured key —
    never a managed clinic, whose "usage" would just be the deployment-wide shared key's
    platform-aggregate balance (the same leak class the existing `_provider_usage_response`
    leak-fix already guards against on the read path). Per-clinic failure isolation, same shape
    as the morning-digest task.
  - Tests: `tests/test_llm_orchestrator.py` (cost threading, multiple-models, exactly-once-per-
    round-trip), `tests/test_copilot_dollar_budget.py` (enforcement, the $10 default, own-key
    bypass, concurrency, platform-wide cap on/off), `tests/test_copilot_bridge.py` (per-message
    persistence), `tests/test_copilot_provider_usage_auto_refresh.py` (scope + isolation).

- fix(GitHub #111, DF-110): `copilot_integration_health`'s `configured` field required a
  clinic-level encrypted API key unconditionally — an admin who explicitly selected a keyless
  provider (Ollama) or who relies on this deployment's own managed/shared OpenRouter credentials
  (the centrally-funded architecture) saw "No API key configured" after a perfectly valid
  selection, as if they needed to add one. Now mirrors `router.list_providers`' own per-provider
  precedence (keyless, or a deployment-wide key, or the clinic's own) for whichever provider the
  clinic has actually selected. A clinic that has never touched copilot settings at all still
  reports `not_configured`, unchanged.

- fix(CUR-02, financial architecture program F1): the frontend's
  `useCopilotFormat().money()` built its own `Intl.NumberFormat` with a
  hardcoded `currency = 'EUR'` default — `CopilotPending.vue` always hit
  that default (no currency in its payload at all), and
  `CopilotResultCard.vue`'s own fallback almost always did too (tool
  results rarely echo a `currency` key). Both now call the shared
  `useCurrency().format()` (clinic-currency-aware, already the
  established composable everywhere else in the app) instead; `money()`
  removed from `useCopilotFormat` entirely rather than left as dead,
  duplicate code. `CopilotSettingsPanel.vue`'s separate `usdFormatter`
  is unrelated and untouched — OpenRouter provider spend is genuinely
  USD-denominated infrastructure cost, not a clinic-currency patient
  amount, so hardcoding USD there is correct, not a bug.
- fix(date/time architecture program): `events.py::_end_of_local_day`
  (the next-clinic-local-midnight TTL for `appointment.cancelled`
  nudges) was still doing its own raw-SQL `SELECT timezone FROM
  clinics ...` with a local `"UTC"` fallback — a leftover duplicate
  this program's consolidation (Task 4) was supposed to retire, missed
  because it's raw SQL rather than a `.timezone` attribute read (so
  invisible to the AST-based `test_timezone_resolver_convention.py`).
  Found by independent review. Any clinic now inheriting its
  organization's timezone (`Clinic.timezone IS NULL`, the common case
  post-migration) got nudge expiry computed in UTC instead of its real
  effective timezone. Fixed to call `clinic_zone_for(db, clinic_id)`;
  the convention test now also scans for this raw-SQL shape so it
  can't recur silently again.

- fix: Stage 1 of the AI/OpenRouter permanent repair
  (`AI_OPENROUTER_CONFIGURATION_AND_BUDGET_INVESTIGATION.md`) —
  `COPILOT_PROVIDER_DEFAULT` named `openai` while the only credential
  this platform centrally funds is `OPENROUTER_API_KEY`, so every
  brand-new clinic's first chat turn raised `LLMConfigError` with no
  recovery short of a manual DB edit. Changed the default to
  `openrouter`; forwarded it in `docker-compose.yml`/`docker-compose.prod.yml`
  (previously missing from both — only `docker-compose.coolify.yml` had
  it, and with the old value) and documented it in `.env.example`/
  `.env.prod.example`. `cop_0008` repairs clinics already orphaned on
  the old default (provider `openai`, no clinic-owned key) — skipped
  entirely on a deployment that actually configured `OPENAI_API_KEY`,
  so a genuinely-working "openai" clinic is never touched.
- fix: same pass — `GET/POST /provider-usage*` fell back to the
  deployment-wide key to answer "does this clinic have a key" and then
  reported that *shared* key's own OpenRouter balance as if it were the
  clinic's personal usage. Once `openrouter` became the default, this
  would have shown the platform's own aggregate account balance to
  every clinic's settings page. Usage reporting (not inference — that
  still correctly falls back to the deployment key) is now
  clinic-owned-key-only; a managed-AI clinic with no own key gets a
  clear "not available" message instead of a real number.
- feat: B24 unified cross-channel integration health view —
  `get_integration_health` owns the `copilot` entry (API-key-configured
  check; `provider_usage_synced_at`/`_sync_error` read as a
  verification signal only when `provider == "openrouter"`, since
  those fields never populate for a direct OpenAI/Anthropic key even
  on a healthy connection). Reads `CopilotSettings` directly — never
  `get_or_create` — so a health check can't have the side effect of
  creating a settings row for a clinic that never configured one.
- fix: `A2-dep.copilot` (Phase 1 reconciliation, scope-corrected) — the
  morning digest's double-fire guard was a `SELECT` against
  `session_metadata ->> 'dedup_key'` (JSONB, no index/constraint)
  checked before creating the `AgentSession`, which still left a
  TOCTOU race: two concurrent scheduler ticks could both pass the
  check before either committed, both run the real tool/LLM calls, and
  both create an `AgentSession` row — duplicating provider charges and
  tool execution, not just the row. `agent_sessions` gained a
  dedicated, globally-unique `dedup_key` column (core migration
  `0012`, backfilled from the old JSONB value) and the digest now
  attempts the claim as a single INSERT inside a savepoint, catching
  the real `IntegrityError` a genuine double-fire produces — the
  tool/LLM calls never start at all for the loser of the race, not
  just "run and get discarded after." Verified with a real two-
  connection concurrency test
  (`test_digest_claim_is_atomic_under_real_concurrency`), not just the
  existing sequential double-fire test (updated to query the new
  column). `AgentService.start_session` gained an optional `dedup_key`
  parameter; its other two callers (`copilot/service.py`,
  `copilot/router.py`) are unaffected (default `None`).

- fix: `A2-dep.copilot-budget` (Phase 1 reconciliation D.3/D.4) —
  `ClinicBudgetGuard.check()` (the monthly-token-limit enforcement every
  turn consults) was a plain read-then-compare against in-memory
  counters, concurrency-unsafe under simultaneous turns for the same
  clinic: two turns could both read "under limit" before either
  committed its own increment, so a clinic's configured cap could be
  silently exceeded (real-money duplicate-spend exposure). `check()` now
  takes a `SELECT ... FOR UPDATE` on the clinic's `copilot_settings` row
  and refreshes the counters from the DB before comparing — the lock
  serializes concurrent turns for the same clinic for the rest of the
  transaction, same remediation shape as `verifactu`'s already-safe
  `with_for_update()` job. `BudgetGuard.check()` (the orchestrator's
  `Protocol`) is now `async` to allow this; `record()` is unchanged (no
  lock of its own needed — `check()` already holds one). `ClinicBudgetGuard.__init__`
  gained a `db` parameter; both `bridge.py` call sites updated.

- feat: `GET /provider-usage` / `POST /provider-usage/refresh` — live
  usage and remaining-limit check against OpenRouter's own `/key`
  endpoint for whichever key this clinic's calls actually resolve to
  (per-clinic key, falling back to the deployment-wide one). Cached on
  `copilot_settings` (`provider_usage_*` columns, `cop_0007`); GET never
  makes a network call, only POST does. `limit`/`limit_remaining` are
  the key's own configured spending cap — the UI never calls this the
  account's total credit balance. A failed refresh leaves the prior
  numbers in place and only sets `provider_usage_sync_error`; never
  fabricates a replacement value. Only applicable when
  `provider == "openrouter"` — a silent no-op for every other provider.
  Settings UI: a new card under `/settings/integrations/copilot`, shown
  only when applicable, with a refresh button and an error banner.
- feat: `GET /providers` lists the registered LLM providers (label,
  default model, whether an API key is actually configured) so the
  settings UI can offer a real provider/model picker instead of a
  read-only display. The engine card at `/settings/integrations/copilot`
  now lets an admin switch provider and model directly; `PATCH /settings`
  already validated the choice server-side (rejects an unconfigured
  provider, 400), only the UI was missing.
- fix(#686): approving a request in the core agent approval queue (`POST /api/v1/agents/approvals/{id}/approve`) runs the queued call; it used to record the decision only, so an approved erasure erased nothing. The call runs with the reviewer's permissions and re-validated arguments, the request ends `executed` or `failed`, and a failed run's error comes back in the response. `approved` now means "decided but never finished" and is not retried. `GET /approvals?status=` takes only `pending`, `approved`, `rejected`, `executed`, `failed` (422 otherwise). The copilot itself does not use the queue (inline confirm), so its behaviour is unchanged; logged here because this module's architecture doc owns the agent layer (`docs/technical/copilot-agentic-architecture.md` §2.5).
- fix(#797): `PATCH /settings` with a `null` monthly limit now removes it, where it was silently ignored. A negative limit answers 422; a negative token limit used to be stored and stopped the copilot for the clinic.
- fix(#723): the paginated list query now ends its `order_by` on the primary key. Rows that tied on the sort column (same date, name or timestamp) were cut from different orderings on each page, so some appeared twice and others on no page.
- feat(#332): Ollama LLM provider adapter (self-hosted, local, no API key)
  over its OpenAI-compatible endpoint. `OLLAMA_SPEC` declares
  `needs_api_key=False`, a nullable `api_key_setting` and a new
  `base_url_setting` (`OLLAMA_BASE_URL`, default `http://ollama:11434`,
  `/v1` appended by the adapter) the factory now threads into
  `ProviderConfig`. `COPILOT_MODEL_CHAT_OLLAMA` default `llama3.1:8b`;
  spec registered from `on_activate`. No bridge, settings or UI change.
  The mandatory PHI redactor still runs upstream (the local-tier
  redaction relaxation from the #332 brief stays deferred), and save-time
  validation stays key-only: Ollama is not probed for reachability or
  model tool support (the brief's tool-use-incapable 422 stays deferred
  too). The endpoint is deployment-level (`OLLAMA_BASE_URL`), not
  per-clinic (the brief's per-clinic `base_url` stays deferred). Since the
  endpoint is the only one that can be dropped rather than unkeyed, the
  adapter wraps its stream and re-raises a connection failure as an
  `LLMConfigError` naming `OLLAMA_BASE_URL` (the setting) and the dialed
  URL, reporting a stall (`APITimeoutError`, the subclass) as a timeout
  rather than an unreachable host, instead of the SDK's bare
  `Connection error.`

- fix(#701): `SettingsUpdate.model` (100) and `provider` (20) are capped
  at their column lengths. `provider` was already rejected by the
  provider registry with a 400; `model` is free text and a long one hit
  the INSERT as a 500.

- fix(#687): the redaction boundary stops leaking names and contact details
  under keys its denylist did not list. `professional_name` and
  `created_by_name` (staff are data subjects too — the same columns are
  tokenized when returned as `first_name`/`last_name`), `recipient_email`,
  `billing_email`, `filename` / `original_filename` (an RVG is filed as
  `Surname_Firstname_date.dcm`, which is the identity the module's own
  matcher scores on) and `suggested_patient_id` are now covered. A value the
  symbol table already holds is tokenized under *any* key, so one payload
  can no longer send the same address as a token under `email` and verbatim
  under `recipient_email`. Guarded by
  `tests/test_redaction_key_coverage.py`, which walks every module's tool
  results rather than a restated list.
- fix(#332): `COPILOT_MAX_TOKENS` was declared in `Settings` and read
  nowhere, while `drive_turn` and `resume_turn` each hardcoded
  `max_tokens=4096`, so the setting an operator could change did
  nothing. Both call sites read it now. It is documented in
  `.env.example` and `.env.prod.example`, and forwarded by
  `docker-compose.yml` and `docker-compose.prod.yml` - the backend
  service lists its environment explicitly, so documenting the key
  without forwarding it would have left the operator's change inside
  the container's 4096 default.
- fix: the Coolify stack forwarded no LLM API key, so the copilot raised
  `LLMConfigError` on every request there whatever the operator
  configured. `docker-compose.coolify.yml` now maps every provider key
  (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`,
  `OPENROUTER_API_KEY`, `GROQ_API_KEY`) plus
  `COPILOT_PROVIDER_DEFAULT`, like `docker-compose.prod.yml` already did,
  and `tests/test_copilot_compose_wiring.py` derives the required keys
  from the registered provider specs so the two stacks cannot drift
  apart again. `COPILOT_PROVIDER_DEFAULT` and `COPILOT_MAX_TOKENS` are
  forwarded there too, for the same reason. The guard also covers a
  keyless provider's endpoint setting (`OLLAMA_BASE_URL`), which fails
  the same way when it is not forwarded.
- feat(#332): OpenRouter + Groq LLM provider adapters, same subclass shape
  as Gemini over their OpenAI-compatible endpoints (`OPENROUTER_API_KEY` /
  `GROQ_API_KEY` + per-provider default models, specs registered from
  `on_activate`). No bridge, settings or UI change.
- feat(#332): Gemini LLM provider adapter over Google's OpenAI-compatible
  endpoint (same wire format and `openai` tool dialect as `OpenAIProvider`;
  `GEMINI_API_KEY` + `COPILOT_MODEL_CHAT_GEMINI`, spec registered from
  `on_activate`). No bridge, settings or UI change: selection and
  validation are registry-driven.
- feat(i18n): Hindi (`hi`) locale for the module's frontend layer; Hindi subject for the morning digest email.
- test(#552): branch-scoped uninstall round-trip test (heads, branch downgrade, reinstall).
- chore(#557): slot/settings permission gates now reference PERMISSIONS constants (no behavior change).

- fix(#532): re-confirming an approved write replays the stored result
  instead of executing the tool again (retry/double-click safe).
- fix(#586): redaction tokens are salted per conversation
  (`copilot_conversations.redaction_salt`, minted on first use, never
  logged) and widened to 12 hex chars. Same value maps to unrelated
  tokens across conversations; dictionary attacks over low-cardinality
  fields (e.g. birth dates) no longer apply to the token holder.
- feat(i18n): Telugu (`te`) locale for the module's frontend layer.
- feat(i18n): Telugu (`te`) morning-digest email subject.
- fix: a confirmed write tool now publishes its module namespace on the data
  bus. The confirmation stream only returns `tool_result` (no `tool_call`), so
  the old lookup of a tool message never matched and no page refetched (#568).

- feat: Arabic subject for the morning digest email ("الملخص اليومي", same
  wording as the `ar/` template title; from #426 by @dev-7aider).

- Dropped the unused `nav.copilot` locale key (sidebar entry removed in #467).

- feat(#232): no standalone sidebar entry — the assistant launcher is the app-overlay floating button; manifest `navigation` is empty.
- fix(#452): the chat stream refreshes the session once and replays the turn when the first response is a 401; a failed refresh shows `copilot.sessionExpired` (all locales) and ends the session instead of dropping `HTTP 401` into the chat.

- refactor(#332): resolve LLM providers through a process-wide registry;
  Copilot registers the existing OpenAI and Anthropic specifications from
  `on_activate()` so only an installed module affects runtime. Settings and
  the bridge now read default models, API-key requirements and tool dialects
  from the registered specification instead of provider-name branches.

- feat(#46): history scoping, nudge visibility, and agent-context grant sets
  resolve flag-aware (`RBAC_FROM_DB` on: custom roles and per-clinic
  overrides apply to chat, digest, pendientes, and tool calls).

- feat(#343): morning-digest subject line localized for all 9 communication languages (was es/en with es fallback).

- feat(#332): Anthropic joins OpenAI as a live LLM provider — per-clinic `copilot_settings.provider = "anthropic"` streams chat turns through `AnthropicProvider` (`app/core/llm/anthropic_provider.py`). The bridge now passes the provider-matching tool-schema dialect to the orchestrator, settings-save rejects `anthropic` when `ANTHROPIC_API_KEY` is missing, and switching provider without naming a model falls back to that provider's default (`COPILOT_MODEL_CHAT_ANTHROPIC`).

- feat(i18n): Arabic (ar) locale for the module's frontend layer.
- feat(i18n): the frontend layer's directional spacing, borders, text alignment and inset positioning now resolve against the document direction (physical→logical CSS utilities, Arabic RTL support).


- fix(#101): the module's frontend adopts the useApi error contract — 400/409/422 failures the UI used to swallow now toast the backend's message; calls whose surrounding code already presents the error pass `errorToast: false` (single toast), and hand-built error reads use the shared `errorMessage`/`errorDetail` helpers.

- feat(#131): German (de) locale for the module's frontend layer.
- feat(#144, #132): Polish (pl) and Italian (it) locales for the module's frontend layer.
- feat(#334): Hungarian (hu) locale for the module's frontend layer.
- fix(#184): `PERMISSIONS` imported from `~~/app/config/permissions` (the `~/` form only worked through the layer-aliasing fallback).
- i18n: add Tamil locale (`ta.json`) with full UI coverage.

- style(lint): first ESLint pass over this module's frontend layer —
  module layers were outside the linter's base path until now, so
  CI had never checked them. Mostly auto-fixed formatting; see the
  PR for the handful of manual fixes.

- fix(ui): surface the API error instead of a generic toast in the settings panel save.
  `catch {}` discarded the server's message, so any failure read as
  "Error" with no way to tell what went wrong. Now via
  `errorMessage()` / `errorDetail()`.

- i18n: add Portuguese locale (`pt.json`) with full UI coverage.

- i18n: add French locale (`fr.json`) with full UI coverage.

- feat(pending): "Pendientes" feed (IA redesign Fase 2, ADR 0015). New
  read-only `GET /pending` aggregates overdue recalls + budgets awaiting
  response through the tool registry with the caller's role (RBAC parity;
  no new tables, `depends = []` holds). Drawer gains a [Pendientes | Chat]
  segmented control (`CopilotPending.vue` + `CopilotDrawer.vue`); each row
  deep-links to the owning module. Cash-mismatch and the "Hecho"/done
  timeline filter are deferred until their tools exist.

- feat(nudges): event-driven proactive nudges (ADR 0014 §Deferred). New
  `copilot_nudges` table (`cop_0004`); `appointment.cancelled` →
  "fill the freed slot from recalls?" nudge, deduped per appointment with
  a same-day TTL and per-viewer permission gating. New endpoints
  `GET /nudges` + `POST /nudges/{id}/dismiss` (`copilot.chat`); drawer
  renders banners (`CopilotNudges.vue`) whose text/prompt are localized
  client-side from `kind` + `payload`. Subscription only — `depends = []`
  holds.

- feat(observability): `GET /copilot/metrics` (gated by `copilot.supervise`)
  — read-only usage dashboard aggregating `agent_audit_logs` (filtered to
  copilot agents) for tool-call counts, error rate, average latency,
  conversation count, top tools, and monthly token-budget usage. No new
  table. Surfaced as a "Usage" card on the settings panel.

- feat(digest): morning digest v2 — multi-recipient + clinic-timezone
  aware. `copilot_settings.digest_recipient_user_id` (single FK) becomes
  `digest_recipient_user_ids` (JSONB list, migration `cop_0003`); the
  task sends one email per recipient, each scoped to that recipient's
  role, and matches `digest_hour` against the clinic's local hour
  (`clinics.timezone`) instead of server-local. Settings PATCH validates
  recipients are clinic members; the settings panel gains a recipient
  multi-select.

- refactor(scheduler): declare the morning-digest job via
  `get_scheduled_jobs()` instead of being imported by name in
  `app/core/scheduler.py`. The scheduler now registers jobs only for
  loaded modules, so an uninstalled copilot contributes no job (resolves
  the import-coupling tech debt noted in ADR 0014).

- fix(settings): `CopilotSettingsService.update` validated `OPENAI_API_KEY`
  even when the PATCH did not touch `provider`, breaking digest-only opt-in
  on deployments without a key (CI). Now validates only on provider change.

- feat(digest): opt-in morning digest email (proactivity v1, ADR 0014) —
  deterministic daily briefing (today's agenda, overdue recalls, budgets
  awaiting response) gathered through the tool registry with the
  recipient's role permissions. New `copilot_settings` columns
  (`cop_0002`), hourly scheduler job, ES/EN email templates, settings
  page at `/settings/integrations/copilot`, `copilot.digest.sent` event.

- feat(playbooks): system prompt now ships three multi-step playbooks
  (daily briefing, prepare visit, fill gap from recalls) and the
  empty-state suggestions gained `workflows`, `recalls` and `money`
  categories with six new permission-gated chips (ES+EN).

- fix(bridge): `_tool_names_for` now actually excludes `exposes_free_text`
  tools when redaction is enabled (the CLAUDE.md contract promised this but
  no tool had the flag until `recalls.get_recall` landed).

- chore(copilot): `auto_install=True` — the module now installs on every
  clinic by default instead of requiring manual activation from the module
  admin UI.

- fix(copilot): after a confirmed write tool, publish the mutated module's
  namespace on the shared client `useDataBus` so the owning page refetches.
  Fixes appointments booked via the copilot not appearing in the agenda
  until a manual reload — the row persisted, but the decoupled agenda view
  was never told to refresh. Generic: forwards `{module}` from the tool name,
  no hardcoded consumer.

- fix(copilot): `CopilotSlotCard` reads `find_free_slots`' new `free_windows`
  shape and renders each as a real time range + duration (e.g. "16:00–19:00
  · 3h") instead of a bare start-time chip.

- feat(copilot): UI Fase 1 (PR-C) — humanized confirmations + copy. Write
  confirmations now render labeled rows (`CopilotConfirmCard`) instead of raw
  JSON: ids resolved to names via a session name cache harvested from read
  tools (`patient_id` → "Olivia Wilson"), ISO datetimes formatted, a friendly
  action line, and a red ring + "can't be undone" note for destructive tools
  (cancel/delete/refund). Assistant messages get a hover "copy" button.
  ES/EN parity. Frontend-only.

- chore(copilot): default OpenAI chat model → `gpt-5.4-mini`
  (`COPILOT_MODEL_CHAT_OPENAI`). The OpenAI provider now sends
  `max_completion_tokens` instead of `max_tokens` for GPT-5 / o-series
  models, which reject the legacy param.
- feat(copilot): UI Fase 1 — rich result cards. Tool results now render as
  typed cards instead of a bare chip: `CopilotPatientCard` (search_patients,
  get_patient), `CopilotAppointmentCard` (get_day_overview, get_appointment),
  `CopilotSlotCard` (find_free_slots, get_availability), with a generic
  key/value fallback for the rest (reports, timeline, …) via
  `CopilotResultCard`. The tool chip is now an accordion (expanded by
  default) toggling the card; `ToolUiMessage` carries `args`/`result`;
  locale-aware date/money formatting (`useCopilotFormat`); ES/EN parity.
  Frontend-only; no backend or tool-contract changes.
- fix(copilot): expose "New conversation" action (calls `reset()`) on the
  `/copilot` page header and the slide-over header, shown once a
  conversation has messages and disabled while streaming. Previously an
  open conversation could not be cleared from the UI.
- feat(copilot): UI Fase 0 — rebrand the surface to **"IA"** across i18n
  (ES/EN), markdown rendering for assistant replies (`CopilotMarkdown`,
  `marked` + `isomorphic-dompurify`, sanitized), permission-filtered
  empty-state starter chips (`CopilotSuggestions`), a live activity phase
  indicator ("Trabajando…/Redactando…" instead of static "Pensando…"), and
  a privacy trust line under the composer. Frontend-only; no backend or
  contract changes.

- feat(copilot): initial backend — conversational agent over Dentisflow
  (issue #81 Layer C). Tables `copilot_conversations`, `copilot_messages`,
  `copilot_settings` on the `copilot` Alembic branch. SSE chat
  (`/sessions/{id}/messages`) driving the core orchestrator, inline
  write-confirmation (`/sessions/{id}/confirmations/{call_id}`),
  per-clinic provider/model/budget settings, and per-clinic token budget.
  Conversations link to a core `agent_sessions` row so tool calls audit
  to `agent_audit_logs`. Mandatory PHI redaction; OpenAI provider only in
  v1. `auto_install=False`, `removable=True`.
- feat(copilot): Nuxt layer — global `<CopilotMount>` (FAB + slide-over,
  Cmd/Ctrl+K) mounted via the new host `app.overlays` slot, a `/copilot`
  page, streaming chat over `fetch`+`ReadableStream` (`useCopilotStream`),
  tool-call chips and inline confirmation cards (`useCopilot`). Mobile-
  first, ES default + EN parity, permission-gated by `copilot.chat`.
