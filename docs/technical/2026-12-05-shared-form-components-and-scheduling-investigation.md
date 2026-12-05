# Shared form components + scheduling: combined root-cause investigation (Spec A + Spec B)

**Status:** investigation only — no code changed. **Scope:** two linked bug specs (shared form primitives / patient registration; modal architecture / date-time pickers / appointment scheduling). No screenshots were attached to the original report; every "visually broken" claim below is either (a) confirmed from the Nuxt UI theme source / component source (cited), or (b) explicitly marked **UNVERIFIED — needs a live before/after screenshot** where source alone can't settle it.

**Cross-reference check:** `DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` and `RECONCILIATION_PROGRESS_LEDGER.md` were searched for prior coverage of this exact topic. The only hits are incidental — `RECONCILIATION_PROGRESS_LEDGER.md:388` and `:405` document a `PhoneInput` i18n-key / `libphonenumber-js` host-`node_modules` drift issue, unrelated to the layout/overlap bugs here. No existing doc covers modal footer clipping, DatePicker sizing, appointment default-time, or past-time validation. This is a new, non-duplicate doc.

---

## Executive summary

The single biggest surprise: **almost everything in Spec A already has a correct shared-component architecture in place.** `PhoneInput.vue` and `DatePicker.vue` are already the one-and-only implementations, already adopted everywhere a phone/date field exists (14 and dozens of consumers respectively — no duplicated inline implementations found anywhere). The bugs are not "build the shared component" bugs; they are **sizing/composition bugs inside the already-correct shared components and two call sites that forgot a utility class.** Spec B's modal-footer and native-dialog findings are more structural: one real architectural gap (`AppointmentModal.vue` doesn't follow the `ModuleConfirmModal.vue` height-capping pattern) and one real safety gap (appointment past-time/working-hours validation is 100% frontend-advisory, with `window.confirm()` as the only gate and no backend backstop, no audit trail).

---

## SPEC A

### 1. Phone number input — overlap / height mismatch

**Existing architecture (do not rebuild):** `frontend/app/components/shared/PhoneInput.vue` is the single shared phone component, built on `libphonenumber-js` (`AsYouType`, `parsePhoneNumberFromString`, `isValidPhoneNumber`). It already does: flag + dial-code leading slot, country search popover (`countryOptions`/`guessBrowserCountry` from `~/utils/countries`), E.164 emission when parseable (`parsePhoneNumberFromString(rawInput, country).number`), pass-through verbatim for legacy/unparseable values (never silently drops a real but unusual number), `watch(clinicCountry, ...)` that adopts the clinic's configured country **only while untouched** (`!rawInput.value`) — i.e. it already never overwrites a stored/typed value with the clinic default, and `syncFromModel()` re-derives the country from a `+`-prefixed E.164 value on load (preserves the stored country on edit, per the spec's requirement). RTL: `dir` prop is already wired through to the underlying `UInput`.

**Confirmed consumers (14, all already using `PhoneInput`, zero bare `type="tel"`/duplicated implementations found):**
- `backend/app/modules/patients/frontend/pages/patients/index.vue:504`
- `backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue`
- `backend/app/modules/patients_clinical/frontend/components/patient/EmergencyContactForm.vue:119`
- `backend/app/modules/patients_clinical/frontend/components/patient/LegalGuardianForm.vue:156`
- `backend/app/modules/contacts/frontend/pages/contacts/index.vue:276`
- `backend/app/modules/leads/frontend/components/leads/LeadEditModal.vue:266`
- `backend/app/modules/leads/frontend/components/leads/LeadConvertDrawer.vue:410`
- `backend/app/modules/purchase_orders/frontend/pages/procurement/suppliers/index.vue:149`
- `backend/app/modules/sms_gateway/frontend/components/SmsGatewaySettingsPage.vue:40`
- `backend/app/modules/whatsapp_kapso/frontend/components/KapsoSettingsPage.vue:176`
- `backend/app/modules/whatsapp_webhook/frontend/components/WebhookSettingsPage.vue:167`
- `backend/app/modules/documents/frontend/components/settings/DocumentsLetterheadPage.vue:117`
- `frontend/app/components/settings/pages/ClinicInfoPage.vue`
- `frontend/app/components/shared/PatientVisualSelector.vue`

No telephony/booking/public-facing form binds a phone field without it. **Correction to the original bug premise: there is no duplication to consolidate — the "authoritative shared component" the spec asks for already exists and is already universally adopted.**

**Confirmed root cause of the overlap (not a duplication problem — a sizing bug inside `PhoneInput.vue` itself):**
Nuxt UI's generated input theme (`frontend/.nuxt/ui/input.ts`, compound variant `leading: true, size: "md"` → `class: "ps-9"`) reserves a **fixed 36px** of start-padding for *any* `#leading` slot content, calibrated for a single icon glyph (`leadingIcon` is `size-5`, i.e. 20px). `PhoneInput.vue`'s `#leading` slot (lines ~177–197) instead renders a `UPopover` trigger containing a flag emoji + `gap-1` + the calling-code text (`tnum`, up to 4 digits for codes like `+961`/`+1264`) + `gap-1` + a `chevron-down` icon — comfortably 70–100px wide, 2–3× what the theme reserves. The typed/placeholder text therefore starts under or immediately adjacent to the country-code trigger, which is exactly the "overlap" symptom reported. This reproduces for every one of the 14 consumers above, not just patients — it is a component-level bug, confirmed from source (theme file + component template), not conjecture.

