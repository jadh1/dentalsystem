# Email Settings Frontend Completion (SUB-G) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Surface backend email capability that already exists but has no UI — delivery history, manual-review resolution, template management — inside the existing Settings → Communications screen, with no new settings page.

**Architecture:** All additions are new sections/modals inside `backend/app/modules/notifications/frontend/pages/settings/notifications.vue`, backed by new methods on the existing `useNotificationSettings()` composable. No new Pinia store, no new route, no duplicate configuration surface. Three sections in this plan depend on backend work this plan does not own (SUB-A's Resend fields, SUB-B's verification endpoints, and — newly identified below — a template-preview endpoint that belongs to SUB-F, not here); those tasks are written against the interface each upstream plan is expected to expose and are explicitly blocked until that lands.

**Tech Stack:** Nuxt 4 / Vue 3, Nuxt UI components, `useApi()` composable, `useI18n()` (`t()`, Spanish-primary with en/fr/ar locale files), Playwright for e2e (`frontend/tests/e2e/*.spec.ts`, `_fixtures.ts` pattern — this module has no component-level `*.spec.ts`/`*.test.ts` today, so e2e is the only existing test tier to extend).

**Spec:** Email Integration Plan §5 (Required frontend changes) and §8 of the original audit — both produced in this conversation, not checked into the repo. This plan is `SUB-G` of that program.

## Global Constraints

- No new settings page or parallel configuration system — everything lands inside the existing `/settings/notifications` screen (reachable via `/settings/communications`).
- Mandatory identity-level emails (password reset today; account email verification once SUB-B ships) must never be exposed as a disable toggle anywhere added by this plan.
- Never render a decrypted SMTP password or a raw provider API key in any UI this plan adds — `SmtpSettingsResponse`/`SmtpSettingsUpdate` already enforce this server-side (`has_password: bool` only); do not introduce a client-side path that bypasses it.
- UI copy goes through `t()` / i18n keys only, Spanish primary with en/fr/ar maintained — never hardcode new copy in the template or script.
- No push, deploy, release tag, or production activation. No commit without separate explicit authorization beyond this plan's approval.
- Every new component/action must degrade safely when its backend dependency (SUB-A, SUB-B, or the new SUB-F preview endpoint) hasn't shipped yet — hide the control, not crash the page, when the underlying field/endpoint is absent.

## Review Focus

- A clinic admin viewing `/settings/notifications` before any of SUB-A/SUB-B/SUB-F lands must see the page render exactly as it does today — no broken section, no console error, no empty-but-visible "Resend quota" card with nothing in it.
- The "retry" action must only ever appear for rows whose `status === 'needs_manual_review'` — not for ordinary `failed` rows (the backend has no retry endpoint for those; see Task 2's scope note). Showing a retry button that calls the wrong endpoint, or that 404s, is the most likely reviewer-missed bug here.
- The delivery-history list must never display another clinic's rows — it already can't (the endpoint is clinic-scoped), but the frontend test must assert this by checking the request never carries a cross-clinic parameter, not just that the UI "looks right" for one clinic.
- Template customize/restore-default must never let an admin edit or delete a *system* template (`is_system: true`) — the backend already 403s this (`router.py:140-144`); the UI must disable the edit/delete controls for system rows rather than relying on the 403 to appear as an unhandled toast.
- Resend quota/usage and domain-verification displays must clearly label numbers as "as last reported by Resend" (timestamped) rather than implying real-time accuracy, since SUB-A's design explicitly distinguishes provider-reported usage from locally-estimated usage — a UI that blurs this distinction would misrepresent SUB-A's own design.

---

### Task 1: Delivery history & failed-send list

**Files:**
- Modify: `backend/app/modules/notifications/frontend/composables/useNotificationSettings.ts`
- Modify: `backend/app/modules/notifications/frontend/pages/settings/notifications.vue`
- Create: `backend/app/modules/notifications/frontend/components/DeliveryHistoryTable.vue`
- Test: `frontend/tests/e2e/notification-delivery-history.spec.ts`

**Interfaces:**
- Consumes: `GET /api/v1/notifications/logs` (existing, `router.py:356`) — query params `page`, `page_size`, `patient_id?`, `status?`, `template_key?`; returns `PaginatedApiResponse<EmailLogResponse>` where `EmailLogResponse` has `id, clinic_id, channel, to_address, patient_id, template_key, subject, status, attempts, provider, provider_message_id, error_message, resolved_by_user_id, resolved_at, resolution_action, created_at, sent_at, delivered_at` (`schemas.py:200-220`). Frontend type `EmailLogResponse` does not yet exist in `frontend/app/types/index.ts` — add it there matching this exact shape (the file already has sibling types `EmailTemplate`, `SmtpSettings` at lines 1114, 1253 to pattern-match against).
- Produces: `fetchLogs(filters)` and `logs`/`logsTotal`/`isLogsLoading` state on `useNotificationSettings()`, for Task 2 to reuse.

- [ ] **Step 1: Add `EmailLogResponse` interface to `frontend/app/types/index.ts`**, fields exactly as listed above, placed near the existing `EmailTemplate`/`SmtpSettings` interfaces.

- [ ] **Step 2: Write the failing e2e test** in `frontend/tests/e2e/notification-delivery-history.spec.ts`, following `invite-link.spec.ts`'s structure (`import { test, expect } from './_fixtures'`, `test.use({ role: 'admin' })`): navigate to `/settings/notifications`, assert a "Delivery history" section is visible, assert it renders at least one row for a known seeded notification (use the demo clinic's existing seeded data, or trigger one via the existing test-email action from the current page first), assert the row shows `status`, `template_key`, and a formatted timestamp.

