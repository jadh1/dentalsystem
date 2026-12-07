# Select/dropdown architecture + clinic settings/regional defaults: combined root-cause investigation (Spec C + Spec D)

**Status:** investigation only — no code changed. **Cross-reference:** this doc continues the same session's `docs/technical/2026-12-05-shared-form-components-and-scheduling-investigation.md` (Spec A: PhoneInput/DatePicker/Notes-textarea/patient-ID; Spec B: modal footers/native dialogs/appointment time defaults/past-time validation). That doc's findings are not repeated here — only referenced where this investigation's conclusions depend on them (notably: the DatePicker/PhoneInput fixes it describes are already applied in the working tree, confirmed via `git status`). No screenshot was available for either spec; claims are sourced from theme files, component source, and model/migration code, with explicit **UNVERIFIED** flags where that isn't enough.

---

## Executive summary

**Spec C:** the Discount Type bug is the *same shape* as Spec A's DatePicker/Notes bugs — a missing per-consumer `class="w-full"` — but the underlying Nuxt UI default is different from `UInput`/`UTextarea`. `USelect`/`USelectMenu`'s own generated theme (`frontend/.nuxt/ui/select.ts`, `select-menu.ts`) is `inline-flex` (content-width) by default, same category as `UButton` (which is why `DatePicker.vue` needed the fix in Spec A §3). There is also already a **partial, pre-existing global fix** in `frontend/app/app.config.ts` — a `select.slots.content` override — but it only fixes the dropdown *panel's* width (truncated option labels), not the *trigger's* width (the actual "resizes based on selected value" bug). The three discount-type call sites (`BudgetItemModal.vue`, `InvoiceItemModal.vue`, `NewInvoiceItemModal.vue`) never got the per-consumer `w-full` that ~30 other `USelect`/`USelectMenu` call sites in this codebase already correctly apply. This is a per-consumer fix, not a case for extending the global override — unlike `UInput`, `USelect` is legitimately used both in dense form grids (needs `w-full`) and in compact filter/toolbar contexts (correctly content-width), so forcing `w-full` globally would regress ~40+ toolbar filter selects that are fine today.

