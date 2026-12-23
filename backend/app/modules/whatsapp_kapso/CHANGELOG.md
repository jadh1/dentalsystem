# Changelog — whatsapp_kapso module

## Unreleased

- fix(CI repair, 2026-12-24): `wak_0012`'s `depends_on` was wrong — its docstring claimed no
  new cross-module dependency was needed, but `whatsapp_kapso_inbound_events.resolved_patient_id`
  is a real FK into `patients.id` (`patients` is already in this module's `manifest.depends`,
  just not declared on this specific revision). Added `depends_on=("pat_0001",)` (caught by
  `test_migration_depends_on.py`).

- fix(GitHub #389 reconciliation, 2026-12-24): corrected an imprecise design decision from the
  initial shared-sender pass (below) — template-kind sends were unconditionally refused on the
  theory that Meta's template-fidelity rule blocked the mandatory disclosure. That reasoning was
  wrong: Meta never re-reviews a NAMED parameter's runtime value (exactly how `patient_name`
  already works for every dedicated-number send today), so every registry template's existing
  `clinic_name` parameter already supports disclosure via its formatted value, with no new
  template body needed. The real, narrower prerequisite — a template must be approved against
  the SENDING number's own WABA, and the shared platform number's WABA is necessarily different
  from any clinic's — is what new `WhatsappSharedSenderTemplate` (migration `wak_0013`,
  platform-number-scoped sibling of `WhatsappKapsoTemplate`) and
  `SharedSenderTemplateAdmin.provision_templates`/`sync_templates` now let be satisfied once a
  real platform number exists. Extracted `KapsoService._resolve_or_create_on_waba` (the pure
  Meta-interaction decision logic) out of `_provision_one` so both the clinic-scoped and
  platform-number-scoped paths share one implementation — zero behavior change to the dedicated
  path, proven by the existing 35-test `test_template_provisioning.py`/`test_template_
  activation.py` suite passing unmodified. `KapsoAdapter._send_shared` now sends a template-kind
  message when an approved template exists for the platform number, and refuses with the
  accurate reason (no approved template on this WABA yet) otherwise. 2 new platform-admin
  endpoints (`POST .../numbers/{id}/templates/{provision,sync}`, the former also gated by the
  existing `WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES` flag — reused, not duplicated). 7 new tests.
  **Still dormant**: no template submitted anywhere, no real platform number exists, every
  provider call in every test mocked. See module CLAUDE.md's "Shared Dentisflow-owned WhatsApp
  sender" section for the full corrected design.

- feat(GitHub #389, 2026-12-23): shared Dentisflow-owned WhatsApp sender — approved after
  Kapso's written confirmation its Terms permit the architecture (Meta's own policy position
  remains unconfirmed; the risk is accepted knowingly, not resolved by this work). New
  `WhatsappKapsoPlatformNumber`/`WhatsappSharedSenderParticipation`/
  `WhatsappSharedSenderInboundEvent` tables (migration `wak_0012`); new `shared_sender.py`
  module (platform-number admin, participation admin, limits/kill-switch, webhook resolution,
  context.id attribution + quarantine, secure action-link JWTs). `KapsoAdapter` gains a
  three-gate shared-sender send path (global config flag, platform-number enable flag, clinic
  authorization) that only ever runs when no dedicated `WhatsappKapsoSettings` row exists for
  the clinic — zero behavior change to the existing dedicated-number path, proven by the full
  565-test `whatsapp_kapso`+`notifications` regression passing unmodified. Mandatory
  Dentisflow+clinic disclosure on session-kind sends; template-kind sends explicitly refused
  (Meta template-fidelity constraint — see module CLAUDE.md for why). 8 new endpoints, 2 new
  platform permissions (`platform.whatsapp_shared_sender.{read,write}`), 32 new tests
  (`test_shared_sender.py`). Dormant by design: every gate defaults off/absent, no capacity
  purchased, no messaging activated, every provider call mocked in every test. Full design
  rationale, known gaps, and verification evidence: module CLAUDE.md's own "Shared
  Dentisflow-owned WhatsApp sender" section.