- [ ] **Step 3: Run it to verify it fails** — `cd frontend && npx playwright test notification-delivery-history --project=chromium` (or this project's existing `./scripts/e2e.sh` invocation pattern, confirm the exact command from `docs/technical/` or `package.json` scripts before running). Expected: FAIL, section not found.

- [ ] **Step 4: Add `fetchLogs(filters?: { page?: number; status?: string; template_key?: string; patient_id?: string }): Promise<void>` to `useNotificationSettings.ts`**, following the exact pattern of `fetchSettings`/`fetchSmtpSettings` (new `useState` for `logs: EmailLogResponse[]`, `logsTotal: number`, `isLogsLoading: boolean`; `api.get<PaginatedApiResponse<EmailLogResponse>>('/api/v1/notifications/logs', { query: filters, errorToast: false })`; same try/catch/toast-on-error shape as the existing fetchers). Export the new state and function from the composable's return block.

- [ ] **Step 5: Add a "Delivery history" `UCard` section to `notifications.vue`**, below the existing SMTP Configuration card, rendering `<DeliveryHistoryTable />`. Call `fetchLogs()` alongside the existing `fetchSettings()`/`fetchSmtpSettings()` in `onMounted`.

- [ ] **Step 6: Implement `DeliveryHistoryTable.vue`** using Nuxt UI's `UTable` (pattern-match any existing `UTable` usage elsewhere in the app, e.g. a patients or budget list page, for column/pagination conventions) with columns: recipient (`to_address`, masked the same way `console.py:_mask_address` masks it server-side if this component ever needs to display it to a non-admin — confirm this page is admin-only via the existing `isAdmin` redirect, in which case full `to_address` display is acceptable), template (`template_key`), status (as a colored `UBadge` — queued/sending neutral, sent/delivered success, failed/needs_manual_review danger, skipped neutral), attempts, created/sent timestamps. Filter controls: status dropdown, template dropdown. Pagination wired to `page`/`page_size`.

- [ ] **Step 7: Run the test to verify it passes.** Expected: PASS.

- [ ] **Step 8: Commit** (local only — do not push):
```bash
git add frontend/app/types/index.ts backend/app/modules/notifications/frontend/composables/useNotificationSettings.ts backend/app/modules/notifications/frontend/pages/settings/notifications.vue backend/app/modules/notifications/frontend/components/DeliveryHistoryTable.vue frontend/tests/e2e/notification-delivery-history.spec.ts
git commit -m "feat(notifications): add delivery history view to Settings > Communications"
```

---

### Task 2: Manual-review resolution UI (the only "retry" the backend actually supports)

**Scope correction, established by reading the backend before writing this task:** the audit's "view failed emails, retry eligible failed emails" aspiration maps to exactly one backend capability — `POST /logs/{message_id}/resolve` (`router.py:388`), which only accepts `action: "confirmed_sent" | "confirmed_not_sent_requeued"` and only operates meaningfully on rows with `status == "needs_manual_review"` (per its own docstring: resolves bug A2's ambiguous-send state, "never an automatic resend, never a channel switch"). There is **no backend endpoint to retry an ordinary `failed` row** that has exhausted the gateway's own backoff (`gateway.py`'s retry lives entirely inside the scheduler, with no manual override exposed via the API). Building that is new backend scope, not a frontend gap — **flagged here, not built in this plan.** The coordinator should decide whether it belongs to SUB-C (as an extension of "no admin alert on repeated failure") or is accepted as intentionally manual-escalation-only.

