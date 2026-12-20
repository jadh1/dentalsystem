# Changelog — odontogram module

## Unreleased

- fix(GitHub #377): `TreatmentService.perform()` now raises `ValueError` when called on an
  already-`reversed` treatment, instead of silently flipping status back to `performed` and
  refiring `odontogram.treatment.performed`. Found via a Hypothesis stateful-machine regression
  test (QA-infrastructure completion program) that reproduced the exact decoupling live:
  `perform() -> reverse() -> perform()` left the treatment at `status = 'performed'` with its
  original `TreatmentReversal` row still in place, and a second `reverse()` attempt rejected by
  that row's own existing-row guard rather than the status check — a confusing, stuck state with
  no way back to `reversed` through the normal flow. `perform_treatment` (router.py) now catches
  the new `ValueError` the same way `delete_treatment`/`reverse_treatment` already did. See this
  module's own CLAUDE.md "Gotchas" section for the full writeup.

- fix(GitHub #12, DF-11 · CUR-CHART): `TreatmentBar.vue` formatted tooth-chart prices with an
  ad-hoc `Number.isInteger(n) ? String(n) : n.toFixed(2)` rule instead of the clinic's real
  currency precision — a three-decimal currency (KWD) lost its third digit and a whole-unit
  currency (LBP) could show a fractional value, so the clinical chart could visually disagree
  with the financial views for the same price. Both spots (`formatSurfaceRangeLabel`'s tier-range
  hint and the global-item tooltip) now call `useCurrency().format()`. Same root cause and
  convention as DF-06/DF-10 (see root `CLAUDE.md`).

- feat(FIN-13, financial architecture program F5/§4): `TreatmentService.reverse()` gains
  `settlement_preference: Literal["credit", "refund"] = "credit"` (new `TreatmentReverse.
  settlement_preference` request field) — the one choice left to the authorized user when a
  reversed entry is linked to an issued invoice line with some amount already paid: whether
  the already-collected money becomes patient credit (default — never hands back cash without
  an explicit choice) or a real refund. Threaded into the `odontogram.treatment.reversed`
  event payload; billing's own subscriber is what actually acts on it (see billing's
  CHANGELOG/CLAUDE.md). This closes out FIN-13's remaining two cases (issued-unpaid,
  issued-paid) — all four cases from §4's table are now implemented. Tests:
  `tests/test_treatment_reversal.py` gained 3 new cases replacing the now-obsolete
  rejection test (confirmed to fail against a revert of billing's new handler logic).

- feat(FIN-13, financial architecture program F3/§4): `TreatmentService.reverse()` — reverses a
  performed treatment's financial consequences without ever deleting the clinical record.
  `TreatmentStatus.reversed` (additive); new `TreatmentReversal` audit table
  (`treatment_id`/`reason`/`authorized_by`/`reversed_at`, exactly-once via
  `uq_treatment_reversal_treatment`, migration `odo_0003`). Publishes
  `odontogram.treatment.reversed` transactionally (ADR 0019) — payments' subscriber creates a
  compensating negative earned entry; billing's subscriber removes a still-draft invoice line or
  raises (rolling back the whole call) if the line was already issued, since odontogram can't
  check that itself (it doesn't depend on billing). `TreatmentService.delete()` now rejects any
  `performed` treatment, directing to `reverse()` instead — a never-performed `planned` treatment
  is unaffected. Scoped to F3's two simplest cases only (no invoice line linked; linked to a
  draft line) — the issued/paid cases need credit-note settlement, not yet built (F5). Tests:
  `tests/test_treatment_reversal.py` (8 tests, including a genuine two-connection concurrency
  test proving exactly-once under a real race, mirroring FIN-16's own precedent, and a
  multi-session staged-treatment case added after review found payments'/billing's first-draft
  subscribers only handled a direct completion's single entry — see their own CHANGELOGs).
  treatment_plan also gained its own `on_treatment_reversed` subscriber (clinical consistency:
  mirrors the reversal onto `PlannedTreatmentItem.status`), not just payments/billing.

- feat(DIR-01, financial architecture program F3): `perform()`'s `odontogram.treatment.performed`
  payload now carries `vat_rate` (from `Treatment.vat_rate_snapshot`, already frozen at
  treatment-creation time) — so a direct invoice-from-this-treatment link (billing's new
  `InvoiceItem.earned_entry_id`) preserves the tax rate that actually applied, never re-deriving
  it from the catalog item live. See payments/billing CHANGELOGs for the rest of the chain.

- fix(FIN-02, financial architecture program F1): `perform()`'s event payload multiplied the
  already-final `price_snapshot` by tooth count a second time, double-booking revenue for every
  multi-tooth treatment completed directly (not via a treatment plan). Flat €100 on 3 teeth
  booked €300; €50/tooth on 3 teeth booked €450 instead of €150. Fixed by using `price_snapshot`
  as-is. `publish_price` itself is untouched — this is not the "default it to False" fix that was
  considered and rejected (see the financial architecture program's FIN-02 writeup for why that
  would have silently zeroed revenue on the plan-linked-direct-completion path instead).

- fix(RBAC): `ToothTooltip.vue`'s edit affordance ignored `isReadonly` entirely — every other
  tooth interaction surface in `OdontogramChart.vue` already gated on it. A user without
  `odontogram.treatments.write` could open `TreatmentEditModal` from any tooth's tooltip.
  `readonly` now threads through `ToothQuadrant.vue` into `ToothTooltip.vue`. `TreatmentBar.vue`
  audited and confirmed already correctly gated (unmounted entirely by its parent's
  `v-if="!isReadonly"`, not self-gated).

- fix(a11y, SA-10 final closure): `ToothQuadrant`'s tooth cell was a bare
  `<div>` wrapped as the Reka Popover's trigger — Reka forwards
  `aria-haspopup`/`aria-expanded`/`aria-controls` onto it regardless of
  tag, and axe rejects those on an element with no interactive role
  (`aria-allowed-attr`, 32 nodes on one odontogram — one per tooth cell).
  Now a real `<button type="button">` (with a reset to match the
  previous div's exact layout), which also gives it a real accessible
  name (`aria-label`, the tooth number) and native keyboard activation
  for the existing `toothClick` behaviour — previously mouse-only.
  `GlobalTreatmentsStrip`'s "Whole mouth" category label (`#71717A` on
  `#F4F4F5`) measured 4.39:1, just under AA; one shade darker clears it
  at 7.03:1, dark mode was already fine and is untouched.
- fix: picking a date on the clinical History tab now redraws the chart as it was on that date. `HistoryMode` kept the selected date in its own state, and the chart below it loaded today's treatments, so every date showed the current chart, including treatments added later. `OdontogramChart` takes an `atDate` prop, and `HistoryMode` passes the selected date.
- fix: the "Continue plan" dropdown on the diagnosis banner rendered empty.
  `DiagnosisCTA` bound the Nuxt UI v3 `options` / `option-attribute` /
  `value-attribute` props, which v4 ignores, so with two or more drafts the
  select had no items and no plan could be continued. It now uses `items`
  with `value-key` / `label-key`, and a host test scans the odontogram layer
  for the ignored props.
- fix(#723): the paginated list query now ends its `order_by` on the primary key. Rows that tied on the sort column (same date, name or timestamp) were cut from different orderings on each page, so some appeared twice and others on no page.

- fix: date-only fields (`YYYY-MM-DD`) are parsed as local midnight
  (`parseDateOnly`, host `utils/wallClock.ts`) instead of `new Date(s)`, which
  is UTC midnight and rendered every such date one day early in zones behind
  UTC — all of the Americas.
- fix: the chart showed at most 50 treatments per patient. `fetchTreatments`
  sent no `page_size`, so the list endpoint's default (50, newest first)
  applied and a long-standing patient's oldest rows — the initial charting —
  dropped off the teeth. It now walks every page at the endpoint's cap (100).
- fix(#701): `ToothInput.role` (20) and `TreatmentCreate.clinical_type`
  / `source_module` (30) are capped at their column lengths instead of
  500-ing on the INSERT.
- fix(#697): the diagnosis notes FAB's aria-label
  (`clinical.diagnosis.openNotes`) existed in no locale file, so screen
  readers got the hardcoded Spanish "Notas" in every language. Added to
  all 12 host locales as the action it performs ("Open notes" /
  "Abrir notas").

- chore(#557): slot/settings permission gates now reference PERMISSIONS constants (no behavior change).

- fix(#522): `TimelineSlider` compared the last history date against the UTC
  day, so the "Now" position could fail to merge with today's entry. Now uses
  `toISODate`.

- fix(#459): the "Add to plan" dropdown in `TreatmentBar` was built from
  `UDropdownMenuItem`/`Group`/`Separator`, which Nuxt UI does not ship, so
  its body could only ever resolve to nothing. Rebuilt on the supported
  `:items` API. The block is unreachable today — nothing passes
  `treatmentPlans` to the bar — so this changes no shipped screen; it stops
  the markup from being a trap for whoever wires the selector up.

- i18n(ar): chart grid pinned `dir="ltr"` so FDI tooth numbering stays
  left-to-right under a right-to-left document (Arabic).

- feat(i18n): the frontend layer's directional spacing, borders, text alignment and inset positioning now resolve against the document direction (physical→logical CSS utilities, Arabic RTL support).

- feat(#48): realistic per-category occlusal outlines (incisor / canine / premolar / molar) with cusp-aware silhouettes; surface fills clipped to the outline; distal (D) sector is a full quad; molar fissures shortened to the central O so they no longer read as a missing-tooth overlay.

- fix(#101): the module's frontend adopts the useApi error contract — 400/409/422 failures the UI used to swallow now toast the backend's message; calls whose surrounding code already presents the error pass `errorToast: false` (single toast), and hand-built error reads use the shared `errorMessage`/`errorDetail` helpers.

- fix(#101): treatment delete asks for confirmation (names the treatment and tooth); the edit modal stays open with the user's edits when a save fails, and surface edits are actually included in the update payload (they were silently dropped).

- feat: global treatments from unmapped catalog items are creatable —
  `TreatmentService._resolve_clinical_type` falls back to the
  server-internal type `"other"` for `global_mouth`/`global_arch` scopes
  when the catalog item has no odontogram mapping (mirrors the
  `"migrated"` precedent; still rejected as explicit API input; tooth
  scopes still require a mapping or explicit type). `TreatmentBar`'s
  "Boca completa" tab now groups items by clinical category with
  localized subheaders, shows prices in tooltips, and adds a name filter
  when the list exceeds 12 items; neutral `other` icon added.
- fix: `DiagnosesCard` translates clinical types via the real i18n
  namespace `odontogram.treatments.types` (it pointed at a
  `treatmentTypes` namespace that never existed, so every label fell
  back to the humanized raw key — "filling composite", "other").

- fix(#184): the layer type-checks clean under `nuxt typecheck`. Real bugs behind the errors: treatment colour dots read `TREATMENT_COLORS` (a `{light,dark}` config) as a hex string — they now go through `getTreatmentColor()`; the toast undo action used the v3 `click` key (v4: `onClick`), `UPopover :ui.width` is `content`; `TreatmentBar` emitted a possibly-undefined fallback status; touch drags on the timeline guard an empty `touches` list. Tooth-position lookups are typed by `ToothPosition` (1–8) instead of `|| MAP[1]` fallbacks.
- fix(#183): `TreatmentService.perform` publishes with `db=` so the payments earned ledger and the plan-item completion run in its transaction (ADR 0019).
- feat(events): `TreatmentService.perform` accepts `publish_price=False`
  to emit `odontogram.treatment.performed` with `unit_price: null` —
  the caller declares the revenue already attributed elsewhere
  (treatment_plan per-session billing). Default behaviour unchanged.

- style(lint): first ESLint pass over this module's frontend layer —
  module layers were outside the linter's base path until now, so
  CI had never checked them. Mostly auto-fixed formatting; see the
  PR for the handful of manual fixes.

- fix(frontend): render an error state with retry when the odontogram
  fetch fails, instead of falling through to a fabricated all-healthy
  32-tooth chart (audit S5, #95). Adds `odontogram.messages.loadError`.

- feat(ux): ``DiagnosisMode`` now publishes a ``treatmentsToothById`` map
  and an ``onTeethHover`` callback through the
  ``odontogram.diagnosis.sidebar`` slot ctx, so the clinical-notes
  sidebar can pulse the matching tooth on the chart when the user
  hovers/focuses a note. Reuses the existing ``hoveredTeeth`` →
  ``highlightedTeethProp`` plumbing on ``OdontogramChart``.
- feat(treatments): add ``crown_on_implant`` and
  ``provisional_crown_on_implant`` clinical types. Both render on the
  lateral view as a solid prosthetic fill on the crown path (same code
  path as ``bridge``) — the diagonal-stripes pattern used by regular
  ``crown`` looked too sparse / artificial for implant-supported
  restorations. The two new types appear in ``TreatmentPicker`` under
  the Restauradora category, and count as ``hasReplacementTreatment``
  so the underlying ``missing`` / ``extraction`` state stops fading
  the tooth.
- fix(ToothDualView): when a tooth carrying ``missing`` /
  ``extraction_indicated`` / ``extraction`` state receives a
  prosthetic replacement (implant, bridge, crown, pontic,
  bridge_abutment, overlay, inlay, unerupted), render the tooth at
  full opacity — the restoration supersedes the extracted state.
  Also suppress the dashed/solid X overlays (occlusal + lateral) on
  those teeth, so the X no longer paints over the implant/crown.
  Previously, SVG-level opacity (and the wrapper ``.transparent``
  0.4 dim) faded both the natural anatomy and every overlay, so a
  newly placed implant on an extracted tooth rendered almost
  invisible. Opacity now applies only to natural-anatomy paths and
  only when no replacement is present.
- fix(DiagnosisMode): hide treatments whose
  ``source_module === 'migration_import'`` from the Diagnóstico panel.
  Migrated patients arrived with their entire chart history (often
  decades of crowns, fillings and extractions) flooding the active
  diagnosis workflow. The artefacts remain visible on the odontogram
  via ``ToothRecord.general_condition``, and the historical record
  stays in the History tab + the auto-generated treatment plans.
- refactor(types): drop the ``as unknown as Record<string, unknown>`` cast in ``useTreatments`` now that ``useApi`` accepts ``object`` payloads.
- Added per-module `CLAUDE.md` for AI-agent context (2026-04-27).
- Issue #60: `DiagnosisMode.vue` exposes a right-rail
  `odontogram.diagnosis.sidebar` slot (with mobile slideover) and
  `ConditionsList.vue` exposes a per-treatment
  `odontogram.condition.actions` slot. The clinical_notes module fills
  both — odontogram itself does not depend on it.

## 0.3.0 — initial documented version

- Per-tooth state with surface granularity, JSONB-backed.
- Tooth treatment workflow with `added` / `status_changed` /
  `performed` / `deleted` events.
- Drives budget + treatment_plan sync via `odontogram.treatment.performed`.
