# Changelog — budget module

## Unreleased

- test(CI repair #203/#204/#384, 2026-12-23): `dropdown-width.spec.ts`'s gender-select and
  discount-type-select tests (patient demographics modal; `BudgetItemModal.vue`'s discount-type
  `USelectMenu`) asserted width stability by comparing an absolute pixel measurement taken
  before vs. after picking a value. Real CI run 51303848123 showed this still genuinely failing
  on the discount-type case (3.59px diff) even after an earlier `toBeHidden` wait fix, proving
  that fix insufficient — not a flaky/animation-timing false positive. Root cause: comparing
  two absolute-width snapshots across time is the wrong contract; the real invariant this spec
  exists to protect (see the "Form input/dropdown width convention" entry in the top-level
  CLAUDE.md) is "the trigger fills its own form-row," which the file's own `expectFillsOwnRow`
  helper already asserts correctly for every other consumer in the same spec. Rewrote both
  tests to assert `expectFillsOwnRow` before and after the pick instead of comparing raw widths
  — immune to the real ~3.6px measurement variance while remaining fully sensitive to an actual
  width regression (a trigger that stops filling its row). Deliberately ruled out a grid-reflow
  hypothesis first via live instrumentation (gridWidth/triggerWidth stable at 472px/228px before
  and after a sibling field mounts) before concluding the fix was in the assertion, not the
  component.

- fix(GitHub #382): `send_budget` no longer marks a budget `"sent"` when an explicit
  email/WhatsApp attempt never actually queued anything. Before this fix, a skipped
  electronic send (no viable channel, `do_not_contact`, a rate limit, missing contact) still
  wrote `status="sent"` + both history entries, which also permanently blocked retrying —
  `"sent"` has no transition back to itself, so a follow-up attempt on any channel 400'd with
  "Cannot send budget from status 'sent'" even though nothing had ever reached the patient.
  The status flip, both history entries and the `budget.sent` publish now share one
  `db.begin_nested()` savepoint in `send_budget` itself (not relying on the *caller's* session
  lifecycle — `get_db` rolls back on an uncaught exception in production, but a handler should
  not depend on that): notifications' transactional `on_budget_sent` now raises instead of
  silently absorbing a skip, which rolls the savepoint back, undoing the status mutation and
  history along with it. `BudgetWorkflowError` surfaces an actionable reason (e.g.
  `no_viable_channel`, `do_not_contact`) instead of a generic failure. See
  `notifications/CHANGELOG.md` for the corresponding handler-side fix, including the
  `_skip()` channel-mislabeling fix this same ticket reported ("It was labeled email, the
  clinic preference, despite the explicit WhatsApp selection"). Tests:
  `tests/test_budget.py::test_send_budget_accepts_whatsapp_method` (updated — the old
  assertion that a skipped WhatsApp send legitimately returns 200/"sent" was the bug, not the
  spec), `::test_send_budget_whatsapp_skip_leaves_budget_retryable_by_email` (proves the
  ticket's required retry sequence: failing WhatsApp twice, then a successful email send),
  `::test_send_budget_do_not_contact_blocks_send_and_stays_retryable`.
- fix(GitHub #64): `BudgetPDFService._html_to_pdf` silently returned raw HTML bytes on a
  WeasyPrint `ImportError` while `GET /budgets/{id}/pdf` (and `/pdf/signed`) still served
  `media_type="application/pdf"`. Now delegates to the shared `app.core.pdf_render.render_pdf`,
  which raises instead — see `documents/CHANGELOG.md`'s entry for the full write-up (same fix,
  six services).

- feat(GitHub #50, DF-49 · B10): treatment bundles can be added to a draft budget as one
  grouped unit — `POST /budgets/{id}/bundle-items` creates one ordinary `BudgetItem` per
  bundle member (reusing `BudgetItemService.create_item`'s existing snapshot logic
  unmodified, inside a `db.begin_nested()` savepoint mirroring `treatment_plan`'s
  `add_items_bulk`), tagged with a shared `bundle_instance_id` plus informational
  `bundle_id`/`bundle_name_snapshot` (migration `bud_0009_bundle_tags.py`; new columns are
  display-grouping/provenance only — never read by discount or invoicing math). The bundle's
  implied discount (`members_subtotal_now - bundle_price`, from each member's *current*
  catalog price) is distributed across the new sibling lines via `pricing
  .allocate_bundle_discount` (net/ex-tax, deliberately not the same formula as
  `allocate_global_discount`'s gross absolute branch — see that function's own docstring),
  factored into `BudgetService._distribute_bundle_discount` so the same math also backs the
  `treatment_plan.bundle_added` event handler. `duplicate_budget` copies the 3 tag columns
  verbatim. New tests: `test_budget_bundles.py` (5) + `test_budget_bundle_pricing.py` (6, pure
  discount-math unit tests including the hand-computed "1.00 discount across three can lose a
  cent" conservation case).
- feat(GitHub #50, DF-49 · B10, frontend): "Add bundle" entry point in the budget editor
  (`budgets/[id].vue`, next to the existing "Add treatment" button, gated identically on
  `canEdit`/`budget.write`/no linked plan) — `BudgetAddBundleModal.vue` lists the clinic's
  active bundles (`useCatalogBundles`, already auto-imported cross-layer), previews members +
  live savings, and calls a new `useBudgets().addBundle()` against the existing
  `POST /budgets/{id}/bundle-items` endpoint. E2E coverage:
  `tests/e2e/budget-treatment-plan-add-bundle.spec.ts`.

- feat(GitHub #50, DF-49 · B10, continued): new `_on_bundle_added_to_plan` handler for
  `treatment_plan.bundle_added` distributes a plan-added bundle's discount across the budget
  lines the existing `treatment_added` mirror already created, matching them by `treatment_id`
  rather than threading bundle tags through that generic per-item event/handler. No-ops under
  the same guard as `_on_treatment_added_to_plan` (no linked budget yet). 3 new end-to-end
  tests (`test_treatment_plan_bundle_budget_sync.py`): the worked discount example mirrored
  across modules, the no-linked-budget no-op, and an ADR-0019 transactional-rollback proof
  (a forced handler failure leaves zero items on either side of the plan↔budget boundary).

- fix(GitHub #177): `BudgetItemService.update_item` unconditionally recalculated a line's
  tax under today's taxation flag on *any* field change, including `display_order` alone —
  reordering a line after an organization tax switch silently changed its stored total with no
  price input changed. Now skips recalculation entirely unless the payload actually touches a
  price-affecting field (`unit_price`, `quantity`, `discount_type`, `discount_value`,
  `vat_type_id`). Same fix, same shape, as billing's identical `InvoiceItemService.update_item`
  gap. Test: `tests/test_taxation_enforcement.py::test_reordering_a_budget_item_after_a_tax_
  switch_does_not_reprice_it`.

- fix(GitHub #26, DF-25/AUD-090): `send_budget_reminders`' automated 7d/14d cron gated
  eligibility on a rolling 5-day cooldown against a single `last_reminder_sent_at` timestamp,
  with no record of which milestone had actually been delivered. A budget reminded on day 7
  became eligible again on day 13 (5 days later) and received a second, duplicate 7-day
  reminder instead of the intended 14-day one — which then only fired late, on day 19+. New
  columns `Budget.reminder_7d_sent_at` / `reminder_14d_sent_at` (migration `bud_0008`) are set
  exactly once, the moment each milestone is delivered, and replace the rolling-cooldown check
  entirely: the cron's eligibility query now filters on `reminder_14d_sent_at IS NULL` (nothing
  left to deliver once the terminal milestone fires), and per-row milestone resolution checks
  the specific column before sending. `last_reminder_sent_at` is kept, unchanged, as a
  display-only "last reminder sent" timestamp (still read by `treatment_plan`'s UI). New test
  (`test_budget_reminder_milestone_tracking.py`) walks the exact day sequence from the
  acceptance criteria (7, 13, 14, 19), each under two genuinely concurrent cron ticks, and is
  confirmed to fail against the old rolling-cooldown logic (a duplicate 7-day reminder fires on
  day 13) and pass with the fix (exactly one reminder per milestone, nothing on days 13/19).

- fix(GitHub #20, DF-19 · F2-A): `BudgetService._recalculate_totals` (run whenever a budget's
  items change — add/remove a line, edit a discount) re-fetched the organization's *current*
  `taxation_enabled` flag and applied it uniformly to every line when rebuilding the header
  totals, instead of using each line's own already-frozen effective rate. A line priced while
  taxation was enabled, followed by the flag flipping off and a second line being added,
  silently lost its own 21.00 tax from the budget's `total_tax`/`total` — while the line's own
  stored `line_tax` stayed correctly frozen, so the header and the line actively disagreed.
  `pricing.EffectiveRateView` already exists for exactly this (`schemas.py`/`pdf.py`/
  `workflow.py` already use it) — `_recalculate_totals` was the one call site that still
  re-derived the rate live instead of using it. New test
  `test_header_recalculation_does_not_retax_an_already_priced_line` in
  `tests/test_taxation_enforcement.py` — confirmed to fail against the reverted fix. Full
  regression (`test_taxation_enforcement.py` + `test_budget.py` +
  `test_plan_budget_lifecycle.py` + `tests/modules/billing/test_invoice_from_budget.py`): 75
  passed.

- fix(GitHub #9, DF-08 · FIN-14 follow-up): `BudgetItem.vat_rate` widened from `Numeric(5, 3)`
  to `Numeric(6, 3)` (migration `bud_0007_vat_rate_widen.py`), matching catalog's `VatType.rate`
  widening — see catalog's CHANGELOG/CLAUDE.md for why `(5, 3)` couldn't hold exactly 100.

- feat(FIN-10, financial architecture program F5): `BudgetItem` gains `vat_exempt_reason`
  (nullable, migration `bud_0006`) — the chosen `VatType.legal_note` (e.g. the Spanish dental
  exemption "art. 20.Uno.5º LIVA"), snapshotted at the same moment as the existing `vat_rate`,
  never re-derived live from the catalog later. `BudgetItemService.create_item` populates it
  from the catalog item's own VAT type; `duplicate_budget` copies it across like every other
  frozen field. `InvoiceItem.vat_exempt_reason` already existed but had no structural source
  feeding it for a from-budget invoice line before this — billing's `create_from_budget` now
  copies this field across (see billing's own CHANGELOG). Tests:
  `tests/modules/billing/test_vat_exemption_snapshot.py` (4 tests, confirmed 3 to genuinely
  fail against a revert of the snapshot/auto-fill logic).

- feat: financial architecture program F2 §10 — `taxation_enabled`
  (`OrganizationFinancialSettings`) is now enforced at calculation
  time in `create_item`/`update_item`/`_recalculate_totals`
  (`pricing._effective_vat_rate`): when disabled, `line_tax` is
  overridden to 0 but `vat_rate`/`vat_type_id` are never mutated, so
  re-enabling taxation reproduces the original charge on any *new*
  line without touching history. Display/post-hoc consumers (PDF, API
  response global-discount shares, `budget.accepted` event snapshot,
  from-budget invoicing, credit-note reversal) derive "was this line
  actually taxed" from its own already-computed fields via the new
  `pricing.effective_rate_from_line_tax`/`EffectiveRateView`, so they
  stay correct even if the org's flag changes after the fact. Tests:
  `tests/test_taxation_enforcement.py`.
- fix: FIN-14 follow-up — `BudgetItem.vat_rate` was still `Float`
  (missed by the original FIN-14 audit, which only covered
  `VatType.rate`/`InvoiceItem.vat_rate`); same silent
  binary-floating-point drift risk on a tax-relevant figure. Now
  `Numeric(5, 3)` (`bud_0004_vat_rate_numeric.py`).
- fix: UInput form-row consumers across this module now carry `class="w-full"`, closing the UInput width defect family (Stage A of the core-system-stabilization roadmap — same root cause as the already-fixed USelect/USelectMenu bug; see root `CLAUDE.md`'s "Form input/dropdown width convention" and master ledger §Q.41/§Q.46).

- fix: `budgets/[id].vue`'s edit-mode discount-type select (a 4th recurrence of the Discount Type dropdown-width bug) and the signature-relationship select were both missing `class="w-full"` — see root `CLAUDE.md`'s "Form dropdown width convention".

- feat: render `clinic.logo` in the PDF header (Phase 7 "Logo-in-PDF"),
  via the new shared `app.core.pdf_branding.logo_html` helper.

- fix: Email Integration Program, SUB-C — `accept_public_budget` and
  `reject_public_budget` were missing the `valid_until` expiry check
  the sibling detail endpoint (`get_public_budget`) already has, so a
  patient who loaded the page just before expiry could still legally
  bind (or reject) a lapsed quote. Both now mirror the detail
  endpoint's check exactly. 2 new tests in `test_public_route_scoping.py`.
- fix: B16 (Phase 1 reconciliation, Phase 3) — `expire_budgets`'s and
  `send_budget_reminders`'s due-row queries now take `FOR UPDATE SKIP
  LOCKED`, closing the multi-replica race where two scheduler
  instances ticking at once could both expire (or both queue a
  reminder for) the same budget. `B16-dep.clinic_local_confirm`
  reconfirmed both jobs already used clinic-local day boundaries
  (`clinic_today_for`/`clinic_today`), not a raw server date — pinned
  with a dedicated test, not just re-stated. `B16-dep.crash_recovery`/
  `external_ambiguity` closed by a different, simpler answer than a
  stale-claim sweep: both jobs do their status flip + history + event
  publish inside one transaction per clinic, committed once — a crash
  mid-tick rolls back everything, so there is no persisted
  intermediate state to recover from, and (for the reminder job
  specifically) the real SMTP send happens on a later, separate,
  already-protected `dispatch_outbox` tick, never inside this job
  itself. All pinned with real tests in
  `tests/test_budget_scheduler_coordination.py`, including a
  concurrency test that fails without the fix (verified by reverting
  it) and a forced-crash-mid-tick test.

- fix(#828): "Download PDF" and the signed PDF download saved the file as `….pdf_` on Windows. The filename regex kept the closing quote of `filename="….pdf"`, and the browser replaced the `"` with `_`.

- fix(#779): the public link's expiry (`meta`, detail, `verify_public_access`), the resend draft's `valid_from` and the number's year now use the clinic's day (`clinic_today_for`). They read the server's UTC day, so from 18:00 in a UTC-6 clinic a quote on its last valid day already answered "expired".

- fix(#774): send, accept (staff, in-clinic and the public link), reject, cancel and renegotiate now lock the budget row and re-read its status before checking the transition. Two accepts at the same moment both passed the check on the unlocked copy: two signatures on one budget and `budget.accepted` published twice. The second request now waits and gets the normal "cannot … from status" answer.

- fix(#770): two budgets created at the same moment in one clinic answered 500 (`uq_budget_clinic_number_version`). `BudgetNumberService.generate_number` was `max()+1` with no lock; it now takes a per-clinic transaction advisory lock first, so allocations serialise until commit.

- fix(#759): only an unlinked draft quote can be deleted now; anything
  else answers 409. Deleting a sent or accepted plan quote hid it while
  the plan kept pointing at it, locked by a quote nobody could open, and
  re-confirming the plan relinked the deleted row. The re-confirm lookup
  in `create_from_plan_snapshot` now skips deleted rows, so plans already
  in that state recover. The list shows the delete button on drafts only.

- fix(#743): removing a draft budget's global discount, expiry date or
  notes did not remove them -- the save answered 200 and the discount
  stayed applied. The edit form sent cleared fields as `undefined`
  (dropped from the JSON), and `update_budget` skipped every `None`
  anyway. The form now sends `null`, and `update_budget` stores an
  explicit `null` on the nullable header columns
  (`_CLEARABLE_BUDGET_FIELDS`, mirroring the lines'
  `_CLEARABLE_ITEM_FIELDS`). An omitted key is still left untouched.

- fix(#723): the paginated list query now ends its `order_by` on the primary key. Rows that tied on the sort column (same date, name or timestamp) were cut from different orderings on each page, so some appeared twice and others on no page.

- fix: date-only fields (`YYYY-MM-DD`) are parsed as local midnight
  (`parseDateOnly`, host `utils/wallClock.ts`) instead of `new Date(s)`, which
  is UTC midnight and rendered every such date one day early in zones behind
  UTC — all of the Americas.
- fix(#718): "today" is the clinic's calendar date, not the server's (UTC):
  the `expired` list filter, the expiry check, `valid_from` on plan-generated
  and duplicated quotes, and the reminder cron's milestone dates (now
  computed per clinic).
- fix(#705): the quote PDF footer printed `00:00` on every document —
  `date.today().strftime("%d/%m/%Y %H:%M")`, the same line #204 fixed in
  `billing/pdf.py` — and the signed-quote audit line rendered
  `BudgetSignature.signed_at` (a `timestamptz`, so UTC) directly, so a
  patient who signed at 01:15 in Madrid read "23:15" next to their
  signature. Both, plus the quote date, now go through
  `ZoneInfo(clinic.timezone)` like billing does.
- fix(#701): `SignatureCreate.signed_by_email` is capped at the column
  length (`VARCHAR(255)`) instead of 500-ing on the INSERT.
- fix(#699): the budgets list could not label a pre-selected professional
  filter — `professionalResolver` read `GET /api/v1/auth/users/{id}`,
  which does not exist (the users router has PUT/DELETE for an id, and
  GET only as a list). It now resolves the name from
  `GET /api/v1/auth/professionals`, the endpoint the same page already
  reads under the same permission.
- fix: the `budget.get_budget` agent tool failed on every budget that has
  a line item. It read `BudgetItem.description`, a column that does not
  exist — the line's name lives on its catalog item — so the copilot got
  `ok=False` with a raw `AttributeError` string instead of the quote. The
  existing tool test used an empty draft budget, which is the one case
  that never reaches the serialisation branch. Now resolved through the
  shared `catalog_name()` helper, like the PDF does, and the test carries
  a real line.

- fix: resending a terminal budget twice returned 500. `clone_to_new_draft`
  took the new version from the row it was cloning (`version + 1`) while
  `BudgetService.duplicate_budget` took it from `max(version)`, so the
  second resend landed on a version that already existed and hit
  `uq_budget_clinic_number_version` — with the INSERT statement in the
  response body. The same thing happened on a single resend of an older
  terminal version once a newer one existed. Both paths now share
  `BudgetService.next_version`, and the resend route maps a losing
  concurrent insert to 409 instead of 500. Found by a generated-request
  sweep of the write surface.

- feat(#657): owns the `budget` GDPR erasure coverage scope
  (`get_erasure_contributors()`). Signed quotes are retained so the
  signature stays bound to its document hash (Art. 17(3)(e)). The only
  patient contact copied here is `BudgetSignature.signed_by_email`, so a
  phone- or identity-only erasure now reports `not_applicable` instead of
  the blanket `retained` `gdpr` used to hardcode.

- fix: `PUT /budgets/{id}` now returns the linked `treatment_plan`, like
  `GET`. The detail page replaces its budget with the PUT response, so after
  editing a plan-linked quote it dropped the "lines are managed by the plan"
  notice and showed add/remove controls until a reload.
- feat(i18n): Hindi (`hi`) locale: Hindi quote PDF labels.
- fix(security): `assigned_professional_id` is now validated as a
  professional member of the budget's clinic, on create and on update.
  It was a bare FK to `users`, so a caller could name any user id: an
  unknown one failed as a `ForeignKeyViolation` (a 500 for a bad
  request) and one belonging to **another clinic** was stored and then
  rendered back with that user's name. The check mirrors
  `treatment_plan._validate_professional_in_clinic`, whose docstring
  already names the threat; `agenda` does the same inline. The create
  route also gained the `ValueError` → 400 mapping the update route
  already had.
- fix: the PUT response carried the new `assigned_professional_id` with a
  stale `assigned_professional` object (null, or the previously assigned
  doctor), because the post-update reload hit the identity map with the
  relationship already loaded. The relationship is expired when the FK
  changes.

- fix(#539): `GET /public/budgets/{token}/meta` no longer discloses
  patient identity or budget contents before the knowledge factor; it
  answers with routing state plus the clinic fields the page needs
  (name, contacts, locale, currency), and the welcome greeting is the
  generic title. The old clinic-scoped patient-name lookup is gone
  with the removed query.
- chore(#557): slot/settings permission gates now reference PERMISSIONS constants (no behavior change).

- fix(#531): the verify permanent lockout stays budget-wide on purpose
  (10 retained failures lock the token), and the staff `unlock-public`
  recovery path is now documented in ADR 0006; unlocking also drops
  the failed-attempt rows so the recovery is not one-shot, and writes
  a `BudgetHistory` entry for the unlock itself.
- fix(#538): `BUDGET_PUBLIC_SECRET_KEY` is hard-required in production
  (missing, blank, short, or whitespace-padded values refuse to boot;
  dev-only fallback otherwise).
- feat(#540): public accept/reject decisions are logged to
  `BudgetAccessLog` with `success=True` (so they do not count towards
  the lockout), like the signed-PDF download.
- feat(i18n): Telugu (`te`) quote PDF labels.
- feat(#509): the quote PDF for `pt-BR` reuses the `pt` labels.

- fix(#522): the "today" and "in N days" markers on the budget list, and the
  `valid_from` default on the new-budget form, read the UTC day instead of
  the local one. Now use `toISODate`.

- fix(#485): the quote PDF renders its own labels in all ten host
  locales instead of falling back to English (or Spanish for `es`);
  Arabic mirrors the document (`dir="rtl"`) and table headers use
  logical alignment so they stay above their own column.

- feat(#232): sidebar entry grouped under the Financials header (`nav.section` "financials").
- fix(#441): `GET /budgets/{id}/pdf`, `/pdf/signed` and `/pdf/preview` accept every UI locale instead of `es|en` only — a de/hu/fr/pt/pl/it/ta/ar UI got a 422 on "Download PDF". Labels fall back to English; amounts and dates use the locale's separators. The locale list now lives in `app/core/pdf_locales.py`, shared with billing.

- fix: the discount-type selects (item modal and global discount in the budget detail page) crashed on open — reka-ui rejects `''` as an item value (`A <ComboboxItem /> must have a value prop that is not an empty string`), which left the modal half-unmounted (`Cannot read properties of null (reading 'parentNode')`). The 'no discount' option now uses `null`.

- feat(i18n): the frontend layer's directional spacing, borders, text alignment and inset positioning now resolve against the document direction (physical→logical CSS utilities, Arabic RTL support).

- fix(#101): the module's frontend adopts the useApi error contract — 400/409/422 failures the UI used to swallow now toast the backend's message; calls whose surrounding code already presents the error pass `errorToast: false` (single toast), and hand-built error reads use the shared `errorMessage`/`errorDetail` helpers.

- feat(#287): `send_method` accepts `whatsapp` (router/workflow/tools; legacy `send_email` kept); the send modal offers a button per configured manual channel; the public-link wa.me button is secondary ('Open in WhatsApp'); the reminder cron's clinics query no longer references the never-created `clinics.deleted_at` column (it raised on every tick).

- fix(#101): a failed signature fetch no longer renders as 'not signed' — fetchSignature only nulls on a real 404 and the card shows an error state with Retry.

- feat(#207): the in-clinic accept/reject signature modal prefills "Signed by" with the patient's name and email while the relation is *patient*; changing the relation clears it.

- fix(#203): the back link on budget detail/new rendered the raw key `actions.back` when arriving from the patient page — the key never existed in any locale; use `common.back` ("Volver").

- fix(#181): `_recalculate_totals` prorates the global discount per line (`pricing.allocate_global_discount`) and charges VAT on the discounted base, so the quote's `total_discount`/`total_tax` match the invoice built from it (`total` unchanged). New `pricing.net_line_total` + `items[].net_line_total` on the detail response; quote detail, public page and PDF show the net price with the gross struck through and the global share labelled.
- fix(#176): adding/removing lines on a quote linked to a treatment plan is refused (409 `PlanOwnsLinesError`); lines are managed from the plan. The detail page hides the add/remove actions and points at the plan.
- feat(#177): new `budget.new.form` slot on `/budgets/new` (`ctx = { patient }`).
- refactor: `service.lookup_linked_plan` is the single raw-SQL plan reverse-lookup (was duplicated in `workflow.py` and the detail endpoint).
- fix(#184): type-check clean — item helpers on the detail page accept the readonly item view.
- feat(#184): `BudgetListResponse` exposes `plan_number_snapshot` so patient-side lists can show the plan link without importing treatment_plan.
- fix(#183): the three plan-sync handlers are transactional (ADR 0019); a failed mirror now fails the request instead of leaving the quote out of sync with the plan.
- fix(#183): `budget.superseded` is published before commit like every other event — the treatment_plan handler shares the session, so the FK to the new budget row resolves. Removes the documented "sole deviation from the publish-before-commit pattern".
- chore: drop `BudgetService.on_treatment_performed`, a no-op placeholder subscribed to `odontogram.treatment.performed`.
- feat(events): `budget.accepted` payload now carries `items[]` with a
  per-line ex-tax `net_amount` (line discount + prorated global
  discount) so `treatment_plan` can reprice sessions from the snapshot
  (issue #167). New `pricing.allocate_global_discount` /
  `net_line_amount` are the single proration formula; `BudgetDetailResponse`
  exposes `items[].global_discount_share` for the invoice wizard.

- fix(items): `PUT /budgets/{id}/items/{item_id}` now honours an explicit
  `null` on nullable fields (`discount_type`, `discount_value`,
  `tooth_number`, `surfaces`, `notes`) — clearing a line discount was
  silently ignored and totals stayed wrong. `null` on NOT NULL fields is
  still ignored.

- fix(workflow): plan ↔ budget lifecycle desync (issue #162).
  `cancel_budget` now publishes `budget.cancelled` (with `plan_id`) so a
  directly-cancelled quote reopens its pending plan instead of leaving it
  stranded; `POST /budgets/{id}/resend` now publishes `budget.superseded`
  (after commit — see gotcha in CLAUDE.md) so the plan's `budget_id`
  follows the new version, refreshes `plan_status_snapshot` from the live
  plan, and rejects non-terminal budgets with 400. The
  `create_from_plan_snapshot` idempotency check now treats rejected and
  expired budgets as terminal (not just cancelled), so re-confirming a
  reactivated plan produces a fresh quote.

- feat(ui): "Resend" button on the budget detail page — clones a
  rejected/expired/cancelled budget to a new draft version and navigates
  to it. Removed the orphan `RenegotiateBudgetModal.vue` (never imported).

- style(lint): first ESLint pass over this module's frontend layer —
  module layers were outside the linter's base path until now, so
  CI had never checked them. Mostly auto-fixed formatting; see the
  PR for the handful of manual fixes.

- fix(ui): surface the API error instead of a generic toast, across the
  detail page, the item modal, the new-budget page and the list (delete,
  PDF). `catch {}` discarded the server's message, so any failure read as
  "Error" with no way to tell what went wrong. Reported by users who saw
  *Error* on *Mark as sent* / *Send email* / *Accept quote* when the real
  cause was an empty budget or a patient without email. `downloadPDFAt`
  also stops throwing a hardcoded English string and reads the response
  body instead.

- refactor(scheduler): declare the budget cron jobs (`expire_budgets`,
  `send_budget_reminders`, `purge_budget_access_logs`) via
  `get_scheduled_jobs()` instead of being imported by name in
  `app/core/scheduler.py`.

- feat(agents): expose `tools.py` for the copilot agentic layer —
  `list_budgets`, `get_budget` (READ), `send_budget` (DESTRUCTIVE; emails
  the patient). Thin wrappers over `BudgetService`/`BudgetWorkflowService`;
  clinic-scoped; RBAC via existing `budget.read`/`budget.write`.

- feat(service): ``create_budget`` now accepts an optional pre-set
  ``budget_number`` in the ``data`` dict; absent/``None`` falls back
  to ``BudgetNumberService.generate_number`` as before. Used by the
  migration importer to preserve historic Gesdén ``Presu.NumPresu``
  values instead of renumbering decades-old presupuestos into the
  current year.
- refactor(useBudgets): dedup the ``toListItem`` builder (2 sites → 1 helper).
- refactor(types): drop the ``as unknown as Record<string, unknown>`` cast pattern (8 sites) now that ``useApi`` accepts ``object`` payloads.
- refactor(perms): migrate hardcoded ``can('budget.{write,admin}')`` strings on the budget list and detail pages to ``PERMISSIONS.budget.*``.
- perf(cron): ``expire_budgets`` and ``send_budget_reminders`` now
  process clinics concurrently behind an ``asyncio.Semaphore(5)``
  instead of serially. A slow clinic no longer delays the rest of
  the cycle, so a heavy multi-clinic install keeps hitting its
  scheduled windows.
- chore(events): all publishers in this module now ``await
  event_bus.publish(...)`` — bus is async-first as of core sprint 3.
- perf(budgets-list): switch to direct ``COUNT(Budget.id)`` over the
  shared filter set; the previous ``select_from(query.subquery())``
  pattern materialised joined patient/creator data just to count.
- perf(pdf): ``BudgetPDFService.generate_pdf`` is now ``async`` and
  offloads the WeasyPrint render to ``asyncio.to_thread`` so the
  event loop keeps serving other requests while a budget PDF
  renders. All call sites updated.
- docs(user-manual): reescribir pantallas con guía operativa (ES + EN).

### Added (lists redesign, 2026-05-14)

- `GET /api/v1/budget/budgets` accepts new params: `budget_ids[]`,
  `assigned_professional_id`, `valid_until_before`, `valid_until_after`,
  `sort=field:dir` (whitelist: `created_at`, `valid_until`, `total`,
  `status`, `budget_number`).
- New slots exposed on the /budgets list page: `budget.list.filter`
  (toolbar) and `budget.list.row.payments` (per-row cell). Payments
  module registers fillers for the "Cobro" multi-select chip and
  the collected/pending mini-progress bar — no cross-module imports.
- List page rewritten on `DataListLayout` + `FilterBar` +
  `useListQuery`. Card view <md, URL-synced filters, sort dropdown,
  filters for status, professional autocomplete, validity preset,
  date range, and payment status (cross-module via slot).

- Added per-module `CLAUDE.md` for AI-agent context (2026-04-27).

### Added (signed PDF, 2026-04-28)

- Signed-PDF generation: ``BudgetPDFService.generate_pdf`` now
  accepts an optional ``BudgetSignature``. When provided, the PDF
  embeds the captured PNG plus an audit footer (signed_by,
  signed_at, signature_method, document_hash).
- ``BudgetWorkflowService.accept_budget`` renders the signed PDF
  immediately after creating the signature and persists the SHA-
  256 of those bytes on ``BudgetSignature.document_hash`` —
  tamper detection for any future re-render.
- Staff endpoints:
  - ``GET /api/v1/budget/budgets/{id}/pdf/signed`` — 404 when no
    signature exists, otherwise the signed PDF (``Cache-Control:
    private, no-store``).
  - ``GET /api/v1/budget/budgets/{id}/signature`` — signature
    metadata (no raw PNG payload) via the new
    ``SignatureMetaResponse`` schema.
- Public endpoint:
  - ``GET /api/v1/budget/public/budgets/{token}/pdf/signed`` —
    cookie-protected (same per-token JWT cookie as the rest of
    the public flow), 404 when not yet accepted, rate-limited to
    10/minute per token, audit row appended to
    ``BudgetAccessLog`` with ``method_attempted=
    "download_signed_pdf"`` and ``success=True`` (so it never
    contributes to the lockout counter).
- Frontend:
  - Staff: new ``BudgetSignatureCard.vue`` mounted on the budget
    detail page when ``status ∈ {accepted, completed}``. Shows
    signed_by / signed_at / method / relationship / hash and a
    "Download signed PDF" button. Backed by
    ``useBudgets().fetchSignature`` + ``downloadSignedPDF``.
  - Public: download button on the ``already_accepted`` state of
    ``/p/budget/<token>``. On 401 (cookie expired) the page
    shows the verify form again and retries the download once
    the patient re-verifies.
- i18n: ``budget.signature.{signedAt, methodLabel,
  relationshipLabel, documentHash, hashHint, downloadSignedPdf,
  downloadError, notSigned, method.{drawn,clickAccept,external}}``
  and ``budget.public.download.{signedPdf, notSigned, error,
  reauthIntro}`` in ES + EN.

### Removed (2026-04-29)

- ``BudgetWorkflowService.complete_budget`` + ``POST /budgets/{id}/complete``
  endpoint + the "Marcar completado" button. The transition
  ``accepted → completed`` was a bookkeeping flag with no auto-
  trigger and no real consumer (the documented ``budget.completed``
  event was never actually published). Use invoice paid / fully
  invoiced as the financial-closure signal instead. The
  ``InvoiceService.on_budget_completed`` handler in billing is
  also removed.
- Frontend: ``completeBudget`` action and ``canComplete`` helper
  in ``useBudgets``; the ``budget.actions.complete`` and
  ``budget.messages.completed`` i18n keys.

### Added (patient view, 2026-04-29 — PR3)

- Patient-facing public budget view at ``/p/budget/<token>``
  (frontend route allowlisted in ``auth.global.ts``).
- New ``public`` Nuxt layout — clinic header, mobile-first content,
  no app sidebar.
- ``usePublicBudget`` composable wrapping the six public endpoints
  with ``credentials: 'include'`` so the HttpOnly cookie session
  flows through.
- ``BudgetVerifyForm`` component renders the right input per
  ``meta.method`` (phone_last4 / dob / manual_code) and surfaces
  the error states (invalid, locked, rate_limited, expired).
- Page state machine: cold (locked / expired / already-decided) →
  verify form → budget detail with three CTAs (accept with
  optional signature, reject with reason, "I have questions" /
  request changes).
- i18n strings for the whole patient flow under
  ``budget.public.*`` in ES + EN.

### Added (frontend, 2026-04-29 — PR2)

- Workflow modals (`components/clinical/modals/`):
  `RenegotiateBudgetModal`, `AcceptInClinicModal`,
  `SetPublicCodeModal`. The accept-in-clinic modal includes an
  optional canvas signature pad (PNG-encoded).
- Settings area `/settings/budgets/{,expiry,reminders,public-link}`
  with a new `useBudgetSettings` composable wired to
  `GET / PATCH /api/v1/auth/clinic/settings/budget` (admin-only).
- New i18n strings for the budget workflow + settings copy.

### Added (plan/budget workflow rework, 2026-04-29 — PR1)

- Acceptance / rejection metadata: `accepted_via`, `rejection_reason`,
  `rejection_note` columns. `accept_budget` accepts an
  `accepted_via` argument (`remote_link` / `in_clinic` / `manual`).
- Public-link 2-factor auth (ADR 0006): new columns `public_token`
  (UUID, unique), `public_auth_method`, `public_auth_secret_hash`,
  `public_locked_at`, `viewed_at`, `last_reminder_sent_at`.
- New table `budget_access_logs` for verification audit + rate
  limit + lockout.
- Plan denormalization columns `plan_number_snapshot` /
  `plan_status_snapshot` so endpoints in this module render plan
  context without importing `treatment_plan` ORM models.
- Workflow methods: `cancel_for_renegotiation`, `mark_viewed`,
  `send_reminder`, `set_public_code`, `unlock_public`,
  `clone_to_new_draft`, `resolve_public_auth_method`,
  `verify_public_access`. `BudgetService.create_from_plan_snapshot`
  builds the draft budget when a plan is confirmed (idempotent).
- Six public endpoints under `/api/v1/public/budgets/{token}/`:
  `meta`, `verify`, `GET /`, `accept`, `reject`, `request-changes`.
  Cookie session (HS256, scoped to token, TTL 30min) signed with
  `BUDGET_PUBLIC_SECRET_KEY`.
- Six authenticated endpoints: `renegotiate`, `accept-in-clinic`,
  `resend`, `send-reminder`, `set-public-code`, `unlock-public`.
- Granular permissions `budget.{renegotiate,accept_in_clinic}`.
- New events with snapshot payloads: `budget.expired`,
  `budget.renegotiated`, `budget.viewed`, `budget.reminder_sent`.
  `budget.rejected` now also published with snapshot.
- Cron jobs (`backend/app/modules/budget/tasks.py`):
  `expire_budgets` (daily 02:00), `send_budget_reminders` (daily
  09:00), `purge_budget_access_logs` (daily 04:00, 90-day retention).
- `manifest.depends` now declares `odontogram` to match the existing
  `budget_items.treatment_id` FK.

### Refactored — module isolation (ADR 0003)

- Removed cross-module ORM imports from event handlers
  (`__init__.py`) and `router.py`. Snapshot-based event payloads
  carry the data needed; the budget detail endpoint reads the
  linked plan via raw SQL.
- `budget` no longer imports `app.modules.treatment_plan` or
  `app.modules.odontogram` at runtime.

## 0.1.0 — initial

- Budget creation + versioning + signature workflow.
- PDF generation.
- Events emitted: `budget.sent`, `budget.accepted`.
- Bidirectional sync with `treatment_plan` via events.