- fix(GitHub #389 verification, 2026-12-23): two real defects found and fixed while verifying
  the above, not silently worked around. (1) `test_uninstall_roundtrip.py`'s own hand-copied
  `KAPSO_TABLES` set went stale the moment `__init__.py`'s was updated for the 3 new tables —
  fixed at the root by importing the real constant instead of maintaining a second copy
  (the identical architectural fix this file's own earlier entry above already applied to a
  hardcoded-step-count bug of the same shape). (2) `wak_0012`'s new `created_at`/`updated_at`
  columns were missing `nullable=False` (present via `server_default` only), disagreeing with
  `TimestampMixin`'s `Mapped[datetime]` typing — caught by `test_cli_db_check_drift.py`
  reporting a genuine schema mismatch, not a false alarm. Fixed to match every other
  migration's own convention in this module.

- fix(CI repair #203/#204/#384, architectural, 2026-12-23): superseded the `-11` literal bump
  below with a real fix. A hardcoded downgrade step count can only ever go stale the moment a
  new revision lands — by construction, nothing re-derives it — and it already went stale
  twice (`-4` → `-10` → `-11`, each bump just chasing the next migration). Five sibling
  modules (`calendar_sync`, `patient_relationships`, `sdi_it`, `leads`, `integrations`) already
  call the real production resolver, `app.core.plugins.processor._downgrade_target_for`, which
  counts this branch's own migration files at call time (`_count_owned_revisions`) — the exact
  mechanism the real uninstall endpoint uses, and the reason those five have never gone stale.
  Switched this test to the same call instead of a fourth literal bump. A repo-wide audit of
  every module's own `test_uninstall_roundtrip.py` found the identical bare-hardcoded pattern
  in 25 other modules (currently correct, equally fragile) and a loop-until-gone workaround in
  12 more — documented in the test's own module docstring as a known latent-risk inventory, not
  fixed in bulk (out of this fix's scope; only whatsapp_kapso was ever actually broken).
  Verified against a genuinely isolated, disposable PostgreSQL instance (not the shared dev/test
  database, and with a real `pg_dump` available) both standalone and as part of the full
  `-m alembic_roundtrip` suite: **70 passed, 0 failed** (1214s). This is the first time this
  specific test has been verified against an isolated instance rather than by chain inspection
  alone — the live dev-database caveat in the superseded entry below no longer applies.

- feat(GitHub #38, DF-37): Kapso-reported WABA usage reconciliation — **corrects this
  module's own earlier "Known gaps" claim** ("Kapso's managed billing doesn't expose
  per-customer spend") against Kapso's current, directly-confirmed API reference
  (2026-12-22): `GET /platform/v1/whatsapp/accounts/{waba_id}/usage` exists and reports real,
  Meta-billed usage (`billable_messages`, `customer_charge_micro_usd`) per WABA. New
  `client.get_waba_usage` + `service.KapsoProviderUsageService.refresh` (mirrors
  `copilot.service.ClinicBudgetGuard`'s sibling `refresh_provider_usage` exactly: never
  fabricates a number, a failed sync only touches `provider_usage_sync_error`, the last
  known-good figures and `provider_usage_synced_at` are left untouched). New columns on
  `whatsapp_kapso_settings` (migration `wak_0011`): `provider_usage_billable_messages`,
  `provider_usage_charge_micro_usd`, `provider_usage_period_{start,end}`,
  `provider_usage_synced_at`, `provider_usage_sync_error` — distinct from, and never
  conflated with, `WhatsappOrganizationQuota`'s own locally-incremented counters (this
  deployment's own count of sends it itself issued, with zero visibility into whether
  Kapso/Meta's own billing agrees). **Centrally-managed clinics only** — every
  `KAPSO_PLATFORM_BASE` call authenticates with the central `KAPSO_API_KEY`, which has no
  visibility into a self-managed clinic's own, separate Kapso project; that case reports a
  clear "not applicable" error, never a fabricated figure. New `GET /provider-usage` (cached,
  no network call) and `POST /provider-usage/refresh` (live check), same shape as copilot's
  `/provider-usage[/refresh]`. Tests: `tests/modules/whatsapp_kapso/
  test_provider_usage_reconciliation.py` (self-managed not-applicable, no-WABA-yet, a
  successful live check, a failed one preserving last-known-good numbers, an unconfigured
  clinic).

- fix(GitHub #119, DF-116): `_process_inbound_message`/the retired
  `router._process_event` rollback path called
  `NotificationGateway.resolve_patient_by_phone` expecting at most one
  match — a shared family/household WhatsApp number could crash the whole
  processing tick (`MultipleResultsFound`) or, on a formatting-only
  suffix collision, silently attach the reply to an arbitrary patient.
  Both call sites now handle the resolver's real contract (a list — zero,
  one, or more matches) and route an ambiguous/unknown sender to
  `notifications`' new unassigned inbox instead of guessing. See that
  module's own CHANGELOG for the full fix.

- fix(GitHub #120, DF-117): `process_staged_events`'s per-item processing could durably record a
  `patient_timeline` entry for an inbound reply whose own `CommunicationMessage` row later rolled
  back (a later sibling item's failure, or a crash before the tick's own final `db.commit()`) —
  an orphaned history item with no matching source message. `_process_item`/
  `_process_inbound_message` now return the newly-recorded message instead of letting
  `NotificationGateway.record_inbound_reply` publish inline; `process_staged_events` collects
  them into `pending_reply_events` and only calls the new `NotificationGateway
  .publish_reply_received(msg)` for each one after its own commit has actually succeeded. See
  `notifications/CHANGELOG.md` for the gateway-side half of this fix. Regression:
  `tests/modules/whatsapp_kapso/test_inbound_reply_durable_publish.py`.

- fix(GitHub #109, DF-108): `whatsapp_integration_health` called `get_readiness` with
  `organization_id=None` unconditionally — a stale comment claimed this was safe because
  "organization_quota only affects the operational rollup, already folded into
  operational_detail," but passing `None` makes `readiness.py` skip the quota provider
  entirely (`NOT_APPLICABLE`), not merely report it unavailable. The unified B24 health
  dashboard could report `"ok"` for a clinic whose organization had fully exhausted its
  centrally-managed WhatsApp allowance, while the dedicated `/whatsapp_kapso/readiness`
  endpoint (which does resolve the real organization) correctly reported the blocker — the
  exact cross-view contradiction B24 exists to prevent. Now resolves the clinic's real
  `organization_id` via one indexed lookup before calling `get_readiness`.

- fix(CUR-07, financial architecture program F4): `KapsoAdapter.send()` now formats every
  money-shaped template parameter before it reaches `client.build_named_components` (a bare
  `str(v)` substitution, with no Jinja filter chain to catch an unformatted number the way
  email templates already do via their `money(currency, locale)` filter). Two conventions
  across the template registry: "merged" (`total` — symbol+amount in one placeholder, via the
  new `format_currency`) and "bare" (`amount`, paired with a separate `{{currency}}`
  placeholder, e.g. `payment_recorded` — via the new `format_currency_amount`, still
  currency-precision-correct but with no symbol, since the template already renders the code
  separately). Currency resolves from an explicit `currency` context key if present, else the
  clinic's own `effective_clinic_currency`. Tests:
  `test_template_send_formats_merged_money_parameter` /
  `..._formats_bare_amount_parameter_without_symbol` (both confirmed to fail against the prior
  bare `str(v)` substitution).

- feat: **Platform administration foundation, Stages 2–5** — organization-level WhatsApp
  quota administration, built on Stage 1's RBAC authorization (same day). Stage 2 (the
  `platform` role-scope/RBAC foundation itself) lives entirely in `app/core/auth/` — see
  ADR 0051, not this changelog. In this module: Stage 3 adds `WhatsappOrganizationQuota`
  (`wak_0010`, one row per organization, lazily created) and `OrganizationWhatsappQuotaGuard`
  (row-locked, mirrors `copilot.service.ClinicBudgetGuard`) plus a clinic-facing `GET
  /whatsapp_kapso/quota`. Stage 4 adds platform-admin endpoints (`GET/PUT
  /platform/quota/default`, `GET/PUT /platform/quota/organizations[/{id}]`, `GET
  /platform/usage`, each audit-logged) and `RealOrganizationQuotaProvider`, registered from
  `on_activate()` into `readiness.organization_quota_provider_registry` — closes the seam
  Phase 2 left inert, so the `organization_quota` readiness dimension now reports real
  state instead of `not_applicable`. Stage 5 is a verification pass that found and fixed a
  stale `KAPSO_TABLES` set in `__init__.py` (missing two tables added by later migrations)
  used by the round-trip uninstall test. 35 new tests. See module `CLAUDE.md`'s "Platform
  administration foundation (Stages 2–5)" section for the full write-up.

- feat: **Platform administration foundation, Stage 1** — per-clinic webhook secret
  isolation. `_on_phone_number_created` now generates a fresh random secret per clinic
  at registration time instead of reusing the single shared `KAPSO_WEBHOOK_SECRET` for
  every centrally-managed clinic's message webhook; `resolve_credentials` prefers a
  centrally-managed row's own stored secret, with a backward-compatible fallback.
  New `webhook_id` column (`wak_0009`, needed by Kapso's rotation endpoint) plus
  `rotate_centrally_managed_webhook_secret`/`list_clinics_needing_webhook_secret_rotation`.
  A re-lock-and-recheck guard (mirroring `_reconcile_completed_without_webhook`) closes a
  new concurrency hazard the fix itself could have introduced. 13 new tests. The sibling
  platform-RBAC and organization-quota work this stage's own authorization also covers
  lives in `app/core/auth/` (ADR 0051) — not in this module.

- feat: **WhatsApp "fully managed" mandate, Phase 7** — doctor-facing connection
  experience. New clinic-safe `GET /whatsapp_kapso/connection` contract (never a raw
  provider identifier/credential) backed by `readiness.derive_doctor_facing_status`, a
  pure function mapping existing Phase 2/3/6 evidence to a 9-value status enum that never
  tells a clinic to fix an internal/provider problem (payment, templates, transport,
  dead letters, account restriction all map to `limited`/`temporarily_unavailable`).
  Completely rewritten `KapsoSettingsPage.vue` — no raw inputs, a guided connect flow
  (coexistence vs. dedicated), a disconnect confirmation modal, and links to the existing
  notification-settings page instead of duplicating it. New "request assisted setup" flow
  (`POST /assisted-onboarding-request`) durably records a request for an operator to
  action per the existing assisted-onboarding checklist — nothing automated. New
  `verified_business_name` capture (confirmed available in Kapso's phone-number-listing
  schema) plus a fix for a real, independently-discovered bug in the dropped-webhook
  recovery path (it read the wrong field — `name`, a label — into `display_phone_number`).
  19 new backend tests, 5 new frontend tests. See module `CLAUDE.md` for the full write-up.

- feat: **WhatsApp "fully managed" mandate, Phase 6** — monitoring. Closes the
  dead-lettered-event visibility gap flagged (not built) during Phases 1/2: new
  `KapsoService.count_dead_lettered_events` (tenant-scoped counts of
  `WhatsappKapsoInboundEvent`/`WhatsappKapsoPlatformEvent` rows that exhausted
  `max_attempts`), a new non-gating `event_processing_health` readiness dimension, and a
  merge into `integration_health`'s existing free-form `counts` dict (an otherwise-`ok`
  clinic with a dead-lettered event now reports `degraded`). Detection/visibility only —
  no new retry logic (the existing pollers/Phase 3 reconciliation already own recovery)
  and no alerting/escalation (platform RBAC territory, not touched). 10 new tests
  (`test_monitoring_phase6.py`). See module `CLAUDE.md` for the full write-up.

- feat: **WhatsApp "fully managed" mandate, Phase 5** — approval-driven activation +
  scheduled approval reconciliation. New `KapsoService
  .sync_and_activate_registry_templates` (scheduled every 30min): re-syncs every clinic
  with at least one registry-managed template from Meta, then mirrors each one's current
  status into `NotificationTemplate` via the existing `map_template` write path — the
  exact, pre-existing field (`provider_template_status == "approved"`) that
  `notifications/gateway.py`'s own channel-resolution check already gates WhatsApp
  sending on. Works in both directions automatically: newly-approved activates, a later
  revocation deactivates, with zero new gateway code.

  **Real pre-existing bug found and fixed**: `map_template` compared
  `WhatsappKapsoTemplate.language` (always a Meta code like `en_US`) directly against its
  own `locale` parameter (always our internal 2-letter code, confirmed against the
  frontend and against `gateway.py`'s own lookup). French/Arabic/Spanish happen to be
  string-identical in both systems, masking this entirely — only English differs, so
  every English template mapping silently wrote `status='pending'` regardless of its
  real approval status. `POST /templates/map` had zero tests before this. Fixed by
  translating through Phase 4's own `LOCALE_TO_META_LANGUAGE` table, with a fallback to
  the locale unchanged for anything outside the three Meta languages confirmed this
  engagement — no risk to an already-coincidentally-correct manual mapping.

  10 new tests (`test_template_activation.py`), including 3 dedicated to the
  `map_template` fix (English, Spanish regression guard, and the real HTTP endpoint).

- feat: **WhatsApp "fully managed" mandate, Phase 4** — authoritative multilingual
  template provisioning. New `template_registry.py`: one versioned
  `NotificationTemplateSpec` per applicable notification type (all 14
  `PATIENT_NOTIFICATION_TYPES`; the 5 staff-only types correctly excluded), each in
  English/French/Arabic, classified `UTILITY` per Meta's category guidance. Confirmed
  directly against Kapso's own API reference before writing any code: template creation
  endpoint shape, the three Meta category values, and the exact language codes
  (`en_US`/`fr`/`ar`). New `KapsoService.provision_templates_for_clinic`: discovers-or-
  creates each (type, locale) pair against one clinic's own WABA — adopts an existing
  exact content/category match without resubmitting, flags a same-name-different-content
  conflict without ever overwriting it, resumable after a partial/interrupted run, and
  duplicate-submission-safe under real concurrency (two genuine concurrent sessions
  tested, not simulated). Extends the existing `WhatsappKapsoTemplate` cache (not a new
  table) with `provider_template_id`/`rejection_reason`/`registry_notification_type`/
  `registry_version` (`wak_0007`) — integrates with Phase 2's readiness mechanism by
  construction, since both read/write the same table. `qa_appointment_test` (the one real
  live-approved production template) is preserved untouched, proven by a dedicated test.
  New `KapsoAdapter._template_context`: filters a template send's context down to exactly
  the registry's declared parameters before building the Kapso payload — both a PII-
  minimization requirement (never send a medication name for `prescription_issued`, never
  send a list-shaped field Meta's NAMED format can't represent anyway) and a real
  correctness fix found while building this (every context key was previously forwarded
  as a named parameter regardless of what the approved template actually declared, risking
  Meta's own parameter-validation rejecting a send with an undeclared extra). Automatic
  provisioning after onboarding is real and wired (`auto_provision_newly_connected`, a
  15-minute sweep, same shape as `reconcile_pending_onboarding`) but gated by
  `WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES` (`config.py`, default `False`) — explicitly
  "do not submit live templates yet." Automatic approval-driven activation and scheduled
  approval reconciliation are deliberately left for Phase 5, not duplicated here. 25 new
  tests (`test_template_provisioning.py`).

- feat: **WhatsApp "fully managed" mandate, Phase 3** — onboarding lifecycle. Audited
  Kapso's actual multi-tenant setup-link API against current documentation: it supports
  exactly two connection types (`dedicated`, `coexistence`) — no "migration" type exists.
  `onboard_clinic`/`POST /onboard` now accepts a validated `connection_type` (defaults to
  `dedicated`, unchanged behavior for existing callers), enabling the real,
  previously-unexposed `coexistence` path for clinics with an existing WhatsApp Business
  App number. New setup-link expiry tracking (`setup_link_id`/`setup_link_expires_at`,
  `wak_0006`) feeds a new scheduled reconciliation job
  (`reconcile_pending_onboarding`, every 15min) that catches a session whose link
  expired/failed without ever reporting back via webhook — Kapso's own documented
  reconciliation pattern. Confirmed a true WABA-preserving migration from another BSP is
  explicitly single-tenant/provider-initiated per Kapso's own docs and incompatible with
  this multi-tenant architecture — not implemented, documented instead (module `CLAUDE.md`).
  Also confirmed, straight from Kapso's own docs, that setup-link completion never confirms
  billing attachment — independently validating Phase 2's `funding_configuration: unknown`
  design decision. Fixed a latent bug found while building this:
  `connection_status` was only ever set to `'pending'` on a customer's *first* onboarding
  attempt, so a retry after an earlier link expired never left its stale terminal state.
  17 new tests (`test_onboarding_lifecycle_phase3.py`). Live second-customer onboarding is
  reported as blocked by Kapso Free-plan capacity (one production number, already
  occupied) — not attempted, not worked around.

  **Final-acceptance pass, same day**: the dropped-webhook recovery previously deferred as
  unsafe is now implemented. Investigated Kapso's `GET /whatsapp/phone_numbers` API
  reference directly: its `id`/`phone_number_id` fields are explicitly documented as "Meta
  phone number ID" — the real identifier webhooks/messaging use — confirmed distinct from
  `internal_id`/a setup link's `provisioned_phone_number.id`, which are never treated as
  interchangeable with it. New `client.list_phone_numbers(api_key, customer_id=...)`
  (server-side `customer_id` filter — Kapso's own ownership check) feeds
  `_reconcile_completed_without_webhook`, which recovers through
  `_on_phone_number_created` itself (the same authoritative path a real webhook drives,
  collision guard included), re-locked and rechecked immediately before applying so a real
  webhook winning the race is detected and skipped. A customer with more than one reported
  number (anomalous under this architecture) is logged, never auto-resolved. Added the
  mandatory assisted-onboarding checklist for an existing number
  (`docs/checklists/whatsapp-existing-number-assisted-onboarding.md`) and a dedicated
  regression test locking in that every setup link unconditionally requests
  `meta_billing_mode="partner_managed"`, regardless of `connection_type`, with no
  customer-managed fallback path anywhere in the code. 8 more tests (22 total in
  `test_onboarding_lifecycle_phase3.py`): recovered-success, number-not-yet-visible,
  duplicated-tick idempotency, the real out-of-order race, multiple-numbers anomaly,
  cross-tenant collision, and the two centralized-funding regression cases.

- feat: **WhatsApp "fully managed" mandate, Phase 2** — authoritative connection-readiness
  mechanism (`readiness.py`, `GET /readiness`). Eleven evidence-backed dimensions
  (`connection`, `ownership`, `webhook_registration`, `outbound_evidence`,
  `inbound_evidence`, `payment_eligibility`, `templates`, `provider_availability`,
  `funding_configuration`, `display_name`, `organization_quota`) plus an `operational`
  rollup — never inferred from a connected number, a registered webhook, a positive
  balance, or an HTTP 200 alone. `integration_health.py`'s `whatsapp_integration_health`
  now delegates to this mechanism instead of its own, separately-computed judgment (was:
  `is_active`/`is_verified`/raw failure counts — could disagree with this endpoint for the
  same clinic; now there is exactly one place this decision is made). Incorporates the
  2026-12-09 live-provider evidence directly: direct Meta payment-method lookup is never
  used as a signal (confirmed unreliable live); Meta error code `131042` is the one
  confirmed funding/eligibility signal, applied with most-recent-evidence-wins so a later
  success supersedes it, mirroring the live rejected→succeeded sequence exactly.
  `funding_configuration`/`display_name` stay `unknown` by construction — no invented
  Kapso API calls. New pluggable `organization_quota_provider_registry` (mirrors
  `notifications.channels.registry.ChannelRegistry`'s shape) is the clean integration
  contract for `whatsapp-platform-admin`'s own quota work — defaults to `not_applicable`,
  no quota logic lives in this module. See the module `CLAUDE.md`'s "Connection readiness"
  section for the full design.

  **Real gap found and fixed as a direct consequence of building this**:
  `KapsoService.upsert_settings` never set `connection_status`, despite
  `WhatsappKapsoSettings`'s own docstring documenting that a self-managed clinic "goes
  straight from unconfigured to connected" on a valid `PUT /settings` — every self-managed
  row sat at `'unconfigured'` forever. Fixed at the source; `wak_0005` backfills
  pre-existing rows. 20 new tests (`tests/modules/whatsapp_kapso/test_readiness.py`)
  covering every invariant above plus the backfill fix; full module suite (139 tests) +
  `test_integration_health.py` + both structural guards pass with zero regressions.

  **Phase 2 final-acceptance audit, same day**: four further genuine defects found and
  fixed — status-aware evidence ordering (`_ts`, so a message's stale `sent_at` can never
  outrank its real, later failure time); a real pre-existing non-regression bug in
  `NotificationGateway.record_delivery_status` itself (its `failed` branch could silently
  regress an already-`delivered`/`read` message — fixed in `notifications`, see that
  module's own CHANGELOG); per-dimension evidence-freshness windows
  (`EVIDENCE_FRESHNESS_DAYS`) replacing one shared 7-day constant; and redaction of raw
  provider error text / the raw Kapso customer id from `/readiness`'s own response. New
  composite index `notif_0014` keeps the mechanism's queries index-backed. 11 more tests
  added (31 total in `test_readiness.py`) + 4 in `test_notifications_gateway.py`. Full
  details in the module `CLAUDE.md`'s "Phase 2 final-acceptance audit" section.

- fix: **WhatsApp "fully managed" mandate, Phase 1** — `KAPSO_API_KEY`/
  `KAPSO_WEBHOOK_SECRET`/`KAPSO_WEBHOOK_BASE_URL` were completely absent
  from both `docker-compose.prod.yml` and `docker-compose.coolify.yml`'s
  backend `environment:` blocks, so central onboarding's automatic
  webhook registration (`_on_phone_number_created`) was structurally
  unreachable in production regardless of what an operator set in
  `.env`/Coolify. Now forwarded in both (optional `${VAR:-}` form — a
  missing key only disables central onboarding, self-managed clinics are
  unaffected), documented in `.env.example`/`.env.prod.example`, and
  guarded by `tests/test_whatsapp_kapso_compose_wiring.py` (same shape as
  `test_copilot_compose_wiring.py`). Added a single-point
  `KAPSO_WEBHOOK_BASE_URL` validator in `app/config.py` (must be empty or
  a real `https://` URL, trailing slash stripped) so every call site that
  builds a webhook URL from it can trust the value without its own
  re-validation (`tests/test_kapso_webhook_base_url_config.py`). Also
  added the `logger.info` call `stage_platform_event`'s duplicate-delivery
  branch was missing — its own docstring already claimed duplicates are
  "logged precisely," but nothing was actually logged there.

  Conflict check against `whatsapp-platform-admin`'s design doc
  (`docs/superpowers/specs/2026-12-08-platform-admin-whatsapp-quota-design.md`,
  read-only): their planned §8.2 fix (per-clinic random message-webhook
  secrets, replacing the shared `KAPSO_WEBHOOK_SECRET` for that one call)
  explicitly keeps `KAPSO_WEBHOOK_SECRET` as the correct central value for
  `/platform-webhook` signature verification either way. This change only
  gets that (and `KAPSO_API_KEY`/`KAPSO_WEBHOOK_BASE_URL`) to actually
  reach the container — a prerequisite underneath their fix, not a
  competing implementation of it. Per-clinic webhook secret isolation
  itself is untouched here, still exclusively theirs to build.

  **Phase 1 status**: Implementation — COMPLETE. Automated verification —
  PASSED (114 whatsapp_kapso + structural-guard tests, 48 config/compose
  tests, lint/format clean). Production infrastructure verification —
  PENDING (no Caddy/production stack running in this environment; real
  public-internet webhook delivery to a deployed instance has not been
  observed). Full phase closure — PENDING LIVE VERIFICATION. A successful
  Meta/Kapso-side message send (the 2026-12-09 live evidence) does NOT by
  itself prove this backend's webhook endpoint correctly receives or
  processes anything — that is a distinct, still-unverified claim.
- fix: UInput form-row consumers across this module now carry `class="w-full"`, closing the UInput width defect family (Stage A of the core-system-stabilization roadmap — same root cause as the already-fixed USelect/USelectMenu bug; see root `CLAUDE.md`'s "Form input/dropdown width convention" and master ledger §Q.41/§Q.46).

- fix: `KapsoSettingsPage.vue`'s notification-type/template-mapping/test-template `USelect`s (inside a 3-col grid) were missing `class="w-full"` — dropdown-width defect family, see root `CLAUDE.md`.

- feat: B24 unified cross-channel integration health view —
  `get_integration_health` owns the `whatsapp` entry
  (`WhatsappKapsoSettings` configured/verified + message counts via
  `notifications.NotificationService`, already a `depends`).
- feat: B34's four new patient-facing notification types
  (`prescription_issued`, `payment_recorded`, `credit_note_issued`,
  `treatment_completed`) added to the template-mapping settings page's
  type list, so a clinic can map an approved Meta template to each —
  en/ar/fr labels, other locales pending translation (same mechanism as
  the host's `useNotificationSettings.ts` list).

- fix: `wak_0002` (its `whatsapp_contact_identities.patient_id` FK into
  `patients`) now declares `depends_on = ("pat_0003",)` — same pattern as
  `telephony`'s `tel_0001`. Caught by this repo's own
  `test_migration_depends_on.py`, which had been red on CI since this
  migration landed; nothing orders the two branches without it.

- **Cutover**: `router.webhook()` no longer calls the legacy synchronous
  interpreter (`_process_event`). The staged-event processor
  (`whatsapp_kapso_process_staged_events`, every 10s) is now the sole
  authoritative business-processing path — the webhook durably stages
  and acks only; ack latency no longer depends on business-processing
  correctness or speed. `_process_event` is retained (unused in the live
  path) as the exact, tested rollback artifact — see the module
  CLAUDE.md's Rollback section for what restoring it does and does not
  cover.
- fix: permanently-failed (retries-exhausted) `whatsapp_kapso_inbound_events`
  rows had no retention policy at all — only `status='done'` rows were
  ever redacted, so a dead-lettered row's patient-shaped `raw_body` was
  retained forever. A second, independent, longer policy
  (`WHATSAPP_KAPSO_FAILED_EVENT_RETENTION_DAYS`, default 90) now redacts
  those too, past that window — `error_message` is left untouched (it's
  the diagnostic signal the row exists to preserve), and a row still
  eligible for retry is never affected regardless of age.
- fix: `NotificationGateway.record_delivery_status` had no protection
  against publishing `NOTIFICATION_DELIVERED` more than once for the
  same real transition — two concurrent callers applying the identical
  status (the legacy synchronous path and the processor racing on one
  webhook, which happens for real during the pre-cutover dual-write
  period) could each publish once. Fixed with `SELECT ... FOR UPDATE` +
  a before/after status comparison, so only the caller that actually
  caused the transition publishes. No current subscriber to that event
  existed to observe the duplicate, but the guarantee itself needed to
  be true independent of that.
- fix (two rounds): the webhook's `120/minute` rate limit was originally
  keyed by source IP (slowapi's default), and every clinic's Kapso
  deliveries arrive from Kapso's own shared egress — so ALL clinics on
  an instance shared ONE budget for this one route, and a correctly-
  signed, legitimate delivery could get a 429 (before signature
  verification, before staging) purely because of another clinic's
  unrelated volume. Round 1's fix (a *per-clinic* 120/minute HTTP-layer
  check) was itself still wrong against the durable-inbox architecture:
  a clinic's own legitimate volume could still 429 it (admission control
  must never refuse an authenticated delivery — only throughput may be
  bounded, and that belongs to the async layer), and the check ran
  before signature verification, so an attacker could spend a real
  clinic's quota using nothing but its non-secret `phone_number_id`.
  Round 2 removes the per-clinic HTTP-layer check entirely. Per-clinic
  throughput now lives only in the staged-event processor's existing
  `per_clinic_limit` fairness cap (`KapsoService.process_staged_events`)
  — a flooding clinic's backlog grows and drains fairly over time, never
  rejected at the door. What remains at the webhook is a single,
  generic, non-clinic-specific IP floor (1000/minute) before the body is
  even read — pure abuse/flood protection, never a stand-in for
  per-clinic throughput control.
- fix: a permanently malformed item inside a batch envelope no longer
  risks losing its good siblings' data once the staged event exhausts
  `max_attempts` and stops being retried. Each inner item now runs in its
  own sibling `SAVEPOINT` (previously all items in one row shared a
  single row-level savepoint, so one item's rollback undid every sibling
  processed earlier in that same attempt — repeated across every retry,
  meaning a never-fixable item could keep its good siblings from ever
  being durably recorded). Also: an envelope that fails to parse as JSON
  at all now fails the row permanently on the first attempt instead of
  wasting `max_attempts` retries re-discovering the same unparseable
  bytes.
- feat: configurable retention for `whatsapp_kapso_inbound_events` raw
  payloads (`WHATSAPP_KAPSO_INBOUND_RETENTION_DAYS`, default 30, `0`
  disables) — a new daily scheduled job
  (`whatsapp_kapso_purge_inbound_events`,
  `KapsoService.purge_processed_inbound_events`) redacts `raw_body`/
  `headers` on `status='done'` rows past that age. Redacts, never
  deletes: the row (status/timestamps/attempts/clinic_id/error_message)
  stays as an audit trail indefinitely. Never touches a
  pending/processing/failed row regardless of age. No schema change.
- feat: durable inbound webhook staging (`whatsapp_kapso_inbound_events`,
  migration `wak_0002`) plus a scheduler job
  (`whatsapp_kapso_process_staged_events`, every 10s) that drains it with
  per-row isolation, mirroring `notifications.dispatch_outbox`. **Additive
  only** — the webhook's existing synchronous processing is unchanged and
  still the authoritative path; cutover to the new path is a separate,
  not-yet-authorized change. A bug in interpretation logic can no longer
  cost an accepted event or risk tripping Kapso's webhook auto-pause
  (≥40 deliveries/≥10 failures/≥85% failure rate within 15 minutes).
- feat: batch-envelope expansion (`{batch: true, data: [...]}`) and
  Business-Scoped User ID (BSUID) identity resolution
  (`whatsapp_contact_identities`, migration `wak_0002`) for phone-optional
  inbound payloads — per Kapso's documented guidance, a missing phone
  number is never a reason to drop or reject the message. Identities are
  never auto-merged into an existing patient from an unverified
  identifier alone.
- fix: P1 — a batch POST's single request-level `X-Idempotency-Key` header
  was being used as the per-item dedup key, silently collapsing distinct
  messages that shared one batch delivery into one. Per-item dedup
  resolution (`KapsoService._resolve_idempotency_key`) no longer considers
  that header at all; it is envelope-scoped, not per-item. The one
  authoritative resolver (`message.id`, falling back to a deterministic
  per-item content hash scoped by clinic) is now called identically by
  both the legacy synchronous webhook path and the new staged-event
  processor, so the two paths can never disagree on a message's identity.
  `NotificationGateway.record_inbound_reply` gained a `dedup_key` param,
  decoupled from `provider_message_id`, backward-compatible with existing
  callers that only pass the latter. Delivery-status transitions
  (delivered/read/failed) are unaffected — they key on `wamid` through
  `record_delivery_status`'s own idempotent state machine, not this
  resolver, so distinct transitions for the same message are still
  preserved rather than collapsed.
- fix: a concurrent duplicate inbound delivery racing the dedup pre-check
  now resolves as a duplicate (caught `IntegrityError` on the unique
  `dedup_key` index) instead of surfacing as an unhandled 500.
- feat: outbound 429s from Kapso now carry `Retry-After` through to the
  notifications gateway's backoff (`AdapterResult.retry_after_seconds`,
  shared across all channel adapters) — overrides the next retry time when
  present, otherwise falls through to the existing exponential schedule
  unchanged.

- fix: `POST /templates/map` types `notification_type` as the
  notifications `NotificationType`, so a template mapped to a type that is
  never sent answers 422 instead of being stored unused. The settings
  page's type list is kept equal to it by a backend test.

- feat(i18n): Hindi (`hi`) locale for the module's frontend layer.
- chore(#557): slot/settings permission gates now reference PERMISSIONS constants (no behavior change).

- feat(i18n): Telugu (`te`) locale for the module's frontend layer.
- fix: getting-started rule links to `/settings/integrations/whatsapp-kapso` (was a 404).

- fix(#326): the connect-WhatsApp onboarding rule carries `permission: 'whatsapp_kapso.settings.read'`.

- fix(#126): de/it/pl locale parity with en (onboarding + message-type labels).

- feat(#334): Hungarian (hu) locale for the module's frontend layer.

- feat(i18n): Arabic (ar) locale for the module's frontend layer.

- fix(#101): the module's frontend adopts the useApi error contract — 400/409/422 failures the UI used to swallow now toast the backend's message; calls whose surrounding code already presents the error pass `errorToast: false` (single toast), and hand-built error reads use the shared `errorMessage`/`errorDetail` helpers.

- feat(#287): NOTIFICATION_TYPES gains invoice_sent/budget_reminder/recall_reminder (i18n labels); new getting-started rule warns when the clinic prefers WhatsApp but Kapso isn't connected.


- feat(#131): German (de) locale for the module's frontend layer.

- feat(#144, #132): Polish (pl) and Italian (it) locales for the module's frontend layer.
- fix(#91): `KapsoAdapter` is registered in the channel registry from `on_activate()` — on every boot the module is installed — instead of at import time, so an uninstalled module no longer serves WhatsApp (and no longer queries `whatsapp_kapso_settings` once its tables are gone).
- i18n: add Tamil locale (`ta.json`) with full UI coverage.

- style(lint): first ESLint pass over this module's frontend layer —
  module layers were outside the linter's base path until now, so
  CI had never checked them. Mostly auto-fixed formatting; see the
  PR for the handful of manual fixes.

- fix(ui): surface the API error instead of a generic toast in the settings page (save, sync, map, test).
  `catch {}` discarded the server's message, so any failure read as
  "Error" with no way to tell what went wrong. Now via
  `errorMessage()` / `errorDetail()`.

- i18n: add Portuguese locale (`pt.json`) with full UI coverage.

- i18n: add French locale (`fr.json`) with full UI coverage.

- feat: initial release. WhatsApp delivery for the notifications gateway via
  Kapso (Meta Cloud API). Community, installable/removable (issue #63).
- `KapsoAdapter` (template + free-form session sends) registered into the
  notifications channel registry at import time; unregistered on uninstall.
- Public signed `/webhook` (HMAC-SHA256 per clinic, resolved by
  `phone_number_id`): inbound → `record_inbound_reply`, status →
  `record_delivery_status`. Idempotent on the Kapso message id.
- Per-clinic credentials (`WhatsappKapsoSettings`) + template cache
  (`WhatsappKapsoTemplate`); secrets Fernet-encrypted. Alembic branch
  `wak_0001`.
- Template auto-sync from Kapso + type→template mapping written into
  `notification_templates` via the gateway's public seam.
- Frontend connect/settings layer (credentials, webhook URL, template sync +
  mapping, test send). i18n ES/EN.