**Files:**
- Modify: `backend/app/modules/notifications/frontend/composables/useNotificationSettings.ts`
- Modify: `backend/app/modules/notifications/frontend/components/DeliveryHistoryTable.vue`
- Test: extend `frontend/tests/e2e/notification-delivery-history.spec.ts`

**Interfaces:**
- Consumes: `POST /api/v1/notifications/logs/{message_id}/resolve` (`router.py:388`), body `ResolveManualReviewRequest { action: "confirmed_sent" | "confirmed_not_sent_requeued" }`, returns `ApiResponse<EmailLogResponse>`.
- Consumes (from Task 1): `logs` state, `fetchLogs()`.
- Produces: `resolveManualReview(messageId: string, action: 'confirmed_sent' | 'confirmed_not_sent_requeued'): Promise<boolean>` on the composable.

- [ ] **Step 1: Write the failing e2e test** (extend Task 1's file): seed or produce a `needs_manual_review` row (check whether an existing backend test fixture/script can force this state deterministically — e.g. `test_notifications_gateway.py`'s stuck-sending recovery test — reuse that mechanism via a test-only API call or direct DB seed if the e2e harness supports it; if no such seam exists, note this explicitly as a test-setup gap for the reviewer rather than inventing an insecure backdoor). Assert a "Resolve" action appears only on that row, not on `sent`/`failed` rows. Click it, choose "confirmed_not_sent_requeued", assert the row's status updates and a success toast appears.

- [ ] **Step 2: Run it to verify it fails.**

- [ ] **Step 3: Add `resolveManualReview` to `useNotificationSettings.ts`**, same try/catch/toast shape as `testSmtpConnection`, calling `fetchLogs()` again on success to refresh the row.

- [ ] **Step 4: Add the conditional "Resolve" action to `DeliveryHistoryTable.vue`** — a small `UDropdownMenu` or two `UButton`s, rendered only `v-if="row.status === 'needs_manual_review'"`, offering the two literal actions with their exact backend labels surfaced as human copy ("Confirm it was sent" / "Mark as not sent — requeue").

- [ ] **Step 5: Run the test to verify it passes.**

- [ ] **Step 6: Commit.**

---

### Task 3: Template management — list, customize, restore default

**Scope correction:** "restore defaults" already exists server-side as a side effect of `DELETE /templates/{template_id}` on a clinic's own override (`router.py:161`'s docstring: "Deleting a custom template will cause the system template to be used instead") — this task wires that, it does not add a new backend action. "Preview," however, has **no backend endpoint at all** — covered separately in Task 4, not here, and that task is blocked on SUB-F.

**Files:**
- Create: `backend/app/modules/notifications/frontend/components/TemplateManager.vue`
- Modify: `backend/app/modules/notifications/frontend/composables/useNotificationSettings.ts`
- Modify: `backend/app/modules/notifications/frontend/pages/settings/notifications.vue`
- Test: `frontend/tests/e2e/notification-template-manager.spec.ts`