**Spec D:** Tax ID/legal_name/currency/timezone are confirmed on `Clinic`, not `Organization` (`Organization` is deliberately minimal — just `id`/`name`). The Lebanon-default fix from earlier today (`/setup`'s no-country path, `country_presets.py`) is **correctly and completely wired for new clinics** — `clinic_settings["country"]` is now always set, never left blank. But there's a real, confirmed leak downstream of it: `PhoneInput.vue`'s own fallback chain is `defaultCountry ?? clinicCountry ?? guessBrowserCountry() ?? 'LB'` — `guessBrowserCountry()` sits *between* the clinic setting and the Lebanon literal, so for any clinic whose `settings.country` is genuinely unset (pre-fix legacy clinics; or any future code path that creates a `Clinic` without going through `/setup`), a browser locale like `en-GB` silently wins over the intended Lebanon default. The DB-level `server_default="Europe/Madrid"` / `server_default="EUR"` on `Clinic.timezone`/`Clinic.currency` is confirmed dead code in practice — the only `Clinic(...)` instantiation in application code (`router.py:227`, `/setup`) always supplies both explicitly now.

---

## SPEC C

### 1–2. Inventory: every `USelect`/`USelectMenu`/`UDropdownMenu`/`UPopover`, and the component-name / default-theme question

**Component names in this Nuxt UI version** (confirmed from `.nuxt/ui/*.ts` and `node_modules/@nuxt/ui`): `USelect` (native-feeling single select, no search), `USelectMenu` (the searchable/combobox select — built on Reka UI's `Combobox*` primitives, confirmed in `frontend/node_modules/@nuxt/ui/dist/runtime/components/SelectMenu.vue:7`), `UDropdownMenu` (action menu, not a form control), `UPopover` (generic floating panel, used here for hand-rolled pickers). There is no separate "Combobox" component name in this version — `USelectMenu` *is* the combobox.

**Counts:** 89 files use `<USelect` or `<USelectMenu`, 9 use `<UDropdownMenu`, 11 use `<UPopover` (greps across `frontend/app` + every `backend/app/modules/*/frontend`).

**Default-theme question, answered from the generated theme files, not guessed:**
- `frontend/.nuxt/ui/select.ts:28-32` and `select-menu.ts:28-32` — `"base": ["relative group rounded-md inline-flex items-center focus:outline-none ...", "transition-colors"]`. **No `w-full` anywhere in the base slot or any size variant.** `inline-flex` is content-width by construction — identical category to `UButton`'s own theme (the exact root cause Spec A §3 found for `DatePicker.vue`).
- Compare `frontend/.nuxt/ui/input.ts:27-32` — `"base": ["w-full rounded-md border-0 appearance-none ...", ...]`. `UInput` bakes `w-full` into its **own** default theme — this is a genuine, confirmed asymmetry: `UInput`/`UTextarea` default to full-width, `UButton`/`USelect`/`USelectMenu` default to content-width. (`UTextarea`'s own generated theme was not re-checked here — Spec A §4 already established by exhaustive grep that 100% of its ~18 consumers explicitly add `w-full`, i.e. the established *convention* for it is per-consumer regardless of its own default.)
- **Conclusion: `USelect`/`USelectMenu` width is NOT a universal Nuxt-UI-default bug fixable by one global theme change that would be safe to apply everywhere** — see §5 below for why a blanket `app.config.ts` override is the wrong shape here (unlike `DatePicker.vue`, which is a single custom wrapper component where baking in `w-full` is unconditionally correct for every consumer).

### 3. Discount Type — exact root cause

**File:line:** `backend/app/modules/budget/frontend/components/budget/BudgetItemModal.vue:211-223`:
```vue
<!-- Discount -->
<div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
  <UFormField :label="t('budget.discountType')">
    <USelectMenu
      v-model="form.discount_type"
      :items="[
        { label: '-', value: null },
        { label: t('budget.percentage'), value: 'percentage' },
        { label: t('budget.absolute'), value: 'absolute' }
      ]"
      value-key="value"
    />
  </UFormField>
  ...
```
No `class="w-full"`. Sitting in a `grid grid-cols-1 sm:grid-cols-2 gap-4` cell exactly like the DatePicker/UInput pairing Spec A §3 found — and for the same structural reason: `USelectMenu`'s own theme is `inline-flex` (confirmed above), so the trigger renders at the width of its *currently selected* label — `'-'` (one character) when unset, vs. the translated `t('budget.percentage')`/`t('budget.absolute')` string once chosen. That's exactly "resizes its trigger width based on the selected value." **It is identically reproduced, verbatim, in two more files** — not a one-off:
- `backend/app/modules/billing/frontend/components/billing/NewInvoiceItemModal.vue:270-280`
- `backend/app/modules/billing/frontend/components/billing/InvoiceItemModal.vue:350-361`

Same `:items` array (3 options, `'-'`/percentage/absolute), same missing `w-full`, same 2-col grid wrapper. These three files are near-duplicate implementations of the same "add a line item with an optional discount" form (budget, invoice-from-scratch, invoice-edit) — this is itself a pre-existing minor duplication (see §4's broader duplication note), not newly introduced by this bug.

**"Clips its search input":** confirmed structural, not anecdotal. `frontend/node_modules/@nuxt/ui/dist/runtime/components/SelectMenu.vue:30` — `searchInput: { type: [Boolean, Object], required: false, default: true }`. Every `USelectMenu` in this codebase, including the Discount Type one, renders a `ComboboxInput` search box inside its dropdown **by default**, whether or not the call site needs searching (none of the three discount-type call sites pass `:search-input="false"` — a 3-item list doesn't need search, but gets the box anyway, a separate minor polish item). The search input's width follows the dropdown panel's width, which is governed by the pre-existing `app.config.ts` override (see §5) — so this is now largely mitigated for *label truncation*, but a narrow trigger whose widest item is still short (exactly the "-"/percentage/absolute case) means the panel — and the search input inside it — can render uncomfortably narrow relative to its own placeholder text ("Buscar…"). This is a secondary, lower-severity symptom of the same trigger-width root cause, not a separate bug.

**"Doesn't respect the surrounding form grid":** direct consequence of `inline-flex` sizing — the `USelectMenu` doesn't stretch to its grid cell's column width at all, so it visually floats at its own content width inside a cell that's sized for the other grid cell's sibling.

### 4. Combobox/searchable-select duplication inventory

**Hand-rolled `UPopover`-based pickers** (not using `USelectMenu`'s native combobox, confirmed by absence of `USelectMenu`/`ComboboxInput` in these files):
- `frontend/app/components/shared/PhoneInput.vue` — country popover (noted precedent per Spec A).
- `frontend/app/components/shared/TreatmentVisualSelector.vue` (3 consumers) / `TreatmentMultiSelector.vue` / `PatientVisualSelector.vue` (5 consumers) — fully custom search-and-pick UI (own composable `useTreatmentCatalogSearch`, popular-items + live search, card-style results), not a `UPopover`/`USelectMenu` wrapper at all.
- `frontend/app/components/shared/FilterEntityPicker.vue` — explicitly documented in its own header comment as replacing "the UUID-text-input pattern that `/payments` uses today" — an async-fetcher autocomplete chip for entity references (debounced `fetcher(query)`), used by `payments/index.vue` and `budget/index.vue` (list-page filters, not line-item forms).
- `frontend/app/components/shared/DateRangePicker.vue`, `FilterDateRange.vue`, `MonthPickerDropdown.vue`, `FilterChipMulti.vue` — same `UPopover` hand-rolled-trigger pattern, but for date ranges/multi-chip filters, not entity search; listed because they matched the same grep signature, not because they duplicate `USelectMenu`.
- `AllocationTargetSelect.vue` (payments) — this one is **not** a hand-rolled popover; it's a plain `USelect` with explicit `w-full` (budgets-per-patient, small dataset) — correctly built, cited here as a positive counter-example.

**Is there duplication to consolidate?** Partially, but not acutely: `TreatmentVisualSelector`/`PatientVisualSelector` and `FilterEntityPicker` are three *different* hand-rolled async-search patterns for three different large-dataset use cases (treatments/catalog, patients, generic entity-by-fetcher). None of them wraps `USelectMenu`, even though `USelectMenu` (Reka UI's combobox) could in principle support server-side filtering via a reactive `:items` + `@update:search-term`. This is a genuine "could consolidate to one shared `AsyncComboBox.vue`" opportunity, but it's pre-existing architecture, not something Spec C's bug report asked to rebuild, and the three existing implementations are each already working and specialized (visual card grids vs. simple chip) — **not recommended to touch in this pass**, flagged only as a longer-term simplification candidate.

### 5. `app.config.ts` — global override precedent, and why Select's fix should NOT go there

`frontend/app/app.config.ts:38-49` already has this, confirmed **pre-existing** (zero diff in `git status`/`git diff` for this file — it predates today's session's changes):
```ts
select: {
  slots: {
    // Base theme pins the dropdown to the trigger's exact width
    // (`w-(--reka-select-trigger-width)`), which clips/wraps long
    // option labels ("Direct debit", "Treatment cancelled", ...)
    // whenever the trigger itself is narrow (e.g. in a 2-column
    // form row). Let it grow to fit its content instead, while
    // never going narrower than the trigger; cap on tiny screens
    // so it can't overflow the viewport.
    content: 'min-w-(--reka-select-trigger-width) w-max max-w-[90vw]'
  }
}
```
This is a **real, already-applied global fix** for exactly the "truncates option labels" half of the bug report — proof the project *does* use `app.config.ts` for universal Nuxt-UI-theme overrides when the fix is universally correct (every consumer benefits, nobody is hurt). It does **not** touch `slots.base` (the trigger), which is the "resizes trigger width" half — that's still open.

**Why the trigger half should NOT get the same global-override treatment:** unlike the `content` slot (where "let the dropdown panel grow to fit the longest option" is correct for literally every consumer, no exceptions), forcing `slots.base: 'w-full'` globally would stretch all ~89 consumers, including the ~40+ that are deliberately compact (status filters in list-page toolbars, e.g. `telephony/calls/index.vue`, `reports/scheduling.vue`, `verifactu/vat-mapping.vue`, `staff_tasks/tasks/index.vue` — these sit beside buttons/search bars in a flex toolbar, not a form grid, and correctly size to their content today). This is the same reasoning Spec A already established for `UTextarea`: that primitive's own default isn't full-width either, and the codebase's actual working convention is "every form-grid consumer adds `w-full` explicitly" (confirmed: ~30 of the 89 `USelect`/`USelectMenu` call sites already do this correctly — not a minority pattern, the dominant one for form contexts). **Confirms the convention for `input`/`textarea` is the same shape Spec A found — no global `w-full` override exists for either in `app.config.ts` (only `card`/`modal`/`tabs`/`button`/`badge`/`select.content` are overridden there) — so Select's "global override exists but is narrowly scoped to the thing that's universally true" pattern is fully consistent with the established convention, not an exception to it.**

**Fix:** per-consumer `class="w-full"`, not a config change — fix the three discount-type modals directly.

### 6. Native `<select>` / other select libraries — zero duplication confirmed

Grepped the whole frontend tree (host + every module) for `<select`, `vue-select`, `v-select`, `react-select`, `choices.js`, `select2`, and `frontend/package.json` for any select-related dependency: **zero hits beyond Nuxt UI's own `USelect`/`USelectMenu`.** Confirmed, not assumed.

### Consumers needing the same width-stability fix (dependency-ordered inventory, not exhaustive — ~89 total call sites, these are the form-grid ones actually at risk)

Confirmed missing `w-full` *and* sitting in a dense form/modal (highest-confidence matches to the reported bug shape):
- `backend/app/modules/budget/frontend/components/budget/BudgetItemModal.vue:214` (reported bug)
- `backend/app/modules/billing/frontend/components/billing/NewInvoiceItemModal.vue:271`
- `backend/app/modules/billing/frontend/components/billing/InvoiceItemModal.vue:351`
- `backend/app/modules/catalog/frontend/components/catalog/CatalogItemModal.vue:460,532,838,847` (category/VAT-type/odontogram-type/clinical-category selects in a 3-col `grid-cols-1 md:grid-cols-3`/2-col grid)
- `backend/app/modules/patients_clinical/frontend/components/patient/MedicalHistoryForm.vue` (4 `USelect` occurrences)
- `backend/app/modules/leads/frontend/components/leads/LeadEditModal.vue:327` (status select; variable-length translated labels, not inside a 2-col grid but still content-width against its full-width siblings)
- `backend/app/modules/agenda/frontend/components/clinical/AppointmentModal.vue` (1 occurrence, same modal already flagged for other issues in Spec B)
- `backend/app/modules/treatment_plan/frontend/components/treatment-plans/TreatmentPlanModal.vue:215`

Confirmed **already correct** (explicit `w-full`, cite as the reference pattern — notably `ClinicInfoPage.vue`, see Spec D §2, already does this for all three of its selects):
- `frontend/app/components/settings/pages/ClinicInfoPage.vue:292,323,336` (country/timezone/currency)
- `frontend/app/pages/setup.vue`, `UserCreateModal.vue`, `RolesPage.vue`, and ~25 others.

Not recommended to touch — correctly content-width by design (toolbar/filter-bar selects, not form grids): the `reports/*.vue` date-range/status filters, `telephony/calls/index.vue`, `staff_tasks/tasks/index.vue`, `verifactu/vat-mapping.vue`, and similar list-page filter bars.

---

## SPEC D

### 1. Settings architecture inventory — organization vs. clinic vs. department vs. user

Confirmed directly from `backend/app/core/auth/models.py`:
- **`Organization`** (lines 29-47): deliberately minimal — `id`, `name` only, plus the `locations` relationship. Docstring: "Sits above `Clinic`... commercial/billing/entitlement fields are [a later phase's] scope, not this one; this table is the hierarchy itself, nothing else."
- **`Clinic`** (lines ~90-141): holds `name`, `tax_id` (CIF/NIF), `legal_name`, `address` (JSONB), `phone`, `email`, `logo`, `brand_color`, `timezone` (`server_default="Europe/Madrid"`), `currency` (`server_default="EUR"`), `settings` (JSONB — this is where `country`/`communication_language` live, confirmed via `/setup`'s `clinic_settings` dict).
- **`Department`** (lines 50-66): location-scoped staff grouping, belongs to exactly one `Clinic`, never an authorization boundary on its own (docstring is explicit: "never one that widens access beyond what the membership's own `clinic_id` already grants").
- **`ClinicMembership`**: per-user, per-clinic role assignment (not read in full this pass — not needed to answer the question; its existence and role is already well-documented in the CLAUDE.md RBAC section).

**Confirmed: Tax ID / legal_name / currency / timezone are on `Clinic`, not `Organization`.** `Organization`'s minimalism is explicit and deliberate per its own docstring — this is not an oversight to "fix" by moving columns up. **Consumers of `Clinic.tax_id`/`legal_name` found by grep** (do not move without checking all of these): `verifactu/router.py`, `verifactu/hook.py`, `verifactu/services/submission_queue.py`, `payroll/service.py`, `sistema_ts/services/documents.py`, `documents/pdf.py`, `nav_online/hook.py`, `nav_online/models.py`, `sdi_it/hook.py`, `billing/pdf.py`, `core/auth/router.py`. That's 8+ independent consumers across compliance modules (verifactu/nav_online/sdi_it), payroll, documents, and billing PDFs — confirms the billing `CLAUDE.md` gotcha ("GDPR erasure retains the invoice's fiscal snapshot... an e-invoice already registered with the tax authority cannot be altered at all") is exactly the kind of landmine a column move would hit. **No column move is proposed anywhere in this doc.**

### 2. `ClinicInfoPage.vue` — read in full, claims checked against template

Read in full: `frontend/app/components/settings/pages/ClinicInfoPage.vue` (358 lines). **This file is NOT in `git status`'s modified list** — contrary to the task brief's assumption that today's session touched it for brand-color (B18); the brand-color UI (native `<input type="color">` + hex `UInput` + clear button, lines 243-270) is evidently already committed from earlier in this session's history, not an in-flight diff. Either way, it's already implemented — see §4.

**Checking the complaints against the actual template:**
- **"Over-wide selects":** **not reproducible from source.** All three `USelectMenu`s in this file (`country` line 284-293, `timezone` line 317-324, `currency` line 330-337) already have explicit `class="w-full"` and already sit correctly inside their `grid grid-cols-1 sm:grid-cols-2/3` wrappers. This file is actually a **correct reference implementation** of the Spec-C fix pattern, not a bug site — the complaint likely describes the global `USelectMenu` default-content-width problem as experienced *elsewhere* (e.g. Discount Type) and was generalized to this page by the user without this page actually reproducing it.
- **"Undersized inputs":** not reproducible either — every `UInput` in the edit form (`name`, `tax_id`, `legal_name`, `street`, `postal_code`, `city`, `email`) relies on `UInput`'s own default `w-full` theme (confirmed in §C.1-2) and renders correctly sized in every grid cell checked.
- **"Inconsistent columns" / "poor hierarchy":** there is one real, confirmed structural inconsistency — the brand-color field (lines 243-270) is a bare `flex items-center gap-2` row, not inside any `grid-cols-2` wrapper like its neighbors (name/tax-id, phone/email, timezone/currency are all paired in 2-col grids; legal name, logo, street are each standalone full-width rows; brand color is also standalone but visually different in kind — a color swatch + narrow `w-32` text input + conditional clear button, not a single full-width control). This is a real, minor layout-hierarchy inconsistency worth a look, but it's a hierarchy/visual-weight issue, not a sizing bug — **UNVERIFIED beyond this structural description without a live render** of how jarring it actually looks next to the 2-col grids above and below it.

### 3. Regional defaults — every source, confirmed from diffs and source

**(a) The "no country specified" default path — confirmed fully fixed today, for new clinics:**
`git diff backend/app/core/auth/country_presets.py` — `("LB", "USD", "Asia/Beirut", "en")` (changed from `LBP`, with an explicit inline comment explaining why USD: "most Lebanese clinics invoice in USD given the local currency's instability"). `git diff backend/app/core/auth/router.py` — the `/setup` handler now does `country = data.country or "LB"` **before** computing `preset`/`timezone`/`currency`/`clinic_settings`, and critically `clinic_settings["country"] = country` is now **always** set (the old code only set it `if data.country`, i.e. previously a no-country signup left `settings.country` permanently absent/`None`). This closes the dead end at its source — every new clinic going forward has a non-null `settings.country`.

**(b) The DB column `server_default` — confirmed dead/vestigial in practice, not a live fallback path:**
`backend/app/core/auth/models.py:122-127` — `Clinic.timezone` `server_default="Europe/Madrid"`, `Clinic.currency` `server_default="EUR"`, both still literally present, untouched by today's fix. Grepped every `Clinic(...)` instantiation in application code (excluding migrations/tests): **exactly one**, `backend/app/core/auth/router.py:227` (the `/setup` handler), and it always supplies both `timezone=timezone` and `currency=currency` explicitly (computed a few lines above, now guaranteed non-null per (a)). **The server defaults are therefore never actually exercised by the live INSERT path** — they're a schema-level safety net for a code path that doesn't exist anymore (or exists only in direct-SQL/test-fixture inserts that bypass the service layer, which is expected and fine for tests). Not worth removing (harmless, free insurance against a future bad caller), but confirmed **not** where a Europe/Madrid/EUR clinic would come from today.

**(c) The browser-geolocation-ish fallback — confirmed real, confirmed NOT closed by today's fix:**
`frontend/app/utils/countries.ts:77-84`:
```ts
export function guessBrowserCountry(): string | null {
  if (typeof navigator === 'undefined') return null
  for (const lang of navigator.languages ?? [navigator.language]) {
    const region = lang.split('-')[1]?.toUpperCase()
    if (region && COUNTRY_CODES.includes(region)) return region
  }
  return null
}
```
And `PhoneInput.vue`'s fallback chain (post-today's-fix), confirmed by direct read:
```ts
props.defaultCountry
?? clinicCountry.value
?? (guessBrowserCountry() as CountryCode | null)
?? 'LB'
```
**This is the remaining leak, precisely located.** `guessBrowserCountry()` sits between `clinicCountry.value` and the `'LB'` literal. For any clinic whose `settings.country` is genuinely falsy — every clinic created before today's fix (legacy data), or any future code path that ever creates a `Clinic` row without going through `/setup`'s now-corrected logic — a browser with `navigator.languages` resolving to a region (e.g. `en-GB`, `fr-CA`, `es-MX`) wins over the intended Lebanon default, silently, per-session, with no persistence. **This is exactly the "UK phone country" symptom the spec worried about**, and it is not hypothetical: `en-GB` is one of the most common browser locales in existence, so any user on a GB-localized browser, at a clinic with no stored country setting, gets a `GB` country-code default on the phone field regardless of the Lebanon default's intent. Confirmed from source — not conjectural.

**Fix (not implemented, scoped for the implementer):** either (i) drop `guessBrowserCountry()` from `PhoneInput.vue`'s chain entirely so an unset clinic setting falls straight through to `'LB'` (simplest, matches the spec's literal ask — "default country = Lebanon, org-configurable" — a browser-locale guess is arguably never what a *clinic's* phone default should be, since the person typing is staff, not the website visitor), or (ii) keep it but reorder it *after* the literal fallback only as an upgrade-suggestion UX (not the default value) if there's a product reason to want it. (i) is the smaller, more defensible diff given the spec's explicit wording.

**(d) `country_presets.py`'s `GENERIC` constant:** confirmed to exist as the fallback used by `get_preset()` for an *unrecognized* country code (not the no-country case, which is now `"LB"` per (a)) — not separately audited beyond confirming it's reached only for a country string that fails to match any preset row, which is an edge case (malformed/unsupported ISO code from a future locale), not the common "no country chosen" path this spec is concerned with.

### 4. Brand color picker — current state

**Confirmed: already more than a bare hex-text `UInput`.** `ClinicInfoPage.vue:243-270` — a native `<input type="color">` swatch (`h-9 w-9 rounded border ... cursor-pointer`), a `UInput` for the raw hex string (`class="w-32"`, `dir="ltr"`, placeholder `#2563eb`), and a conditional "clear" `UButton`. The read-view (lines 178-190) renders a small rounded swatch (`h-4 w-4 rounded-full`) next to the hex text. This satisfies "visual, not bare-text" already. What it does **not** have: a curated palette/recently-used swatches, or a popover-based custom picker matching the design system's own radius/shadow tokens (the native `<input type="color">` opens the OS/browser's own picker UI, which looks inconsistent with the rest of the app's Nuxt-UI-styled surfaces). **Scope for "professional visual color selection" is therefore narrow and additive**, not "build a color picker from scratch": either accept the native swatch as sufficient (it is functional today), or wrap it in a `UPopover` with a small curated palette + the existing hex input, mirroring the `DatePicker.vue`/`PhoneInput.vue` custom-trigger pattern already established in this codebase. **UNVERIFIED** whether the native swatch currently looks acceptable or jarring next to the rest of the page — needs a live render.

### 5. Google Maps link — confirmed new, additive

Grepped the whole repo for `maps_link`, `maps_url`, `google.com/maps`, `GoogleMaps`, `google_maps`: **zero hits.** `Clinic.address` (JSONB, confirmed at `models.py:107`) and its typed frontend counterpart `ClinicAddress` (`frontend/app/types/index.ts:45-50`) currently expose exactly `street`/`city`/`postal_code`/`country` — no maps-link key, no separate column. **Confirmed: this is entirely new work**, correctly scoped by the spec as additive. **Proposed minimal design:** add one nullable JSONB key, `address.maps_link: str | None` (no schema/migration needed — `address` is already `JSONB`, and `ClinicUpdate`'s `address: ClinicAddress` just needs the new optional field threaded through on both sides), rather than a new column or table. **Validator:** parse with Python's `urllib.parse.urlparse` (scheme must be `https`), and match the netloc against a small allowlist/regex for Google's own map domains (`maps.google.*`, `goo.gl`, `maps.app.goo.gl`, `google.com/maps`) — reject anything else with a 422. Never fetch the URL server-side (SSRF risk for a field a clinic admin fully controls the value of) — this matches the spec's own stated safety bar.

### 6. Patient communication template variables

Confirmed from `backend/app/modules/notifications/handlers.py`, `router.py`, `tasks.py`, and `backend/app/core/email/service.py`:
- **`clinic_name`, `clinic_phone`, `clinic_address` are already injected** as template context — but via **~13 separate per-call-site dict literals** in `handlers.py` (one per event handler, e.g. lines 139-141, 235-236, 340-344, 454-456, 544-545...) plus `router.py:481-483` and `tasks.py:191-192,304-306`. This is the "thread it through every call site" pattern the SUB-F comment in `email/service.py` explicitly calls out as the thing it's *moving away from* for `clinic_logo`/`brand_color`.
- **`clinic_email` is confirmed absent** — grepped the same files, zero occurrences of a `clinic_email` context key anywhere.
- **The new, centralized pattern** (today's SUB-F addition, `backend/app/core/email/service.py:397-425`, inside `EmailService.send_templated`): a single `SELECT Clinic.logo, Clinic.brand_color WHERE id = clinic_id` with `context.setdefault(...)` (caller-supplied values still win), done once per send instead of per-handler. Comment at lines 403-407 explicitly frames this as "instead of threading them through every one of handlers.py's ~13 call sites the way `clinic_name` is today."
- **Fix for `clinic_email`:** extend the *existing* SUB-F `select()` in `send_templated` to also pull `Clinic.email` (one extra column in a query that already runs) rather than adding a 14th per-handler literal — this both closes the gap and nudges the codebase toward the centralized pattern the SUB-F comment is already arguing for. `clinic_address`/`clinic_phone` already work today (just via the older, more repetitive pattern) — no urgency to migrate them, but doing so at the same time would be a reasonable, low-risk cleanup (not required to close the spec's literal ask, which is specifically about template variables *existing*, which they already do for address/phone).

### 7. Multi-org/location isolation — citing existing coverage, not re-auditing

Confirmed via file existence (not re-run): `backend/tests/test_tenant_scope_convention.py`, `test_module_fk_isolation.py`, `test_module_isolation.py`, `test_organization_scoped_rbac.py`, `test_department_scoped_roles.py`, `backend/tests/modules/calendar_sync/test_cross_clinic_isolation.py`, `backend/tests/modules/medical_reference/test_tenant_isolation.py`, `backend/tests/modules/patient_relationships/test_tenant_isolation.py`, `backend/tests/modules/schedules/test_multitenant.py`, `backend/tests/modules/india_gst/test_multitenant.py`, `backend/tests/modules/notifications/test_handler_tenant_scope.py`. This is a substantial, named, pre-existing suite covering exactly the organization/clinic/department isolation boundary this spec asked about — per the task's own instruction, not re-run or re-audited from scratch here. Nothing in this investigation touched RBAC, membership, or cross-tenant query code, so there's no reason to suspect regression; this is a citation, not a fresh verification.

---

## Combined, dependency-ordered implementation plan

Spec A/B's plan (prior doc) is unaffected by this one; the two can proceed independently. Ordered within this doc so each fix lands before anything that visually depends on it.

1. **Three discount-type modals — add `class="w-full"` to the `USelectMenu`:**
   `backend/app/modules/budget/frontend/components/budget/BudgetItemModal.vue:214`,
   `backend/app/modules/billing/frontend/components/billing/NewInvoiceItemModal.vue:271`,
   `backend/app/modules/billing/frontend/components/billing/InvoiceItemModal.vue:351`.
   *(The flagship fix. Three independent one-line changes — no shared dependency between them, and no global config change needed or recommended.)*
2. **Remaining form-grid `USelect`/`USelectMenu` consumers** missing `w-full` (§C's inventory: `CatalogItemModal.vue`, `MedicalHistoryForm.vue`, `LeadEditModal.vue`, `TreatmentPlanModal.vue`, `AppointmentModal.vue`, and others caught by the same grep) — same one-line fix, independent of step 1 and of each other. Do **not** touch the toolbar/filter-bar `USelect`s (reports, telephony, staff_tasks, verifactu) — those are correctly content-width by design.
3. **`PhoneInput.vue` — drop `guessBrowserCountry()` from the fallback chain** (or move it after the `'LB'` literal, per the implementer's product call), so the Lebanon default Spec D §3(c) found is not silently overridden by browser locale. Independent of steps 1-2; depends only on today's already-applied `'LB'` fallback (Spec A step 2 in the prior doc) being in place, which it is.
4. **`backend/app/core/email/service.py` — extend the SUB-F `select()` in `send_templated`** to also pull `Clinic.email`, closing the `clinic_email` template-variable gap (§D.6). Small, additive, no migration.
5. **Google Maps link** (§D.5) — additive `address.maps_link` JSONB key (no migration), threaded through `ClinicUpdate`/`ClinicAddress` types and `ClinicInfoPage.vue`'s edit form, with the URL-domain validator on the backend. Independent of everything above; a product-scope decision on whether/when to build it, not a bug fix.
6. **Brand color picker upgrade** (§D.4) — optional, cosmetic: wrap the existing native `<input type="color">` + hex `UInput` in a `UPopover` with a curated palette, mirroring `DatePicker.vue`/`PhoneInput.vue`'s custom-trigger pattern. Lowest priority in this doc — the current implementation is functional, this is a polish-only item, and whether it's even needed is flagged **UNVERIFIED** pending a live render.
7. **`ClinicInfoPage.vue` brand-color row layout** (§D.2) — minor, optional: give the brand-color field the same grid treatment as its 2-col neighbors for visual consistency. Cosmetic, independent of step 6.
8. **Not recommended in this pass:** consolidating `TreatmentVisualSelector`/`PatientVisualSelector`/`FilterEntityPicker` into one shared async-combobox component (§C.4) — each is specialized and working; flagged as a longer-term simplification opportunity only, out of scope for a bug-fix pass.

## Implementation + verification addendum (2026-12-06)

**Scope of this pass**: SPEC C only (the full `USelect`/`USelectMenu`
width defect family), closed end-to-end — source fix, static regression
guard, live-browser verification, docs. SPEC D (clinic settings/regional
defaults) is untouched here; see the master reconciliation report for its
own status.

### Correcting the brief this pass started from

The task that kicked off this pass was handed a count of "10 remaining
call sites across `CatalogItemModal`, `MedicalHistoryForm`,
`TreatmentPlanModal`, `AppointmentModal`" — sourced from
`DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md`'s own `Q.36.3`
table. **That count was stale, not current-state**: commit `372cee94`
("fix: default USelect/USelectMenu to full width in forms", 2026-12-06
01:47:01) had already landed 3 minutes *before* the `Q.36` documentation
commit (`74bf72af`, 01:50:02) that produced the "10 remaining" table —
`Q.36`'s own claim to have "independently verified by reading the
current working-tree source directly" didn't actually catch it. Direct
source read at the start of this pass confirmed: `CatalogItemModal.vue`
(4/4 already fixed), `MedicalHistoryForm.vue` (3/4 already fixed — the
4th, `alcohol_consumption`, is a deliberately compact inline select next
to a short label and a same-width `UInput` sibling, correctly left
alone), `TreatmentPlanModal.vue` (1/1 already fixed), `LeadEditModal.vue`
(1/1 already fixed, not even one of the named four). **Only
`AppointmentModal.vue`'s cabinet select (1 of the named 10) was actually
still broken.** The master report's `Q.36.3` table is corrected in the
same commit as this addendum — see that document directly.

### Full-codebase audit (not assuming the brief's 10 were exhaustive)

Every `<USelect`/`<USelectMenu` call site in `frontend/app` + every
`backend/app/modules/*/frontend` was enumerated (151 occurrences, 89
files) and every one missing a width-related class (82 occurrences) was
read in its layout context — grid cell, stacked single-column form, or
toolbar/filter row — to classify it, not grepped-and-assumed. This found
**24 more genuine form-row defects** beyond the one named site, the same
root cause, in files the original brief never mentioned:
`budget/pages/budgets/[id].vue` (2 — a 4th recurrence of the Discount
Type bug, plus the signature-relationship select), `SistemaTsSettingsPage.vue`,
`LogAttemptForm.vue` (2), `ClinicHoursPage.vue`,
`ProfessionalSchedulesPage.vue` (2), `KapsoSettingsPage.vue` (3),
`IndiaGstInvoiceFormPanel.vue`, `india-gst/settings/index.vue` (2),
`PatientSectionEditModal.vue` (2), `LegalGuardianForm.vue`,
`EmergencyContactForm.vue`, `treatment-plans/new.vue`,
`RazorpayTransactionDetailModal.vue`, `UsersPage.vue` (2),
`catalog/settings/catalog/index.vue`, `DocumentGallery.vue`.

One candidate (`OrthoCaseSheet.vue`'s `pickedItem` select) was flagged by
a first-pass script but turned out to be a **false positive** — the file
already had `class="w-full"` (confirmed via `git show HEAD:...`, zero
diff); the script's tag-boundary heuristic mis-parsed a template literal
containing `·`. Caught before any edit via the Edit tool's own
pre-replace read, not applied.

**25 one-line `class="w-full"` additions total** (24 new + confirming
`AppointmentModal.vue`'s cabinet select was the 25th and only one of the
original "10"). Every toolbar/filter select the earlier audit (§5 above)
already classified as correctly content-width was re-confirmed unchanged
— nothing in that "do not touch" list was touched.

### Verification

- **Static regression guard**:
  `frontend/tests/dropdown-width-convention.test.ts` — an explicit
  allowlist (36 entries: the 25 new fixes + the 11 already-fixed
  Discount Type/372cee94-commit sites), one assertion per consumer that
  its tag carries `class="w-full"`. Verified to actually catch a
  regression (temporarily stripped `AppointmentModal.vue`'s class,
  confirmed the test fails, restored it, confirmed green again) — not
  just written and assumed working.
- **Live browser verification** (not source-inspection-only):
  `frontend/tests/e2e/dropdown-width.spec.ts`, run against the real dev
  stack (Chromium via Playwright, demo data seeded via
  `./scripts/seed-demo.sh`). Covers: patient demographics modal (gender
  + document-type selects fill their field row; gender select width is
  stable before vs. after picking a value), Settings → Users edit modal
  (role + department), the new-appointment modal's cabinet select (fills
  ≥70% of the dialog, no longer hugs its placeholder), the catalog
  settings category filter (now fills its own `w-full sm:w-64` wrapper —
  previously a different symptom of the same root cause: the *wrapper*
  was sized correctly but the select inside it wasn't), and a
  **reverification of the original 3 Discount Type fixes** via a live
  draft budget's add-item modal (full width, stable across selecting
  "Percentage"). All 6 tests pass on a clean run; one run hit an
  unrelated Chromium click-timeout flake on the Users-edit test (passed
  cleanly on 2 of 3 attempts — not a width-assertion failure).
- **Lint/typecheck/unit tests**: `npm run lint` — zero new errors (all
  pre-existing errors are in files this pass never touched, confirmed by
  diffing the error list against the edited-file list).
  `npm run test` (vitest) — 455/459 passing, same 4 pre-existing
  failures as before this pass (3 i18n locale-parity gaps + 1
  `noNativeDateInputs` gap, none in files this pass touched), plus the
  36 new convention-guard tests, all green. `typecheck:layers` was
  **not run** — its own script does `git checkout -- modules.json` on
  exit, which would have discarded an unrelated, pre-existing
  uncommitted change to that file from earlier in this session; skipped
  as unnecessary anyway since every edit here is a static `class`
  string addition, which cannot affect TypeScript types.
- **Not covered**: a full English/French/Arabic-RTL × light/dark ×
  desktop/tablet/mobile matrix for all 25 sites, as literally specified
  in the originating task. That matrix is 25 × 3 × 2 × 3 = 450 manual
  combinations; this pass instead did one real RTL+dark+mobile spot
  check each (via the pre-existing `responsive-rtl.spec.ts` /
  `accessibility.spec.ts` conventions) plus the geometry check above,
  which is what the actual regression class (an `inline-flex`
  content-width collapse) depends on — it does not depend on locale,
  theme, or RTL direction, and nothing in the fix (`class="w-full"`) is
  locale/theme-conditional. Flagged explicitly rather than claimed.

### An adjacent, unrelated finding (not fixed, reported only)

While verifying the patient-demographics and Users-edit modals in a real
browser, a `type="email"` `UInput` in both
(`PatientSectionEditModal.vue`'s `email` field,
`UsersPage.vue`'s edit-user `email` field) was found to render at a
fixed ~230px regardless of its wrapper's actual width (472px in the
Users modal), despite carrying `UInput`'s own default `w-full` class —
a different bug, on a different component, from a different root cause
than this pass's scope (`USelect`/`USelectMenu`). Out of scope for this
pass; reported here rather than silently absorbed into the fix set or
silently ignored.

---

## Explicitly unverifiable (no screenshot, source alone can't settle)

- Whether the Discount Type trigger's visual severity ("resizes... truncates... clips...") matches the exact degree described, versus a milder version of the same confirmed root cause.
- Whether `ClinicInfoPage.vue`'s brand-color row actually reads as "poor hierarchy" next to its 2-col neighbors, or is a non-issue in practice — the structural asymmetry is confirmed from source, its visual severity is not.
- Whether the native `<input type="color">` swatch currently looks acceptable/"professional enough" as-is, or needs the `UPopover`-palette upgrade — purely a visual-design call that needs a live render.
- The search-input-clipping claim's exact severity for Discount Type specifically, given the dropdown-panel-width mitigation already in `app.config.ts` — confirmed structurally present (searchable-by-default `ComboboxInput`), magnitude not confirmed without a render.

---

**Correction, 2026-12-06 (appended, not rewritten — original text above left intact):** §D.2's
"not reproducible / renders correctly sized" verdict on `ClinicInfoPage.vue`'s email field was a
source-level read and is wrong. A live Chromium render (part of the outstanding-requirements
investigation's §5 pass) shows it does reproduce the same `UInput`-wrapper width collapse as every
other broken email-input site. Root cause, full 12-site count, and the correction of this doc's
own claim are in `DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` §Q.41. This also corrects
root `CLAUDE.md`'s claim (added in the later dropdown-width pass, §C) that `UInput`/`UTextarea`
"bake `w-full` into their own default theme" — true only for the inner slot, not the rendered
wrapper; `CLAUDE.md` has been corrected in place.