Height mismatch vs. sibling inputs: **UNVERIFIED without a live render** — `PhoneInput` renders through the same `UInput` base as every sibling text field and doesn't pass a different `size`, so there is no *source-confirmed* height discrepancy; this needs the before/after screenshot once a fix lands, but is plausibly a side-effect of the same leading-slot sizing issue making the control *look* uneven next to properly-proportioned siblings rather than an actual height delta.

**Backend contract (checked, not assumed):** `backend/app/modules/patients/models.py:42` — `phone: Mapped[str | None] = mapped_column(String(20))`, free text, no format constraint. `backend/app/modules/patients/schemas.py:31,47,64,87` — `phone: str | None = Field(default=None, max_length=20)`, **no validator, no E.164 enforcement anywhere in patients.** `PhoneInput.vue` already emits E.164 when parseable and passes through legacy values otherwise — it is strictly more disciplined than the backend requires, so no backend contract changes are needed to ship a `PhoneInput` fix; a *future* E.164-enforcement validator (if ever added) must stay backward-compatible with already-stored free-text values (do not add a strict regex validator without an explicit migration/backfill decision — out of scope here).

**Proposed fix (component-level, no new component needed):**
1. In `PhoneInput.vue`, stop relying on `UInput`'s generic `leading` theme padding. Either (a) measure/declare a wider `ps-*` via `UInput`'s own `:ui="{ leading: '...', base: '...' }"` override sized to the actual trigger content (worst case ~4-digit code + flag + chevron ≈ `ps-24`/`6rem`, verified against the widest real calling codes), or (b) stop using the `#leading` slot/absolute-overlay pattern entirely and compose `PhoneInput` as an explicit flex row — country-trigger button + a plain unstyled `<input>` sharing the same visual frame — so padding is never a guess. (b) is more robust long-term and sidesteps every future Nuxt UI theme change; (a) is the smaller diff.
2. Verify default country = clinic setting (already implemented) against an org-configurable Lebanon default — confirm `currentClinic.value?.settings?.country` is actually settable to `LB` in clinic settings (`ClinicInfoPage.vue`) and that a fresh clinic without a configured country falls back to `guessBrowserCountry() ?? 'US'` today (`PhoneInput.vue` line ~48) — **this fallback should become `'LB'` per the spec's "default country = Lebanon (org-configurable)" requirement**, not `'US'`.
3. No consumer migration needed — every consumer already uses the shared component. Ship the fix once, in `PhoneInput.vue`, and it propagates everywhere.

---

### 2. Patient identification field / patient reference number