**Interfaces:**
- Consumes: `GET /templates`, `POST /templates`, `PUT /templates/{id}`, `DELETE /templates/{id}` (`router.py:54-174`), using the existing frontend types `EmailTemplate`/`EmailTemplateCreate`/`EmailTemplateUpdate` (`frontend/app/types/index.ts:1114-1151` — already defined, currently unused by any component; verify their fields still match `EmailTemplateBase`/`EmailTemplateCreate`/`EmailTemplateUpdate` in `schemas.py:16-45` before reusing, and correct them in place if drifted rather than adding a second set).
- Produces: `fetchTemplates()`, `saveTemplate()`, `deleteTemplate()` (= "restore default" when called on a clinic override) on the composable.

- [ ] **Step 1: Verify the existing frontend `EmailTemplate*` types against the current backend schema** (`schemas.py:16-45`) and fix any drift (e.g. missing `channel` or `provider_template_name` fields) before writing new code against them.

- [ ] **Step 2: Write the failing e2e test**: navigate to the new "Templates" section, assert the list renders both system and clinic-custom rows (`is_system` badge), assert the edit/delete controls are disabled for `is_system: true` rows, create a clinic override for one key+locale, assert it now shows as "Customized," delete it, assert it reverts to showing as the system default again.

- [ ] **Step 3: Run it to verify it fails.**

- [ ] **Step 4: Add `fetchTemplates`, `saveTemplate` (create-or-update by presence of `id`), `deleteTemplate`** to the composable, same try/catch/toast pattern as existing methods, clinic-scoped automatically via `useApi()`'s existing clinic-context injection (no manual `clinic_id` param — confirm this matches how every other call in this composable already works before deviating).

- [ ] **Step 5: Implement `TemplateManager.vue`** — a list (template_key × locale) with a "Customize" action opening an edit form (subject, body_html as a plain `UTextarea` for now — a rich/HTML editor is explicitly out of scope for this task, plain textarea is sufficient since the underlying field is already raw HTML) and a "Restore default" action on any clinic-owned row, calling `deleteTemplate`. Disable Customize/Restore for `is_system: true` rows (grayed buttons, not hidden — so an admin understands why).

- [ ] **Step 6: Run the test to verify it passes.**

- [ ] **Step 7: Commit.**

---

### Task 4: Template preview — blocked on a new backend endpoint (coordinate with SUB-F, do not build the backend half here)

**This task cannot be completed by SUB-G alone.** No backend endpoint renders a template with sample data today — `EmailService._render_template` (`core/email/service.py`) is private to the backend process and requires a Jinja2 environment this frontend plan has no access to. Implementing preview correctly (same locale fallback chain, same `base.html` wrapper, same autoescaping) client-side would silently diverge from what is actually sent — not acceptable. **Action for the coordinator:** add a `GET /templates/{id}/preview?locale=` (or equivalent) endpoint, returning rendered `{subject, body_html, body_text}` using representative sample context, to SUB-F's plan (SUB-F already owns the template system). This task is written against that expected contract so SUB-G can proceed the moment it exists, without redesigning the UI.

**Files:**
- Modify: `backend/app/modules/notifications/frontend/components/TemplateManager.vue`
- Modify: `backend/app/modules/notifications/frontend/composables/useNotificationSettings.ts`
- Test: extend `frontend/tests/e2e/notification-template-manager.spec.ts`

**Interfaces:**
- Consumes (expected from SUB-F, confirm exact shape once that plan/implementation lands before writing code): `GET /api/v1/notifications/templates/{id}/preview?locale={locale}` → `{ subject: string; body_html: string; body_text: string | null }`.
- Produces: `previewTemplate(id: string, locale: string): Promise<{subject, body_html, body_text} | null>`.

