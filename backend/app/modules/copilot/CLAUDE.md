# Copilot module

Conversational AI agent over Dentisflow (issue #81). A thin **surface**
over the core agentic engine (`app/core/agents` + `app/core/llm`): it
persists conversations, streams chat over SSE, and gates writes with
inline confirmation. RBAC parity is the whole point — the agent can
never see or do anything the calling user couldn't through the UI.

## Public API

Routes mounted at `/api/v1/copilot/`.

- `POST   /sessions`                          — create chat session; `copilot.chat`
- `GET    /sessions`                          — list (own, or all with `read_all`); `copilot.history.read`
- `GET    /sessions/{id}/messages`            — replay transcript; `copilot.history.read`
- `POST   /sessions/{id}/messages`            — send a turn, **SSE** stream; `copilot.chat`
- `POST   /sessions/{id}/confirmations/{cid}` — confirm/reject a pending write, **SSE**; `copilot.chat`
- `POST   /sessions/{id}/end`                 — close; `copilot.chat`
- `GET    /settings` · `PATCH /settings`      — provider/model/budget/digest; `copilot.configure`
- `GET    /providers`                          — registered LLM providers + whether each has its key configured (never the key itself); `copilot.configure`
- `GET    /provider-usage`                     — cached OpenRouter key usage/limit (no network call); `copilot.configure`
- `POST   /provider-usage/refresh`             — live-checks OpenRouter's own `/key` endpoint and caches the result; `copilot.configure`
- `GET    /metrics`                            — usage observability (read-only); `copilot.supervise`
- `GET    /pending`                            — "Pendientes" feed (read-only, deep-links); `copilot.chat`
- `GET    /nudges`                             — active proactive nudges (viewer-gated); `copilot.chat`
- `POST   /nudges/{id}/dismiss`               — dismiss a nudge; `copilot.chat`

SSE events: `token`, `tool_call`, `tool_result`, `confirmation_required`,
`usage`, `done`, `budget_exceeded`, `error`.

## Dependencies

`manifest.depends = []`. Copilot consumes tools through the global
registry only; it never imports another module's service. Modules
participate by registering their own `tools.py`.

## Permissions

`copilot.chat`, `copilot.history.read`, `copilot.history.read_all`,
`copilot.supervise`, `copilot.configure` (declared relative; registry
namespaces them).

## Tools exposed

None — copilot is a consumer, not a provider, of tools.

## Events emitted

| Event | When | Payload keys |
|---|---|---|
| `copilot.session.started` | new conversation | `clinic_id`, `conversation_id`, `user_id` |
| `copilot.session.ended` | conversation closed | `clinic_id`, `conversation_id` |
| `copilot.digest.sent` | morning digest emailed | `clinic_id`, `recipient_user_id`, `date`, `email_status` |

(`copilot.tool.invoked` / `copilot.budget.threshold_reached` remain
reserved — the `GET /metrics` dashboard reads `agent_audit_logs` directly
rather than emitting per-call events.)

## Events consumed

| Event | Handler | Effect |
|---|---|---|
| `appointment.cancelled` | `events.on_appointment_cancelled` | create a `copilot_nudges` row ("fill the freed slot from recalls?"), deduped per appointment, same-day TTL |

Subscription only — copilot never imports the publisher (ADR 0003), so
`depends = []` holds.

## Lifecycle

- `installable=True`, `auto_install=False` (optional module, opt-in per
  project rule), `removable=True`. Own Alembic branch `("copilot",)`.

## Gotchas / non-obvious invariants

- **`COPILOT_PROVIDER_DEFAULT` must always name a provider this
  deployment actually forwards a credential for.** It's what
  `CopilotSettingsService.get_or_create` uses for a clinic's very first
  settings row — pointing it at a provider with no forwarded key makes
  every such clinic's first chat turn fail with no recovery short of a
  manual DB edit (Stage 1 root cause,
  `docs/technical/AI_OPENROUTER_CONFIGURATION_AND_BUDGET_INVESTIGATION.md`).
  Dentisflow centrally funds OpenRouter, so that's the default; changing
  it means also configuring and forwarding the matching `*_API_KEY` in
  every compose stack (`tests/test_copilot_provider_default_config.py`
  guards all three). `cop_0008` is a one-time data repair for clinics
  already orphaned on the old default — it is not itself the fix and
  does nothing on a deployment where `OPENAI_API_KEY` is genuinely
  configured.
- **Provider-usage *reporting* is clinic-owned-key-only — never fall
  back to the deployment-wide key there, even though inference itself
  correctly does.** `_provider_usage_response` (router.py) and
  `refresh_provider_usage` (service.py) both resolve the key for
  display purposes from `CopilotSettingsService.decrypted_api_key(row)`
  alone. The deployment-wide key is shared by every clinic on this
  Dentisflow-managed-AI deployment, so its own `/key` balance is a
  platform-aggregate number — reporting it as "this clinic's usage"
  would leak every other clinic's contribution to that same number.
  `get_provider()` in `bridge.py`/the test-connection endpoint is the
  one place that *should* still fall back to the deployment key —
  that's what makes managed AI work at all; only the usage-display
  surface stays scoped to a clinic's own key.
- **`ClinicBudgetGuard.check()` is async and takes a row lock — don't
  make it synchronous again.** It's called once per provider round-trip
  inside `orchestrator.run_turn`'s loop (`await budget.check()`), so a
  cheap in-memory comparison looks tempting, but the monthly-token
  counters on `copilot_settings` are shared mutable state across
  concurrent turns for the same clinic — a plain read-then-increment let
  two simultaneous turns both pass the check before either committed
  (A2-dep.copilot-budget). `check()` takes `SELECT ... FOR UPDATE` on
  the clinic's row and refreshes the counters from the DB before
  comparing; `record()` needs no lock of its own because `check()`
  already holds one for the rest of the transaction.
- **Inline confirmation, not the approval queue.** A WRITE/DESTRUCTIVE
  tool suspends the turn (an assistant `tool_use` block with no matching
  `tool_result` in `copilot_messages`); the user resolves it via the
  confirmations endpoint. The core `AgentApprovalQueue` is reserved for
  the later service/supervisor mode. `COPILOT_GUARDRAILS` disables the
  queue triggers but keeps rate limits + denylist.
- **History is real space.** `copilot_messages` store real values; the
  redactor tokenizes only on the way to the provider. Tokens are
  deterministic *per conversation* (salted, `redaction_salt` column),
  so a resumed turn re-derives the same token while other
  conversations see unrelated ones (#586).
- **`AgentContext.permissions` is the caller's effective grant set** (flag-aware:
  DB resolution when `RBAC_FROM_DB` is on, the static merged map otherwise)
  — identical to what routers enforce. Every tool call re-checks at the chokepoint.
- **PHI redaction is mandatory** by default (`copilot_settings.redaction_enabled`).
  Tools flagged `exposes_free_text` are excluded from the cloud path.
  What the redactor does and does not guarantee (pseudonymization, the
  free-text gap, cross-session correlation):
  `docs/technical/copilot-agentic-architecture.md` §15.
- **SSE owns its DB session.** Streaming endpoints open their own
  `async_session_maker` session for the stream, not `Depends(get_db)`.
- **Automatic provider-usage refresh (GitHub #37, DF-36).**
  `tasks.py::refresh_all_provider_usage` runs every 6h — registered via
  `get_scheduled_jobs()`, same shape as the digest job — and live-checks
  OpenRouter's own `/key` endpoint for every clinic with its own
  configured key. Deliberately queries only
  `api_key_encrypted IS NOT NULL` rows: a managed clinic has no own key
  to check, and refreshing the deployment-wide shared key's balance
  would report a platform-aggregate number, not that clinic's own — the
  identical leak the existing `_provider_usage_response` read-path fix
  already guards against.
- **Morning digest (proactivity v1).** `tasks.py::send_morning_digests`
  runs hourly — registered via `get_scheduled_jobs()` (the module owns
  the `ScheduledJob` spec; the scheduler imports nothing) — and emails a deterministic
  (no-LLM) briefing to opted-in clinics
  (`copilot_settings.digest_enabled/digest_hour/digest_recipient_user_ids`,
  migrations `cop_0002`/`cop_0003`). **v2:** `digest_recipient_user_ids`
  is a JSONB list (one email per recipient, each scoped to that
  recipient's role) and `digest_hour` is matched against the **clinic's
  local hour** (`clinics.timezone`), not server-local. The recipient list
  has no FK — a deleted/expelled user leaves a stale id, which the task
  skips when it doesn't resolve to an active clinic member. Data is
  gathered ONLY via `tool_registry.call()` with the recipient's role
  permissions — never query other modules' tables from the task. Config
  UI at `/settings/integrations/copilot`. Design:
  `docs/technical/copilot/proactivity.md` + ADR 0014.
- **Nudges are event-driven, not LLM.** `events.on_appointment_cancelled`
  writes a `copilot_nudges` row; the drawer (`CopilotNudges.vue`) renders
  the localized text + chat prompt from `kind` + `payload` (the row
  stores no copy, so it stays locale-correct). Deduped per clinic on
  `dedupe_key`; `expires_at` is the next clinic-local midnight and expired
  rows are filtered out (no purge needed). `required_permission` gates
  visibility per viewer. Acting on a nudge sends its prompt as a chat
  turn and dismisses it.
- **Usage metrics read `agent_audit_logs`.** `GET /metrics`
  (`CopilotMetricsService`) joins audit logs to copilot agents
  (`agents.type == "copilot"`); there's no copilot-owned metrics table.
- **Provider usage is two distinct numbers, never conflated.** The
  `period_*` columns on `copilot_settings` are Dentisflow's own estimate
  (computed from `agent_audit_logs`, reset monthly by `_roll_period`).
  The `provider_usage_*` columns (`cop_0007`, `provider_usage.py`) are
  OpenRouter's own live answer to "how much of *this key's* configured
  spending cap is left" — fetched only on `POST /provider-usage/refresh`,
  never on a plain `GET`. OpenRouter's `limit`/`limit_remaining` are the
  key's own cap, not the account's total credit balance — never relabel
  them as the latter in UI copy. A failed refresh only ever sets
  `provider_usage_sync_error`; the numeric fields and
  `provider_usage_synced_at` (last *successful* sync) are left exactly
  as they were, so the panel can show a stale-but-real number next to a
  live error rather than a wiped or guessed one.
- **Pendientes aggregates via tools, not imports** (ADR 0015).
  `PendingService` calls `recalls.list_due_recalls` / `budget.list_budgets`
  through the registry with the caller's role — same path as chat/digest,
  so RBAC parity holds and `depends = []` stays true. It reuses one
  per-clinic agent + one session (metadata `surface=copilot_pending`) so a
  drawer open doesn't insert rows each time. Read-only: items deep-link to
  the owning module; the agent writes nothing here.

## Standing deferral (2026-12-07) — partially superseded, 2026-12-22 (GitHub #37, DF-36)

The AI budget-governance program — organization-level enable/disable, the $10/month allowance,
dollar-based usage accounting and enforcement, managed-AI vs. own-key mode as an explicit concept,
a platform-wide spending cap, and automatic usage monitoring (B30) — was confirmed mandatory core
scope (Stage C) but not yet authorized to build. Root CLAUDE.md's 2026-12-13 SC-1 authorization
superseded that deferral for this program specifically, and GitHub #37 (closed 2026-12-22)
implemented the pieces the ticket actually described: real dollar accounting (provider-reported
`Usage.cost_usd`, never a static price table), concurrency-safe dollar+token enforcement, the
$10/month managed default, an optional off-by-default platform-wide cap, and automatic
provider-usage monitoring every 6h for own-key clinics — see this module's own CHANGELOG entry
for the full write-up and honest scoping notes (implemented **per-clinic**, not the
per-organization pool the authorization's wording literally names; no new platform-admin
RBAC-gated management UI was built — mirroring `whatsapp_kapso`'s own full multi-stage quota
build was explicitly out of scope for this one ticket). "Organization-level enable/disable" as
its own distinct admin toggle, and the full per-organization aggregated pool, remain not built —
genuine remaining gaps, not silently closed. The existing provider config, live chat path, key
resolution/storage, and token-level concurrency guard remain solid and were extended, not
replaced, by this work.

## Related ADRs / docs

- `docs/technical/copilot-agentic-architecture.md` (the full plan)
- `docs/adr/0001-modular-plugin-architecture.md`
- `docs/adr/0002-per-module-alembic-branches.md`

## CHANGELOG

See `./CHANGELOG.md`.