**Confirmed from `backend/app/modules/patients/models.py`:**
- `national_id: Mapped[str | None] = mapped_column(String(50))` (line 54) — comment `# DNI/NIE/Passport`.
- `national_id_type: Mapped[str | None] = mapped_column(String(20))` (line 55) — `dni`, `nie`, `passport`.
- **No unique constraint or index on `national_id`/`national_id_type` anywhere in `__table_args__` (lines 155–168)** — duplicates are currently allowed at the DB level.
- `national_id` is **not** a cosmetic identity field only — `effective_billing_tax_id` (lines 87–98) falls back to `national_id` when `national_id_type != "passport"`, i.e. it doubles as the Spanish tax ID (NIF/NIE) printed on invoices. Moving it out of the primary create flow is safe (it's already optional, `str | None`), but it cannot be deprioritized as "just an ID field" in the detailed-profile proposal without preserving its role in `effective_billing_tax_id`/`has_complete_billing_info`.
- **The only backend-generated identifier is `id: Mapped[UUID]` (line 31).** There is no patient reference/code/number column, no sequence, nothing human-readable. **Confirmed: this does not exist today and would be new work** if the spec wants an immutable, human-facing patient number distinct from the national-ID field.

**Precedent to reuse (confirmed, not reinvented):** `backend/app/modules/billing/models.py:35` (`InvoiceSeries`) + `backend/app/modules/billing/service.py:165–192` — the exact "sequential unique reference generated safely under concurrency" pattern already solved in this codebase:
- Row-level lock: `.with_for_update()` (service.py:172) on the `InvoiceSeries` row before reading `current_number`, increment inside the same transaction (lines 187–192).
- DB-level backstop against races: `ix_invoices_clinic_number_unique` (partial, line ~200) and `ix_invoices_series_year_sequential_unique` (unique, line ~211) — belt-and-suspenders beyond the application-level lock.
- `UniqueConstraint("clinic_id", "prefix", name="uq_invoice_series_clinic_prefix")` (line 66) scopes the series per clinic.

**Proposed minimal design (not implemented):** a `PatientSequence`-shaped table scoped the same way (`clinic_id` or `organization_id` — product decision; billing scopes per-clinic, and patients already denormalize `organization_id` per clinic at write time per `patients/CLAUDE.md`, so either scope is mechanically available), locked with `.with_for_update()` exactly like `InvoiceSeriesService`, with a matching unique index as the concurrency backstop. Stamp it once at `PatientService.create_patient`, immutable thereafter (never editable, unlike `national_id` which a patient can correct). This is new work — no existing column or service does this — but it is a direct copy of an already-proven, already-tested pattern, not a new design.

**Proposal for the ID-document field:** move `national_id`/`national_id_type` out of the New Patient modal's primary 4-field block into the "detailed profile" (optional, filled in later) — consistent with it already being nullable end-to-end — and surface the new backend-generated patient reference (once built) as the primary human-facing identifier shown in list/detail headers instead.

---

### 3. Date picker — smaller than siblings

**Confirmed root cause, precisely:** `frontend/app/components/shared/DatePicker.vue` (lines 51–61) renders its trigger as a `UButton` (`color="neutral" variant="outline" icon="i-lucide-calendar"`), **not** a `UInput`. In Nuxt UI, `UInput`/`UTextarea`/`USelect` default to filling their container width (`"base": "w-full ..."` in the generated theme); `UButton` is content-sized — it has no `w-full` in its own default theme and sizes to its label text ("DD/MM/YYYY" or the current value). Placed in a `grid-cols-2` cell next to a full-width `UInput` sibling (exactly the New Patient modal's layout — `national_id` `UInput` beside `date_of_birth` `DatePicker`, `backend/app/modules/patients/frontend/pages/patients/index.vue:518–528`), the button visibly renders at its content width while the input fills the cell — this is the "visibly smaller" bug, confirmed from the Nuxt UI component defaults, not a guess.

**This bug is not unique to the patient form** — it reproduces at every `DatePicker` call site that doesn't explicitly add `class="w-full"`. Confirmed call sites **missing** the class (will show the same undersized rendering):
- `backend/app/modules/patients/frontend/pages/patients/index.vue:526` (New Patient — the reported bug)
- `backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue:308` (Edit Patient — same bug, not reported but present)
- `backend/app/modules/agenda/frontend/components/clinical/AppointmentModal.vue:782` (New/Edit Appointment — see Spec B §6)
- `backend/app/modules/lab_orders/frontend/pages/lab-orders/new.vue:170,173`
- `backend/app/modules/sistema_ts/frontend/components/SistemaTsSettingsPage.vue:374`
- `backend/app/modules/expenses/frontend/pages/expenses/index.vue:232`
- `backend/app/modules/schedules/frontend/components/settings/ClinicHoursPage.vue:229,232`
- `backend/app/modules/schedules/frontend/components/settings/ProfessionalSchedulesPage.vue:268,271`
- `backend/app/modules/reports/frontend/pages/reports/{organization,budgets,scheduling,billing}.vue` (date-range filters — lower-severity, not inside a dense form grid)
- `backend/app/modules/activity_journal/frontend/pages/journal/index.vue:197,201`

Call sites that **already** work around it with an explicit class (confirms the fix pattern, inconsistently applied):
- `frontend/app/components/shared/CollectAmountModal.vue:230` (`class="flex-1"`)
- `backend/app/modules/recalls/frontend/components/SetRecallModal.vue:242` (`class="w-full"`)
- `backend/app/modules/purchase_orders/frontend/pages/procurement/orders/index.vue:132` (`class="w-full"`)

**Proposed fix:** fix it once, inside `DatePicker.vue`, not at each of the 15+ call sites — give the `UButton` trigger `class="w-full"` (or `block w-full` + `justify-start` so the label left-aligns like an input instead of centering) as the component's own default, matching every sibling `UInput`/`USelect`. This also retroactively fixes every other listed consumer without touching them. Then, specifically for the patient DOB field (New *and* Edit), apply a `max-date="today"` constraint **at the call site only** (`patients/index.vue` and `PatientSectionEditModal.vue`), not as a global `DatePicker` prop — DOB is the only field in the current consumer list that should never accept a future date; `ClinicHoursPage`/`ProfessionalSchedulesPage` overrides and `reports` filters legitimately use future dates. `DatePicker.vue` does not currently expose a `max-date`/`min-date` prop at all (its `Props` interface, lines 10–19, is `modelValue`/`placeholder`/`disabled` only) — this is a small additive prop, not present today, needed for the DOB constraint and reusable later by any other caller needing a bound.

---

### 4. Notes textarea — under half width

**Confirmed root cause, exact line:** `backend/app/modules/patients/frontend/pages/patients/index.vue:531–535`:
```vue
<UTextarea
  v-model="newPatient.notes"
  :placeholder="t('patients.notes')"
  :rows="3"
/>
```
**No `class="w-full"`.** Checked every other `UTextarea` consumer in the codebase (18+ files: `AgentApprovalsPage.vue:191`, `lab-orders/new.vue:183`, `inventory/index.vue:596`, `purchase_orders/ratings/index.vue:122`, `purchase_orders/suppliers/index.vue:195`, `DocumentCreateModal.vue:140,146,170,177,200`, `contacts/index.vue:295`, `staff_tasks/tasks/index.vue:306`, etc.) — **every single one explicitly adds `class="w-full"`.** `UTextarea` does not default to full width any more than `UButton` does (same Nuxt UI sizing convention: form-input primitives need an explicit width class unless a parent flex/grid context stretches them, and this one sits in a bare `UFormField` with no stretch). This is the one call site in the entire codebase that forgot the class that is otherwise a 100%-consistent convention everywhere else `UTextarea` is used — not a grid-column-span bug (the Notes field isn't inside the 2-col grid wrapper at all; it's a direct sibling in `form.space-y-4`, so there's no competing grid-width constraint to fix — just the missing utility class).

**Proposed fix:** add `class="w-full"` to this one `UTextarea`. One-line fix, matches the established convention exactly.

---

### 5. Global form/modal consistency

The New Patient modal (`patients/index.vue:457–561`) already follows the "2-col desktop / 1-col mobile" pattern correctly at the structural level — `grid grid-cols-1 sm:grid-cols-2 gap-4` repeated for each field pair, `UFormField` + Nuxt UI primitives throughout, `UModal` → `#content` → `UCard` → `#header`/body/`#footer` shape. The deviations found are exactly the three isolated bugs above (§§1, 3, 4), not a structural pattern mismatch — this form is a good template for the 2-col convention once those three are fixed, and could itself serve as the "modal that already does this well" reference once patched (no better existing example was found with a denser field set than this one; shorter confirm-style modals like `ModuleConfirmModal.vue` don't exercise the same grid density).

---

## SPEC B

### 6. Appointment modal date/time pickers — undersized, inconsistent widths, duplicate clock icons

`backend/app/modules/agenda/frontend/components/clinical/AppointmentModal.vue:777–796`:
```vue
<div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
  <UFormField :label="t('appointments.date')" required>
    <DatePicker v-model="formDateModel" />                         <!-- line 782 -->
  </UFormField>
  <UFormField :label="t('appointments.startTime')" required>
    <UInput
      v-model="formData.startTime"
      type="time"
      :size="isMobile ? 'lg' : 'md'"
      icon="i-lucide-clock"                                        <!-- line 792 -->
      required
    />
  </UFormField>
</div>
```
- **Undersized/inconsistent widths:** same root cause as Spec A §3 — `DatePicker` (button, content-width) beside a full-width time `UInput`. Same fix (give `DatePicker.vue`'s trigger `w-full` by default) resolves this call site too, with zero changes needed here.
- **Duplicate clock icons — confirmed, not assumed:** the `UInput` explicitly passes `icon="i-lucide-clock"` (a *custom* leading icon), while `type="time"` is a native HTML input type — Chromium/Edge/Firefox render their own built-in time-picker affordance (a small clock-style icon + spinner) inside `<input type="time">` natively, independent of any Nuxt UI icon prop. The explicit `icon="i-lucide-clock"` therefore renders *in addition to* the browser's native time-input icon, producing two clock icons in the same field. There is no separate custom time-picker component in this codebase (checked — no `TimePicker.vue` exists); this is a native-`<input type="time">` + redundant custom icon prop collision, confirmed from the props passed at this exact line.

**Proposed fix:** drop `icon="i-lucide-clock"` from this `UInput` (the native control already signals "time" unambiguously) — or, if a consistent custom affordance across browsers matters more than native semantics, build a dedicated `TimePicker.vue` (mirroring `DatePicker.vue`'s `UPopover` + custom icon pattern) and stop using the browser-native `type="time"` entirely, which also fixes any remaining cross-browser inconsistency in how the native control renders. The cheaper fix (drop the redundant icon) ships immediately; the `TimePicker.vue` option is the more thorough one if the "9:00 AM rounded to next slot" (§9) and "past-time" (§10) logic ever need a custom picker UI (e.g. to visually disable past/outside-hours slots) rather than relying on post-hoc validation of a native `<input type="time">` value.

---

### 7. Modal footer clipping

**Confirmed correct pattern** (per the task's own prior-session note, verified in source): `frontend/app/components/settings/modules/ModuleConfirmModal.vue:140–146`:
```vue
<UModal :open="open" :dismissible="!loading" :ui="{ content: 'max-h-[85vh] flex flex-col' }" @update:open="...">
  <template #content>
    <UCard :ui="{ root: 'flex flex-col min-h-0', body: 'overflow-y-auto min-h-0' }">
      <template #header>...</template>
      ...
      <template #footer>...</template>
```
This caps the whole modal at 85% viewport height, makes the `UCard` a flex column so header and footer are fixed flex items, and lets only the `body` region (`min-h-0 overflow-y-auto`) scroll — footer is structurally guaranteed to stay inside the capped, visible area regardless of content length or viewport height.

**Confirmed broken pattern** in the reported modal — `backend/app/modules/agenda/frontend/components/clinical/AppointmentModal.vue:684–737`:
```vue
<UModal :open="open" :fullscreen="isMobile" @update:open="...">     <!-- no :ui, no height cap -->
  <template #content>
    <UCard :ui="{
      root: isMobile ? 'h-full flex flex-col' : 'sm:max-w-2xl',      <!-- desktop: no flex-col, no height cap -->
      body: isMobile ? 'flex-1 min-h-0 overflow-hidden p-0' : ''     <!-- desktop: empty -->
    }">
      <template #header>...</template>
      <div :class="isMobile ? 'h-full overflow-y-auto px-4 py-4' : 'max-h-[65vh] overflow-y-auto pe-1'">
        <form class="space-y-6">...</form>                          <!-- ad hoc inner scroll div, not UCard's own body -->
      </div>
      <template #footer>...</template>
```
On **desktop**, the outer `UModal` has no `:ui="{ content: ... }"` cap at all, and `UCard`'s `root` is just `'sm:max-w-2xl'` — not `flex flex-col`. The form's own `max-h-[65vh] overflow-y-auto` is applied to a plain inner `<div>`, not to `UCard`'s actual `body` slot region, so nothing structurally guarantees the sum of header height + that 65vh content + footer height stays inside the viewport. When the header wraps (e.g. a long patient name + the "open patient file" link button, lines 702–720) or the viewport is short, the footer can be pushed below the visible modal bounds — exactly the reported clipping, confirmed from the missing height-cap/flex-column wiring that `ModuleConfirmModal.vue` has and this component doesn't.

**Every other modal in the app not following the correct pattern:** searching for the "ad hoc inner scroll div" tell (`max-h-[NNvh] overflow-y-auto` applied to a plain wrapper div, rather than via `UCard`'s own `:ui.body`) — the real at-risk population, not every one of the 92 files using `UModal` (most are short confirm dialogs that never overflow and don't need the pattern at all):
- `backend/app/modules/agenda/frontend/components/clinical/AppointmentModal.vue` (reported)
- `backend/app/modules/billing/frontend/components/billing/InvoiceItemModal.vue`
- `backend/app/modules/billing/frontend/components/billing/NewInvoiceItemModal.vue`
- `backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue`
- `backend/app/modules/schedules/frontend/components/settings/ClinicHoursQuickModal.vue`
- `backend/app/modules/clinical_notes/frontend/components/TreatmentNoteButton.vue` and `backend/app/modules/odontogram/frontend/components/odontogram/ToothQuadrant.vue` — **flagged but not confirmed as modals**; matched the same grep signature, not individually read this pass.

Modals that **already** use the correct `max-h-[85vh] flex flex-col` / `flex flex-col min-h-0` + `overflow-y-auto min-h-0` pattern (reference implementations beyond `ModuleConfirmModal.vue`):
- `backend/app/modules/budget/frontend/components/budget/NewBudgetModal.vue`
- `frontend/app/components/shared/CollectAmountModal.vue`

**Proposed fix:** retrofit `AppointmentModal.vue`'s desktop branch to the `ModuleConfirmModal.vue` shape — `UModal :ui="{ content: 'max-h-[85vh] flex flex-col' }"`, `UCard :ui="{ root: 'flex flex-col min-h-0', body: 'overflow-y-auto min-h-0' }"`, move the form out of the ad hoc inner div and let `UCard`'s own `body` slot scroll. Repeat for the other 4 confirmed-ad-hoc modals. Given this is a recurring pattern mistake (6 independent occurrences), consider a thin wrapper (`ScrollableModalCard.vue` or similar) that bakes the correct `:ui` shape in once, so future modals can't regress to the ad hoc version — this is a judgment call for the implementer, not required by the spec.

---

### 8. Native browser dialogs

Full grep of `window.confirm(`/`confirm(`/`window.alert(`/`window.prompt(` across the entire frontend (16 call sites, zero `alert(`/`prompt(` found — only `confirm`):

| File:line | What it gates |
|---|---|
| `backend/app/modules/agenda/frontend/components/clinical/AppointmentModal.vue:561` | **"Outside working hours" override** — see §10, this is the exact call site the spec asked to verify |
| `backend/app/modules/billing/frontend/pages/invoices/[id]/index.vue:205` | Void invoice |
| `backend/app/modules/billing/frontend/pages/invoices/index.vue:179` | Delete invoice |
| `backend/app/modules/budget/frontend/pages/budgets/[id].vue:224` | Remove budget line item |
| `backend/app/modules/budget/frontend/pages/budgets/[id].vue:320` | Cancel budget |
| `backend/app/modules/budget/frontend/pages/budgets/[id].vue:380` | Resend budget |
| `backend/app/modules/budget/frontend/pages/budgets/index.vue:302` | Delete budget |
| `backend/app/modules/clinical_notes/frontend/components/AppointmentNotesPanel.vue:99` | Delete clinical note |
| `backend/app/modules/clinical_notes/frontend/components/DiagnosisNotesSidebar.vue:134` | Delete clinical note |
| `backend/app/modules/clinical_notes/frontend/components/PlanNotesTimeline.vue:162` | Delete clinical note |
| `backend/app/modules/clinical_notes/frontend/components/RecentNotesFeed.vue:176` | Delete clinical note |
| `backend/app/modules/clinical_notes/frontend/components/TreatmentNoteButton.vue:126` | Delete clinical note |
| `backend/app/modules/orthodontics/frontend/components/OrthoCaseSheet.vue:294` | Unlink treatment plan |
| `backend/app/modules/schedules/frontend/components/settings/ClinicHoursPage.vue:145` | Delete hours override |
| `backend/app/modules/schedules/frontend/components/settings/ProfessionalSchedulesPage.vue:166` | Delete hours override |
| `backend/app/modules/treatment_plan/frontend/components/treatment-plans/PlansListPanel.vue:69` | Delete treatment plan |
| `backend/app/modules/verifactu/frontend/pages/settings/verifactu/queue.vue:57` | Retry-all queue items |

**No shared confirm-dialog composable/component exists today** — searched for `useConfirm`/`ConfirmDialog*` across the whole frontend tree, zero matches. `ModuleConfirmModal.vue` (§7) is the closest existing reference implementation (variant-driven confirm modal with icon/title/message/force-checkbox/loading state), but it is purpose-built for module install/uninstall/upgrade/apply and not generically reusable as-is. **This needs new work**, not a swap to an existing shared component: a small generic `useConfirm()` composable (promise-based, `await confirm({ title, message, confirmColor, confirmLabel })` → boolean) backed by a single generic `ConfirmDialog.vue` mounted once at the app root, following the same `UModal`/`UCard` height-safe pattern as `ModuleConfirmModal.vue`. All 16 call sites above are candidates to migrate once it exists; the delete/void/cancel ones are strictly higher priority (destructive) than the agenda one (which is a working-hours warning, not a destructive action) for a consistent-UX pass, but the agenda one is higher priority than the rest from a *correctness* standpoint (see §10 — it currently has zero backend backstop).

---

### 9. Appointment default time hardcoded to 9:00 AM

**Confirmed, exact lines:** `backend/app/modules/agenda/frontend/components/clinical/AppointmentModal.vue:65` (`startTime: '09:00'` in the reactive `formData` initializer) and line 427 (`formData.startTime = '09:00'` in the create-mode reset branch, reached whenever `props.initialTime` isn't supplied). Both are literal strings — not computed from current time, clinic timezone, or scheduling interval.

**Existing infrastructure already covers exactly what's needed — confirmed, not missing:** `frontend/app/utils/wallClock.ts` exports `clinicNow(timeZone: string | null | undefined): Date`, which returns the current instant rendered in clinic-local wall-clock fields — and **agenda's own code already imports and uses it** elsewhere in the same module: `backend/app/modules/agenda/frontend/composables/useFreeSlots.ts:10,235` (`const now = clinicNow(availability.value?.timezone)`). There is no need to add a "clinic_zone_for"-style helper from scratch — `clinicNow()` is the existing equivalent and is one import away from this exact file.

A secondary, related finding: the date default (line 421, `formData.date = formatLocalDate(new Date())`) uses the **browser's** local `new Date()`, not `clinicNow()` — inconsistent with the module's own documented convention (`agenda/CLAUDE.md` "Gotchas": *"anything that shows an hour or buckets by day reads the clinic wall-clock via `parseWallClock()`/`clinicNow()`... never `new Date(iso).getHours()`/`toLocaleTimeString()`"*). Lower severity than the hardcoded time (a date-only default rarely crosses midnight-boundary in a way that matters), but worth fixing in the same pass for consistency.

**Proposed fix:** replace both `'09:00'` literals with a small helper — e.g. `nextSlotTime(clinicNow(tz), schedulingIntervalMinutes)` — that rounds `clinicNow(currentClinic.value?.timezone)` up to the clinic's configured scheduling interval (check whether `schedules`' `ClinicWeeklySchedule`/availability payload already exposes an interval value to reuse, or default to a sane constant like 15/30 min if not). This is additive logic on top of an already-imported helper, not new infrastructure.

---

### 10. Past-appointment prevention

**Confirmed: no backend past-time check exists anywhere in the agenda module.** `backend/app/modules/agenda/schemas.py` — `AppointmentCreate._validate_time_range` (lines 172–181) and `AppointmentUpdate._validate_time_range` (lines 196–209) validate **only** `end_time > start_time`. No comparison against "now" anywhere in `schemas.py`, `service.py`, or `router.py` (grepped for `now`/`past`/`future`/`working_hour`/`business_hour` — the only `datetime.now(UTC)` usages in `service.py` are for stamping audit columns like `current_status_since`/`changed_at`, not for validating the requested time against the present).

**Confirmed: the `window.confirm()` at `AppointmentModal.vue:561` is the *only* gate for "outside working hours" today, and it is advisory, not a security boundary.** Walking the full flow (`handleSave()`, lines 514–589): the frontend calls `scheduleAvailability.fetch(...)` (a **client-side, pre-submit** call into the `schedules` module's availability endpoint — `GET`, read-only), computes whether the requested slot falls in a closed range, and if so shows `window.confirm(t('schedules.availability.confirmOutside'))`. Clicking OK proceeds straight into `AppointmentCreate`/`POST` with **no extra flag, no override marker, nothing recorded** — the request is indistinguishable server-side from one that was always inside hours. This is structurally forced by the module boundary, not an oversight to casually "just fix" on the backend: `agenda/CLAUDE.md` is explicit that **"Schedules must NOT be a dependency... the data flow is one-way"** (schedules depends on agenda, never the reverse) — so `agenda`'s own create/update endpoints architecturally cannot call into `schedules` to re-validate working hours server-side without inverting the dependency graph, which the module's own docs forbid.

**Hard-failure vs. overridable-warning distinction:** none exists today for working-hours/past-time — there is exactly one tier (a frontend dialog), not two. For comparison, the thing that *does* have a hard-failure tier is booking conflicts (§11) — enforced at the DB level, unconditionally, no override path at all.

**Override audit trail:** confirmed absent. `backend/app/modules/activity_journal/*.py` has handlers for `appointment.scheduled`/`appointment.completed`/`appointment.cancelled`/`appointment.no_show` (via the event bus, `activity_journal/events.py:67`, `seed.py:94-108`), but nothing captures *that* a given `appointment.scheduled` event followed an outside-hours override — the event payload the agenda module publishes carries no such flag (checked `agenda/events.py` — not reproduced in full above, but the `window.confirm` path never sets anything on `AppointmentCreate` for this to carry).

**Proposed fix, two tiers (do not conflate them):**
1. **Past-time: should become a hard failure, server-side.** Add a `model_validator` to `AppointmentCreate` (and the relevant branch of `AppointmentUpdate`, for reschedules) rejecting `start_time` before "now" — this requires no dependency on `schedules` at all (it's a pure time comparison against the request's own clock/clinic timezone context, already available via `ctx.clinic`), so it doesn't violate the module-isolation rule. This closes a real gap: nothing stops a past-dated appointment via direct API/tool call today.
2. **Outside-working-hours: stays a frontend-only, overridable warning** (by design — it's workflow guidance, not a data-integrity rule, and a true server-side check would require the forbidden `agenda → schedules` dependency or an event-driven inversion that's out of scope for this fix). Replace `window.confirm()` with the new `useConfirm()` composable from §8 (consistent UX, not a correctness fix on its own), and — if an audit trail is wanted — add an optional `override_reason`/`outside_hours_override: bool` field to `AppointmentCreate`, stamped into the `appointment.scheduled` event payload, so `activity_journal` picks it up for free via its existing event-driven listener with no new polling/query path. This is new work (the field and the payload key don't exist today); it is not required to close the "does confirm() bypass validation" question (yes, it does, and it will continue to by design for working-hours specifically) but it is required if the product wants the override to be auditable, which the spec explicitly asks about.

---

### 11. Scheduling conflict/availability validation — inventory

**Confirmed already built, server-side, unconditional (no override, no bypass path) — do not rebuild:** two Postgres `EXCLUDE USING gist` constraints, migration `backend/app/modules/agenda/migrations/versions/ag_0007_booking_conflict_exclusion.py`:
- `excl_appointment_professional_overlap` — keyed on `professional_id` only, deliberately clinic-agnostic (ADR 0043 — a professional can't be double-booked across two clinics they belong to either).
- `excl_appointment_cabinet_overlap` — keyed on `(clinic_id, cabinet_id)`, `WHERE cabinet_id IS NOT NULL` (deferred-cabinet appointments are covered by the professional-level constraint as a backstop).
- Both exempt terminal statuses (`cancelled`/`completed`/`no_show`).
- `ck_appointment_end_after_start` — DB `CheckConstraint`, backed by the Pydantic validators in §10.
- Requires `btree_gist` (created in the migration; also via a `before_create` DDL hook in `models.py` for the test DB, per `agenda/CLAUDE.md`).

This fully confirms the spec's own note — "`ag_0007`, true overlap + cross-clinic + NULL-cabinet booking-conflict guards already exist" — current state matches exactly, verified from the migration file itself, not assumed from the changelog reference alone.

**What's validated where — full inventory:**

| Check | Server-side? | Mechanism | Override possible? |
|---|---|---|---|
| Professional double-booking (incl. cross-clinic) | **Yes, DB constraint** | `excl_appointment_professional_overlap` | No |
| Cabinet double-booking (same clinic) | **Yes, DB constraint** | `excl_appointment_cabinet_overlap` | No |
| `end_time > start_time` | **Yes, schema + DB** | Pydantic validator + `ck_appointment_end_after_start` | No |
| Past start time | **No** | — | N/A (nothing to override) |
| Working hours / cabinet-closed ranges | **Frontend only** | `scheduleAvailability.fetch()` + `window.confirm()` | Yes, unconditionally, unaudited |
| Holidays | **Frontend only**, via the same availability payload (`schedules` module's clinic-override ranges feed the same `ranges` the confirm-check reads) — not a separately-named check | Same as working hours | Same as working hours |
| Staff leave | **Not located** — no `staff_leave`/`leave` model found in `schedules` or `staff_attendance`; `backend/app/modules/schedules/models.py` has clinic/professional weekly schedules + overrides, no distinct "leave" concept to check against. **Flagged as a genuine gap or a terminology mismatch to confirm with product** (professional-level schedule overrides may already *be* how leave is modeled — not independently verified this pass). |

**Conclusion for §11:** the *conflict* half (overlap/cabinet/cross-clinic) is complete, correct, and already DB-enforced — exactly as the spec's own precedent note expected. The *advisory* half (hours/holidays) is real but intentionally soft today, and the real gap is specifically past-time (§10 fix #1), not conflict detection.

---

## Combined, dependency-ordered implementation plan

Ordered so each shared-component fix lands before anything that depends on its corrected behavior; independent tracks (A vs. B-specific) can run in parallel.

1. **`frontend/app/components/shared/DatePicker.vue`** — add `w-full` (or `block w-full justify-start`) to the trigger `UButton`; add optional `maxDate`/`minDate` props. *(Fixes §3 and §6 at every consumer in one change — do this first, it's the highest-leverage single fix in the whole report.)*
2. **`frontend/app/components/shared/PhoneInput.vue`** — fix leading-slot padding (either `UInput :ui` override sized to the real trigger width, or recompose without the `#leading` slot); change the no-clinic-country fallback from `'US'` to `'LB'`. *(Fixes §1 at every consumer in one change.)*
3. **`backend/app/modules/patients/frontend/pages/patients/index.vue`** — add `class="w-full"` to the Notes `UTextarea` (§4); apply `max-date="today"` to the DOB `DatePicker` call site (§3, depends on step 1's new prop); move `national_id`/`national_id_type` fields out of the primary create grid into the detailed-profile surface (§2, product-sequencing decision, not blocked on anything above).
4. **`backend/app/modules/patients/frontend/components/patient/PatientSectionEditModal.vue:308`** — same DOB `max-date="today"` treatment for Edit Patient (depends on step 1).
5. **New shared component: `useConfirm()` + `ConfirmDialog.vue`** (§8), built on the height-safe `UModal`/`UCard` pattern from `ModuleConfirmModal.vue` (§7). No dependency on steps 1–4.
6. **`backend/app/modules/agenda/frontend/components/clinical/AppointmentModal.vue`** — (a) retrofit the desktop `UModal`/`UCard` wiring to the `max-h-[85vh] flex flex-col` / `flex flex-col min-h-0` + `overflow-y-auto min-h-0` pattern (§7); (b) drop the redundant `icon="i-lucide-clock"` from the time `UInput` (§6); (c) replace the hardcoded `'09:00'` defaults with `clinicNow()` rounded to the next scheduling interval (§9), and switch the date default from `new Date()` to `clinicNow()` for consistency; (d) replace `window.confirm(...)` at line 561 with the new `useConfirm()` from step 5. (b)–(d) are independent of each other; (a) is independent of all three.
7. **`backend/app/modules/agenda/schemas.py`** — add the server-side past-time rejection to `AppointmentCreate`/`AppointmentUpdate` (§10, fix #1). Independent of everything above; highest-priority *correctness* fix in Spec B since it's the one actual data-integrity gap found.
8. **Remaining `window.confirm()` call sites** (§8's table, 15 more beyond AppointmentModal) — migrate to `useConfirm()` once step 5 exists. Lower urgency than step 7, cosmetic/UX-consistency rather than correctness.
9. **Remaining ad hoc-scroll modals** (`InvoiceItemModal.vue`, `NewInvoiceItemModal.vue`, `PatientSectionEditModal.vue`, `ClinicHoursQuickModal.vue`, + verify `TreatmentNoteButton.vue`/`ToothQuadrant.vue`) — retrofit to the step-6(a) pattern once it's proven out on `AppointmentModal.vue`.
10. **New backend work, larger scope, product decision needed first:** patient reference-number sequence (§2), modeled directly on `InvoiceSeries`/`InvoiceSeriesService` (`billing/models.py:35`, `billing/service.py:165-192`) — clinic- or org-scoped `.with_for_update()` counter + unique-index backstop. Not blocked on any of the above; sequence relative to the rest is a product-priority call, not a technical dependency.
11. **Not recommended as part of this pass, flagged only:** a real server-side working-hours/holiday check for agenda would require either inverting the `agenda`/`schedules` dependency (forbidden by `agenda/CLAUDE.md` today) or an event-driven redesign (e.g. `schedules` publishes availability snapshots agenda can check without an import) — this is an architecture decision (ADR-worthy), out of scope for a bug-fix pass, and should **not** be bundled into step 7's past-time fix, which is a much smaller, self-contained change.

## Explicitly unverifiable (no screenshot, source alone can't settle)

- `PhoneInput`'s "inconsistent height vs other inputs" claim — plausible but not source-confirmed; likely a visual side-effect of the overlap bug rather than an actual height delta, since no `size` divergence from sibling inputs was found.
- Any claim that the *visual severity* of the DatePicker/Notes/overlap bugs matches the user's description exactly (e.g. "half width," "overlap") rather than a milder version of the same root cause — the root causes are confirmed from source; their exact visual magnitude needs a live render.
- Whether "staff leave" (§11) is a true gap or just absent terminology for something `schedules`' professional-override model already covers — needs a product/eng conversation, not more grepping.