- [ ] **Step 0 (blocking check): confirm the SUB-F preview endpoint exists and matches the expected contract above.** If it does not yet exist, stop this task here and leave it `pending` — do not stub a fake client-side renderer as a substitute.
- [ ] **Step 1: Write the failing e2e test** — open a template's preview, assert the rendered HTML appears inside a sandboxed `<iframe>` (never inject raw `body_html` directly into the surrounding page DOM — even though the backend's own Jinja2 environment autoescapes template *variables*, the template HTML itself is trusted-but-still-third-party-editable content once clinic customization (Task 3) exists, and an `<iframe srcdoc="...">` keeps any customized template's CSS/markup from leaking into or being affected by the settings page's own styles).
- [ ] **Step 2: Run it to verify it fails.**
- [ ] **Step 3: Add `previewTemplate` to the composable** calling the confirmed endpoint.
- [ ] **Step 4: Add a "Preview" button to `TemplateManager.vue`** opening a `UModal` containing `<iframe :srcdoc="previewHtml" sandbox="" class="w-full h-96 border rounded">`.
- [ ] **Step 5: Run the test to verify it passes.**
- [ ] **Step 6: Commit.**

---

### Task 5: Reply-to field — blocked on SUB-A/SUB-F's `clinic_smtp_settings.reply_to_email` column

**Files:**
- Modify: `backend/app/modules/notifications/frontend/pages/settings/notifications.vue` (the SMTP modal)
- Modify: `frontend/app/types/index.ts` (`SmtpSettings`, `SmtpSettingsUpdate`)
- Test: extend an existing SMTP-settings e2e spec, or add `frontend/tests/e2e/notification-smtp-reply-to.spec.ts`

**Interfaces:**
- Consumes (expected from the migration described in the Email Integration Plan §6): `SmtpSettingsResponse.reply_to_email: string | null`, `SmtpSettingsUpdate.reply_to_email: string | null`.

- [ ] **Step 0 (blocking check): confirm the backend migration and schema fields exist** (`backend/app/modules/notifications/schemas.py` `SmtpSettingsResponse`/`SmtpSettingsUpdate` gaining `reply_to_email`). If not yet landed, leave this task `pending`.
- [ ] **Step 1: Write the failing e2e test**: open the SMTP modal, fill a reply-to address alongside from-email, save, reopen, assert it persisted.
- [ ] **Step 2: Run it to verify it fails.**
- [ ] **Step 3: Add `reply_to_email` to the frontend `SmtpSettings`/`SmtpSettingsUpdate` interfaces**, and a `UFormField` in the SMTP modal's "From" grid (`notifications.vue:814-830` area) alongside `from_name`.
- [ ] **Step 4: Wire it into `smtpForm`'s watch/save logic** (`notifications.vue:116-130`, `228-250`) the same way `from_name` already is.
- [ ] **Step 5: Run the test to verify it passes.**
- [ ] **Step 6: Commit.**

---

### Task 6: Resend domain-verification status & quota/usage display — blocked on SUB-A

**Files:**
- Modify: `backend/app/modules/notifications/frontend/pages/settings/notifications.vue`
- Modify: `backend/app/modules/notifications/frontend/composables/useNotificationSettings.ts`
- Create: `backend/app/modules/notifications/frontend/components/ResendStatusCard.vue`
- Test: `frontend/tests/e2e/notification-resend-status.spec.ts`

**Interfaces:**
- Consumes (expected from SUB-A's plan — confirm exact shape against SUB-A's actual `Interfaces: Produces` block once written, do not guess field names independently): an endpoint reporting `{domain_verified: bool, domain_name: string | null, monthly_quota_used: number | null, monthly_quota_limit: number | null, quota_as_of: string}` or equivalent. Render this card **only when the active provider is Resend** (`SmtpSettingsResponse.provider` or an equivalent global-provider indicator — confirm which field SUB-A actually uses to expose "is Resend currently the effective provider" before wiring visibility).

- [ ] **Step 0 (blocking check): confirm SUB-A's status/quota endpoint and exact field names.** Leave `pending` until confirmed.
- [ ] **Step 1: Write the failing e2e test**: with Resend active (test fixture/mock), assert the card shows domain verification state and a quota bar/number labeled with its "as of" timestamp; with SMTP/console active, assert the card does not render at all.
- [ ] **Step 2: Run it to verify it fails.**
- [ ] **Step 3: Add the fetch method to the composable and the `ResendStatusCard.vue` component**, following the existing SMTP status-indicator pattern (`smtpStatusColor`/`smtpStatusText` computed properties in `notifications.vue:253-269`) for visual consistency — color dot + label + badge, not a new visual language.
- [ ] **Step 4: Run the test to verify it passes.**
- [ ] **Step 5: Commit.**

---

### Task 7: Account email-verification status & resend action — blocked on SUB-B

**Files:**
- Create: `frontend/app/components/account/EmailVerificationStatus.vue` (host-app level, not the notifications module layer — this is identity-level, shown on the user's own account/profile settings, not the clinic-wide Communications screen; confirm the correct existing account-settings page to attach it to before creating a new one)
- Modify: `frontend/app/composables/useAuth.ts` (or wherever account-level state already lives — confirm, do not assume)
- Test: `frontend/tests/e2e/account-email-verification.spec.ts`

**Interfaces:**
- Consumes (expected from SUB-B's plan — confirm exact endpoint paths/shapes once written): verification status on the current user object, a "resend verification email" POST endpoint, rate-limited.

- [ ] **Step 0 (blocking check): confirm SUB-B's exact endpoints exist.** Leave `pending` until confirmed. Note explicitly: this UI is account-level (every user, every clinic), not a Communications-screen toggle — do not place it in `notifications.vue` by default; re-confirm the right host page with the coordinator if unclear.
- [ ] **Step 1: Write the failing e2e test**: an unverified account sees a persistent, dismissible-but-reappearing-on-reload banner with a "resend" action; after SUB-B's token flow is exercised (reuse whatever test harness SUB-B's own plan establishes for verification, don't duplicate it), the banner disappears.
- [ ] **Step 2: Run it to verify it fails.**
- [ ] **Step 3: Implement the status banner + resend button**, disabling the resend button client-side for a short cooldown window matching SUB-B's server-side rate limit (read the exact limit from SUB-B's plan, don't invent a number).
- [ ] **Step 4: Run the test to verify it passes.**
- [ ] **Step 5: Commit.**

---

### Task 8: Documentation — update the existing screen docs (CLAUDE.md checklist compliance)

Per root `CLAUDE.md`'s "Touched a screen's behaviour or visuals" rule, every prior task in this plan touches `/settings/notifications`, which already has a documented screen file marked as a stub.

**Files:**
- Modify: `docs/user-manual/en/notifications/screens/settings_notifications.md`
- Modify: `docs/user-manual/es/notifications/screens/settings_notifications.md`

- [ ] **Step 1: Rewrite both files** to describe the screen as it now actually behaves after Tasks 1-3 (and 4-7 if landed by the time this task runs — otherwise note them as "not yet available"), replacing the "Scaffolded stub" placeholder. List only the `related_endpoints` actually consumed by this screen (remove any that were listed before but still have no frontend consumer, unless this plan added that consumer).
- [ ] **Step 2: Bump `last_verified_commit`** in both files' frontmatter to the commit created in this plan's final task.
- [ ] **Step 3: Commit.**

## Self-Review Notes (performed while writing this plan)

- **Spec coverage**: every frontend item named in the Email Integration Plan §5/§8 has a task above, or an explicit blocking note explaining why it can't be built yet (Tasks 4, 5, 6, 7). Nothing silently dropped.
- **Step scan**: Task 4/5/6/7 each open with an explicit "Step 0 blocking check" rather than assuming the upstream interface — this is deliberate, not a gap, since those subsystems' plans may not be finalized when this one executes.
- **Type consistency**: `EmailLogResponse` (Task 1) is reused verbatim by Task 2; `EmailTemplate*` (Task 3) reused verbatim by Task 4. No renamed fields across tasks.
- **Review Focus**: see above — five items, each tied to a specific task.
- **Proportion**: 8 tasks for 8 distinct, independently shippable UI additions against one existing page — not padded.

## Open Finding for the Coordinator

Task 2 surfaced a real backend gap not previously named in the original nine-subsystem list: **there is no manual-retry endpoint for an ordinary exhausted-backoff `failed` row**, only for `needs_manual_review` rows. Recommend either (a) accepting this as intentional (failed-after-retries requires investigating *why* before resending, which is arguably correct design) and documenting it as such, or (b) adding a small backend task to SUB-C. Not resolved by this plan — flagged for the coordinator's decision.
