// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { readFileSync, readdirSync, existsSync } from 'node:fs'
import { resolve } from 'node:path'

/**
 * Key-parity guard for every locale file in the app (host + module
 * layers). Each non-English locale must expose exactly the same key set
 * as its `en.json` counterpart — no missing keys (English would leak
 * through `fallbackLocale`) and no orphans (dead translations that
 * drift silently, the problem documented in #126).
 *
 * Beyond keys, every translated string must keep the same `{placeholder}`
 * names as the English source, and pluralized keys (` | `-separated) must
 * stay pluralized: a locale may need MORE forms than English (Polish has
 * more, wired up via pluralRules in i18n.config.ts), but a pipe in a
 * non-plural key would render literally, so those must stay single.
 *
 * Overlay locales (e.g. `pt-BR.json`, #509) are host-only deltas
 * that fall back to base locale (`pt`).
 *
 * Runs in plain Node on purpose: it reads JSON straight off the
 * repository tree, so no Nuxt context (and no module-layer bootstrap)
 * is required.
 *
 * Host locales: when a new one ships, it joins automatically — drop the
 * file next to the others and this test holds it to full parity (modulo
 * the named per-feature exceptions below). Overlay locales use a
 * region-tagged filename (`xx-YY.json`).
 *
 * Module layers only actively translate en/ar/fr (root CLAUDE.md's
 * "Code style" section, corrected 2026-12-22) — every other module-level
 * locale file is legacy/unmaintained and exempted from this check
 * (`MAINTAINED_LOCALE_CODES` below), not held to full parity.
 */

const HOST_LOCALES = resolve(__dirname, '../../i18n/locales')

// In Docker the module layers are mounted at /module_layers; outside
// Docker they live at ../../backend/app/modules relative to this file.
const MODULES_ROOT = existsSync('/module_layers')
  ? '/module_layers'
  : resolve(__dirname, '../../../backend/app/modules')

/** Host-only overlay locales. */
const OVERLAY_LOCALES = new Set(['pt-BR.json'])

/**
 * The only locales module layers actively translate (root CLAUDE.md's
 * "Code style" section, corrected 2026-12-22): English, Arabic, French.
 * Every other module-level locale file (es/de/it/pt/pt-BR/pl/hu/ta/te/hi)
 * is legacy/unmaintained and allowed to drift — a key missing there falls
 * back to English (`fallbackLocale: 'en'`) by design, not a bug. Extracted
 * from a filename in either shape this suite already handles: `xx.json`
 * or `prefix-xx.json`/`prefix-xx-YY.json`.
 */
const MAINTAINED_LOCALE_CODES = new Set(['en', 'ar', 'fr'])

function localeCodeOf(file: string): string {
  const hyphenated = file.match(/-([a-z]{2})(?:-[A-Z]{2})?\.json$/)
  if (hyphenated) return hyphenated[1]
  return file.replace(/\.json$/, '').split('-')[0]
}

/**
 * Keys shipped in only a subset of locales, pending translator review for
 * the rest. A deliberately narrow, named exception — NOT a general escape
 * hatch: it widens the missing-key check for exactly these (file, key)
 * pairs and nothing else, so every other key in every other locale still
 * holds full parity. Delete an entry once its translation lands.
 */
// 2026-11-17: settings.modules.restart.statusUnknown shipped in en/ar/fr
// only (#startup-perf). 2026-11-19: the Settings → Modules bulk-select /
// apply-flow / filter UI added a further batch of settings.modules keys,
// also en/ar/fr only — translator review pending for the rest on both.
// 2026-11-19 (same day, second batch): the business-category filter and
// the install/uninstall/upgrade/apply progress-verb labels shipped in
// en/es only — translator review pending for the rest, same mechanism.
const MODULES_PARTIAL_KEYS = new Set([
  // GitHub #148 (DF-147): distinguish a genuine no-op install/upgrade
  // from a real schedule, and surface a stale-list warning separately
  // from a rejected mutation.
  'settings.modules.toasts.noChanges',
  'settings.modules.toasts.staleList',
  'settings.modules.restart.statusUnknown',
  'settings.modules.restart.inProgressDetail',
  'settings.modules.filterInstallStatus',
  'settings.modules.filterCategory',
  'settings.modules.filterBusinessCategory',
  'settings.modules.installStatus.installed',
  'settings.modules.installStatus.notInstalled',
  'settings.modules.businessCategory.clinical',
  'settings.modules.businessCategory.patients',
  'settings.modules.businessCategory.scheduling',
  'settings.modules.businessCategory.billing',
  'settings.modules.businessCategory.accounting',
  'settings.modules.businessCategory.compliance',
  'settings.modules.businessCategory.procurement',
  'settings.modules.businessCategory.communications',
  'settings.modules.businessCategory.documents',
  'settings.modules.businessCategory.platform',
  // GitHub #207: six new overlapping category filters (Financial, AI,
  // Imaging, Analytics, Staff, Integrations) plus the "+N" badge
  // disclosure — shipped en/ar/fr only (the three actively maintained
  // locales), same mechanism as the original ten categories just above.
  'settings.modules.businessCategory.financial',
  'settings.modules.businessCategory.ai',
  'settings.modules.businessCategory.imaging',
  'settings.modules.businessCategory.analytics',
  'settings.modules.businessCategory.staff',
  'settings.modules.businessCategory.integrations',
  'settings.modules.businessCategoryMore',
  // GitHub #149: the "mount incomplete" warning toast shipped en/ar/fr
  // only, same as statusUnknown/inProgressDetail above — never
  // registered here when #149 landed.
  'settings.modules.restart.mountIncomplete',
  'settings.modules.actions.installing',
  'settings.modules.actions.uninstalling',
  'settings.modules.actions.upgrading',
  'settings.modules.actions.applying',
  'settings.modules.bulk.selectOne',
  'settings.modules.bulk.selectAll',
  'settings.modules.bulk.deselectAll',
  'settings.modules.bulk.selectedCount',
  'settings.modules.bulk.install',
  'settings.modules.bulk.uninstall',
  'settings.modules.bulk.clear',
  'settings.modules.bulk.targetsHeading',
  'settings.modules.confirmBulkInstall.title',
  'settings.modules.confirmBulkInstall.message',
  'settings.modules.confirmBulkUninstall.title',
  'settings.modules.confirmBulkUninstall.message',
  'settings.modules.toasts.bulkPartial'
])

// 2026-11-19: the DatePicker/DateRangePicker shared components (date
// picker investigation, phase 1) shipped en/es/ar/fr only — translator
// review pending for the rest.
const DATE_PICKER_PARTIAL_KEYS = new Set([
  'shared.datePicker.placeholder',
  'shared.datePicker.clear',
  'shared.datePicker.today',
  'shared.dateRangePicker.placeholder',
  'shared.dateRangePicker.clear'
])

// 2026-11-19: self-service password recovery (forgot/reset-password
// pages + the login "Forgot password?" link) shipped en/ar/fr only —
// translator review pending for the rest.
const PASSWORD_RECOVERY_PARTIAL_KEYS = new Set([
  'auth.forgotPasswordLink',
  'auth.backToLogin',
  'auth.forgotPasswordTitle',
  'auth.forgotPasswordSubtitle',
  'auth.forgotPasswordSubmit',
  'auth.genericRecoveryMessage',
  'auth.resetPasswordTitle',
  'auth.resetPasswordSubtitle',
  'auth.resetPasswordSubmit',
  'auth.resetPasswordSuccess',
  'auth.resetPasswordInvalidToken',
  'auth.resetPasswordError'
])

function union(...sets: Set<string>[]): Set<string> {
  return new Set(sets.flatMap(s => [...s]))
}

// 2026-11-20: a UI-polish pass (MonthPickerDropdown promoted to a shared
// host component, budget-expiry day-count suffix) shipped en/ar/fr only —
// translator review pending for the rest.
const NOV20_HOST_UI_POLISH_KEYS = new Set([
  'common.thisMonth',
  'budget.settings.expiry.days'
])

// Clinic logo upload (setup + settings pages, LogoUpload shared component)
// and the PhoneInput shared component with country picker — both shipped
// en/ar/fr only, repo-wide. Discovered missing from every other locale's
// exception list while closing out a Phase 1 regression pass (the
// locale-parity suite had never actually been run against these two
// features) — translator review pending for the rest, same mechanism as
// every other partial-translation batch above.
const LOGO_AND_PHONE_INPUT_PARTIAL_KEYS = new Set([
  'setup.logo',
  'setup.logoHelp',
  'settings.logo',
  'settings.logoHelp',
  'shared.logoUpload.choose',
  'shared.phoneInput.placeholder',
  'shared.phoneInput.selectCountry',
  'shared.phoneInput.searchCountry',
  'odontogram.tooltip.showMore',
  'odontogram.tooltip.showLess',
  'odontogram.multiTooth.generic.label'
])

// 2026-11-29: B34 (Phase 1 reconciliation) added four new patient-facing
// notification types — en/ar/fr only, translator review pending for the
// rest, same mechanism as every other partial-translation batch above.
const B34_NOTIFICATION_TYPES_KEYS = new Set([
  'notifications.types.prescription_issued',
  'notifications.types.prescription_issued_desc',
  'notifications.types.payment_recorded',
  'notifications.types.payment_recorded_desc',
  'notifications.types.credit_note_issued',
  'notifications.types.credit_note_issued_desc',
  'notifications.types.treatment_completed',
  'notifications.types.treatment_completed_desc'
])

// 2026-11-29: Phase 4 Batch 5 (clinic switcher) shipped en/ar/fr only —
// translator review pending for the rest, same mechanism as every other
// partial-translation batch above.
const BATCH5_CLINIC_SWITCHER_KEYS = new Set([
  'nav.switchClinic',
  'settings.clinicSwitchError'
])

// 2026-11-30: B19 (custom-role management UI) extended the existing
// settings.roles object with the new management-UI strings, shipped
// en/ar/fr only — same partial-translation mechanism as every batch above.
const B19_ROLE_MANAGEMENT_KEYS = new Set([
  'settings.roles.title',
  'settings.roles.description',
  'settings.roles.newRole',
  'settings.roles.editRole',
  'settings.roles.deleteRole',
  'settings.roles.deleteConfirm',
  'settings.roles.permissions',
  'settings.roles.permissionCount',
  'settings.roles.system',
  'settings.roles.custom',
  'settings.roles.overrides',
  'settings.roles.overridesTitle',
  'settings.roles.overridesHelp',
  'settings.roles.created',
  'settings.roles.saved',
  'settings.roles.deleted',
  'settings.roles.errors.fetchFailed',
  'settings.roles.errors.saveFailed',
  'settings.roles.errors.deleteFailed',
  'common.description'
])

// 2026-12-03: Phase 4 Batch 6 (department-scope picker on RolesPage.vue)
// and Batch 10 (organization membership management UI) both shipped
// en/ar/fr only, same partial-translation mechanism as every batch above.
// Also covers reports.organization.* (the pre-existing Batch 10 minimal-cut
// org billing report page), which had never been registered here either —
// found while closing out this same session's regression pass.
const BATCH6_AND_10_ORGANIZATION_KEYS = new Set([
  'settings.roles.clinicWide',
  'settings.roles.departmentScopeHelp',
  // GitHub #144 (DF-143): department-scoped role confinement in the
  // user create/edit forms — same en/ar/fr-only shipping convention.
  'settings.departmentScopedRoleDisabledHelp',
  'settings.roleDepartmentMismatch',
  'settings.errors.loadRoles',
  'settings.organization.title',
  'settings.organization.description',
  'settings.organization.newMember',
  'settings.organization.role',
  'settings.organization.removeMember',
  'settings.organization.removeConfirm',
  'settings.organization.noOrganization',
  'settings.organization.accessDenied',
  'settings.organization.noMembers',
  // GitHub #146: translated org-member role labels/descriptions.
  'settings.organization.roleName.org_admin',
  'settings.organization.roleName.org_reporting_viewer',
  'settings.organization.roleDescription.org_admin',
  'settings.organization.roleDescription.org_reporting_viewer',
  'settings.organization.added',
  'settings.organization.saved',
  'settings.organization.removed',
  'settings.organization.errors.fetchFailed',
  'settings.organization.errors.addFailed',
  'settings.organization.errors.saveFailed',
  'settings.organization.errors.removeFailed',
  'common.department',
  'reports.organization.title',
  'reports.organization.description',
  'reports.organization.byClinic',
  'reports.organization.clinic',
  'reports.organization.noClinics',
  'reports.organization.noOrganization'
])

// GitHub #137 (DF-136): explicit unset-state prompts for three
// previously placeholder-less selects (patient ID type, alcohol
// history, organization secondary currency) — en/ar/fr only, same
// convention as every set in this file.
const DF137_DROPDOWN_UNSET_STATE_KEYS = new Set([
  'patients.nationalIdTypeSelect',
  'patients.medicalHistory.alcohol.notRecorded',
  'settings.organizationFinancial.secondaryCurrencyPlaceholder'
])

// Phase 4 Batch 4 (DepartmentsPage.vue) shipped en/ar/fr only — never
// registered here either. Found alongside the Batch 6/10 gap above
// while closing out this session's regression pass.
const BATCH4_DEPARTMENTS_KEYS = new Set([
  'settings.departments.title',
  'settings.departments.description',
  'settings.departments.newDepartment',
  'settings.departments.editDepartment',
  'settings.departments.deleteDepartment',
  'settings.departments.deleteConfirm',
  'settings.departments.memberCount',
  'settings.departments.noDepartments',
  'settings.departments.unassigned',
  'settings.departments.created',
  'settings.departments.saved',
  'settings.departments.deleted',
  'settings.departments.errors.fetchFailed',
  'settings.departments.errors.saveFailed',
  'settings.departments.errors.deleteFailed'
])

// Phase 4 Batch 3 (PatientLocationAccess cross-location sharing UI)
// shipped en/ar/fr only — same mechanism, found the same way.
const BATCH3_SHARED_LOCATIONS_KEYS = new Set([
  'patients.sharedLocations.title',
  'patients.sharedLocations.description',
  'patients.sharedLocations.grant',
  'patients.sharedLocations.grantModalTitle',
  'patients.sharedLocations.searchLabel',
  'patients.sharedLocations.searchPlaceholder',
  'patients.sharedLocations.noResults',
  'patients.sharedLocations.scopeLabel',
  'patients.sharedLocations.scopeTreatment',
  'patients.sharedLocations.scopeReadOnly',
  'patients.sharedLocations.revoke',
  'patients.sharedLocations.empty',
  'patients.sharedLocations.granted',
  'patients.sharedLocations.revoked',
  'patients.sharedLocations.errors.fetchFailed',
  'patients.sharedLocations.errors.grantFailed',
  'patients.sharedLocations.errors.revokeFailed',
  'patients.sharedLocations.errors.alreadyGranted'
])

// 2026-12-05: B12 (agent-approval queue settings page) and B18
// (centralized branding config, clinic brand_color) shipped en/ar/fr
// only — translator review pending for the rest, same mechanism as
// every other partial-translation batch above.
const B12_AGENT_APPROVALS_AND_B18_BRAND_COLOR_KEYS = new Set([
  'settings.brandColor',
  'settings.brandColorHelp',
  // GitHub #151 (DF-150): neutral "pick a color" affordance for the
  // unset state, replacing a bare `<input type="color">` whose browser
  // default (black) was indistinguishable from a deliberately-chosen
  // black accent.
  'settings.brandColorPick',
  // GitHub #152/#153: preset swatch picker + inline hex validation.
  'settings.brandColorInvalid',
  'settings.brandColorPresets.sky',
  'settings.brandColorPresets.violet',
  'settings.brandColorPresets.emerald',
  'settings.brandColorPresets.amber',
  'settings.brandColorPresets.rose',
  'settings.brandColorPresets.slate',
  'settings.agentApprovals.title',
  'settings.agentApprovals.description',
  'settings.agentApprovals.empty',
  'settings.agentApprovals.approve',
  'settings.agentApprovals.reject',
  'settings.agentApprovals.approved',
  'settings.agentApprovals.rejected',
  'settings.agentApprovals.executed',
  'settings.agentApprovals.failedAfterApproval',
  'settings.agentApprovals.reviewNotes',
  'settings.agentApprovals.notesOptional',
  'settings.agentApprovals.status.pending',
  'settings.agentApprovals.status.approved',
  'settings.agentApprovals.status.rejected',
  'settings.agentApprovals.status.executed',
  'settings.agentApprovals.status.failed',
  'settings.agentApprovals.errors.fetchFailed',
  'settings.agentApprovals.errors.approveFailed',
  'settings.agentApprovals.errors.rejectFailed'
])

// 2026-12-05: Phase 5 "Quiet hours" shipped en/ar/fr only — translator
// review pending for the rest, same mechanism as every other
// partial-translation batch above.
const QUIET_HOURS_KEYS = new Set([
  'notifications.quietHours.cardTitle',
  'notifications.quietHours.cardDescription',
  'notifications.quietHours.enableLabel',
  'notifications.quietHours.enableHelp',
  'notifications.quietHours.start',
  'notifications.quietHours.end'
])

// 2026-12-05: SUB-B "email verification lifecycle" shipped en/ar/fr only
// (explicit instruction: no hand-translation into any other locale for
// this batch, es included) — translator review pending for the rest.
const EMAIL_VERIFICATION_KEYS = new Set([
  'auth.verifyEmailTitle',
  'auth.verifyEmailVerifying',
  'auth.verifyEmailSuccess',
  'auth.verifyEmailInvalidToken',
  'auth.verifyEmailError',
  'auth.verifyEmailBannerText',
  'auth.verifyEmailResend',
  'auth.verifyEmailResendSuccess',
  'auth.verifyEmailResendError',
  'auth.verifyEmailGoToApp'
])

// 2026-12-05: B24 "unified cross-channel integration health view"
// shipped en/ar/fr only — translator review pending for the rest, same
// mechanism as every other partial-translation batch above.
const INTEGRATION_HEALTH_KEYS = new Set([
  'settings.integrationHealth.title',
  'settings.integrationHealth.description',
  'settings.integrationHealth.empty',
  // GitHub #35 (DF-34): added to distinguish "never loaded"/"load
  // failed"/"stale" from a genuine empty state — en/ar/fr only, same
  // partial-translation mechanism as the rest of this batch.
  'settings.integrationHealth.loadFailed',
  'settings.integrationHealth.stale',
  'settings.integrationHealth.never',
  'settings.integrationHealth.lastActivity',
  'settings.integrationHealth.state.ok',
  'settings.integrationHealth.state.degraded',
  'settings.integrationHealth.state.not_configured',
  'settings.integrationHealth.state.error',
  'settings.integrationHealth.errors.fetchFailed',
  // GitHub #112 (DF-111): channel title / reason_code description /
  // count-badge label translation — en/ar/fr only, same mechanism as
  // the rest of this set.
  'settings.integrationHealth.channel.email',
  'settings.integrationHealth.channel.whatsapp',
  'settings.integrationHealth.channel.sms',
  'settings.integrationHealth.channel.telephony',
  'settings.integrationHealth.channel.calendar',
  'settings.integrationHealth.channel.copilot',
  'settings.integrationHealth.reasons.email_not_configured',
  'settings.integrationHealth.reasons.email_failed_none_sent',
  'settings.integrationHealth.reasons.email_degraded_failures',
  'settings.integrationHealth.reasons.email_degraded_unverified',
  'settings.integrationHealth.reasons.email_ok',
  'settings.integrationHealth.reasons.telephony_not_configured',
  'settings.integrationHealth.reasons.telephony_ok_no_calls_yet',
  'settings.integrationHealth.reasons.telephony_ok_calls_logged',
  'settings.integrationHealth.reasons.calendar_not_configured',
  'settings.integrationHealth.reasons.calendar_error_none_connected',
  'settings.integrationHealth.reasons.calendar_degraded_some_errored',
  'settings.integrationHealth.reasons.calendar_ok',
  'settings.integrationHealth.reasons.copilot_not_configured',
  'settings.integrationHealth.reasons.copilot_degraded_usage_sync_failed',
  'settings.integrationHealth.reasons.copilot_ok',
  'settings.integrationHealth.reasons.sms_not_configured',
  'settings.integrationHealth.reasons.sms_degraded_failures',
  'settings.integrationHealth.reasons.sms_ok',
  'settings.integrationHealth.reasons.integration_health_check_failed',
  'settings.integrationHealth.counts.sent',
  'settings.integrationHealth.counts.failed',
  'settings.integrationHealth.counts.needs_manual_review',
  'settings.integrationHealth.counts.delivered',
  'settings.integrationHealth.counts.queued',
  'settings.integrationHealth.counts.sending',
  'settings.integrationHealth.counts.simulated',
  'settings.integrationHealth.counts.skipped',
  'settings.integrationHealth.counts.read',
  'settings.integrationHealth.counts.delivery_failed',
  'settings.integrationHealth.counts.bounced',
  'settings.integrationHealth.counts.complained',
  'settings.integrationHealth.counts.ringing',
  'settings.integrationHealth.counts.answered',
  'settings.integrationHealth.counts.ended',
  'settings.integrationHealth.counts.missed',
  'settings.integrationHealth.counts.connected',
  'settings.integrationHealth.counts.error',
  'settings.integrationHealth.counts.disconnected'
])

// 2026-12-08: patient CSV/Excel import hardening (Tasks 4/9/10/11) shipped
// the column-mapping UI and import-history panel
// (patients.import.mapping.*, patients.import.history.*) in en/ar/fr/es —
// translator review pending for the rest.
const PATIENT_IMPORT_UI_KEYS = new Set([
  'patients.import.mapping.title',
  'patients.import.mapping.description',
  'patients.import.mapping.ignore',
  'patients.import.mapping.confirm',
  'patients.import.mapping.fields.first_name',
  'patients.import.mapping.fields.last_name',
  'patients.import.mapping.fields.full_name',
  'patients.import.mapping.fields.phone',
  'patients.import.mapping.fields.email',
  'patients.import.mapping.fields.date_of_birth',
  'patients.import.mapping.fields.notes',
  'patients.import.mapping.fields.do_not_contact',
  'patients.import.mapping.fields.national_id',
  'patients.import.mapping.fields.national_id_type',
  'patients.import.mapping.fields.billing_name',
  'patients.import.mapping.fields.billing_tax_id',
  'patients.import.history.title',
  'patients.import.history.loading',
  'patients.import.history.empty',
  'patients.import.history.date',
  'patients.import.history.source',
  'patients.import.history.total',
  'patients.import.history.created',
  'patients.import.history.skipped',
  'patients.import.history.errors'
])

// 2026-12-08: Excel (.xlsx) patient import (Task 15 of the same plan)
// shipped its one new UI string — the numeric-typed-phone-cell ambiguity
// warning — in en/ar/fr/es, same as PATIENT_IMPORT_UI_KEYS above.
// Translator review pending for the rest.
const PATIENT_XLSX_IMPORT_KEYS = new Set([
  'patients.import.report.phoneWarningsTitle',
  'patients.import.report.phoneWarningsHint'
])

// Same batch's duplicate-review-not-rejection confirm dialog (manual patient
// creation, Task 9) shipped en/ar/fr only this time (es not included) —
// translator review pending for the rest.
const PATIENT_DUPLICATE_REVIEW_KEYS = new Set([
  'patients.duplicateFound',
  'patients.duplicateWarning',
  'patients.createAnyway'
])

// Pre-existing gap, found while confirming the full locale-parity suite
// passes for the batch above: the 2026-12-06 "sync en/fr/ar strings"
// commit (confirm-dialog migration's discardChanges + patient
// quick-create's nationalIdMovedHint) shipped en/ar/fr only and was never
// registered here — translator review pending for the rest (es included).
const DEC06_CONFIRM_DIALOG_SYNC_KEYS = new Set([
  'common.discardChanges',
  'patients.nationalIdMovedHint'
])

// GitHub #85 (DF-84): the new delivery_failed log-status label shipped
// en/ar/fr only — translator review pending for the rest, same mechanism
// as every other partial-translation batch above.
const DF84_DELIVERY_FAILED_KEYS = new Set(['notifications.logsPage.status.delivery_failed'])

// GitHub #105 (DF-104 follow-up, 2026-12-19): patient_timeline's event
// titles were hardcoded Spanish text with no i18n at all; fixed to render
// via frontend i18n keys under patients.timeline.titles.* (en/ar/fr fully
// translated). The secondary locales below have no translator review
// scheduled for this batch yet, same mechanism as every other partial-
// translation batch in this file.
const DF105_PATIENT_TIMELINE_TITLES_KEYS = new Set(['patients.timeline.titles.appointmentScheduled', 'patients.timeline.titles.appointmentScheduledGeneric', 'patients.timeline.titles.appointmentCompleted', 'patients.timeline.titles.appointmentCompletedGeneric', 'patients.timeline.titles.appointmentCancelled', 'patients.timeline.titles.appointmentCancelledGeneric', 'patients.timeline.titles.appointmentNoShow', 'patients.timeline.titles.appointmentNoShowGeneric', 'patients.timeline.titles.appointmentConfirmed', 'patients.timeline.titles.appointmentConfirmedGeneric', 'patients.timeline.titles.appointmentCheckedIn', 'patients.timeline.titles.appointmentCheckedInGeneric', 'patients.timeline.titles.appointmentInTreatment', 'patients.timeline.titles.appointmentInTreatmentGeneric', 'patients.timeline.titles.treatmentPerformed', 'patients.timeline.titles.treatmentPerformedGeneric', 'patients.timeline.titles.planCreated', 'patients.timeline.titles.planCreatedGeneric', 'patients.timeline.titles.planItemCompleted', 'patients.timeline.titles.planItemCompletedGeneric', 'patients.timeline.titles.budgetSent', 'patients.timeline.titles.budgetSentGeneric', 'patients.timeline.titles.budgetAccepted', 'patients.timeline.titles.budgetAcceptedGeneric', 'patients.timeline.titles.budgetRejected', 'patients.timeline.titles.budgetRejectedGeneric', 'patients.timeline.titles.budgetExpired', 'patients.timeline.titles.budgetExpiredGeneric', 'patients.timeline.titles.budgetRenegotiated', 'patients.timeline.titles.budgetViewed', 'patients.timeline.titles.budgetReminderRequested', 'patients.timeline.titles.budgetReminderRequestedGeneric', 'patients.timeline.titles.planConfirmed', 'patients.timeline.titles.planConfirmedGeneric', 'patients.timeline.titles.planClosed', 'patients.timeline.titles.planReactivated', 'patients.timeline.titles.invoiceIssued', 'patients.timeline.titles.invoiceIssuedGeneric', 'patients.timeline.titles.invoicePaid', 'patients.timeline.titles.invoicePaidGeneric', 'patients.timeline.titles.notificationSent', 'patients.timeline.titles.notificationSentNoSubject', 'patients.timeline.titles.notificationSentGenericChannel', 'patients.timeline.titles.notificationSentGeneric', 'patients.timeline.titles.notificationReplyReceived', 'patients.timeline.titles.notificationFailed', 'patients.timeline.titles.notificationFailedNoSubject', 'patients.timeline.titles.notificationFailedGenericChannel', 'patients.timeline.titles.notificationFailedGeneric', 'patients.timeline.titles.medicalUpdatedGeneric', 'patients.timeline.titles.documentUploaded', 'patients.timeline.titles.documentUploadedGeneric', 'patients.timeline.titles.photoUploadedXray', 'patients.timeline.titles.photoUploadedXrayGeneric', 'patients.timeline.titles.photoUploadedPhoto', 'patients.timeline.titles.photoUploadedPhotoGeneric', 'patients.timeline.titles.pairCreated', 'patients.timeline.titles.noteAdministrative', 'patients.timeline.titles.noteDiagnosis', 'patients.timeline.titles.noteTreatment', 'patients.timeline.titles.notePlan', 'patients.timeline.titles.noteGeneric', 'patients.timeline.titles.noteDiagnosisWithTooth', 'patients.timeline.titles.visitNoteUpdated', 'patients.timeline.titles.itemCompletedWithoutNote', 'patients.timeline.titles.itemCompletedWithoutNoteGeneric', 'patients.timeline.titles.prescriptionIssued', 'patients.timeline.titles.prescriptionCancelled', 'patients.timeline.titles.imagingStudyIndexed', 'patients.timeline.titles.orthoCaseCreated', 'patients.timeline.titles.orthoCaseStatusChanged', 'patients.timeline.titles.orthoControlRegistered'])

// GitHub #119 (DF-116): the unassigned-communications-inbox UI shipped
// en/ar/fr only — translator review pending for the rest, same
// mechanism as DF105_PATIENT_TIMELINE_TITLES_KEYS above.
const DF119_UNASSIGNED_INBOX_KEYS = new Set(['notifications.unassignedPage.title', 'notifications.unassignedPage.description', 'notifications.unassignedPage.empty', 'notifications.unassignedPage.assign', 'notifications.unassignedPage.dismiss', 'notifications.unassignedPage.assigned', 'notifications.unassignedPage.dismissed', 'notifications.unassignedPage.optOutBadge', 'notifications.unassignedPage.ambiguousBadge', 'notifications.unassignedPage.possiblySenders', 'notifications.unassignedPage.assignTitle', 'notifications.unassignedPage.pickCandidate', 'notifications.unassignedPage.searchLabel', 'notifications.unassignedPage.searchPlaceholder', 'notifications.unassignedPage.confirmAssign', 'notifications.unassignedPage.errors.fetchFailed', 'notifications.unassignedPage.errors.assignFailed', 'notifications.unassignedPage.errors.dismissFailed'])

// GitHub #201 (QA-infrastructure completion program): the organization
// financial-settings page (currency/taxation/exchange-rate display
// preferences) and the notification-template preview/test-send UI both
// shipped with full translations in every locale except de.json —
// confirmed directly (every other locale's own comparePair run is
// clean for these keys) via a live test run, not assumed. Same
// narrow, named-batch mechanism as DF105/DF119 above — translator
// review pending for de.json specifically, not a blanket exemption.
const ORG_FINANCIAL_AND_TEMPLATE_PREVIEW_KEYS = new Set([
  'settings.organizationFinancial.title',
  'settings.organizationFinancial.description',
  'settings.organizationFinancial.accessDenied',
  'settings.organizationFinancial.currencyTitle',
  'settings.organizationFinancial.baseCurrency',
  'settings.organizationFinancial.baseCurrencyHelp',
  'settings.organizationFinancial.baseCurrencyChangeWarning',
  'settings.organizationFinancial.secondaryCurrency',
  'settings.organizationFinancial.secondaryCurrencyHelp',
  'settings.organizationFinancial.taxationEnabled',
  'settings.organizationFinancial.taxationEnabledHelp',
  'settings.organizationFinancial.displayMode',
  'settings.organizationFinancial.displayModeHelp',
  'settings.organizationFinancial.displayModeSingle',
  'settings.organizationFinancial.displayModeDual',
  'settings.organizationFinancial.saved',
  'settings.organizationFinancial.exchangeRatesTitle',
  'settings.organizationFinancial.exchangeRatesDescription',
  'settings.organizationFinancial.addRate',
  'settings.organizationFinancial.noSecondaryCurrency',
  'settings.organizationFinancial.noRates',
  'settings.organizationFinancial.effectiveFrom',
  'settings.organizationFinancial.rate',
  'settings.organizationFinancial.rateHelp',
  'settings.organizationFinancial.rateSaved',
  'settings.organizationFinancial.errors.fetchFailed',
  'settings.organizationFinancial.errors.saveFailed',
  'settings.organizationFinancial.errors.ratesFetchFailed',
  'settings.organizationFinancial.errors.rateSaveFailed',
  'notifications.templatesPage.preview',
  'notifications.templatesPage.previewTitle',
  'notifications.templatesPage.previewSubject',
  'notifications.templatesPage.previewHtmlTab',
  'notifications.templatesPage.previewTextTab',
  'notifications.templatesPage.previewMissingVariables',
  'notifications.templatesPage.sendTest',
  'notifications.templatesPage.sendTestTitle',
  'notifications.templatesPage.sendTestHint',
  'notifications.templatesPage.recipient',
  'notifications.templatesPage.recipientPlaceholder',
  'notifications.templatesPage.send',
  'notifications.templatesPage.testSendSuccess',
  'notifications.templatesPage.testSendRateLimited',
  'notifications.templatesPage.errors.previewFailed',
  'notifications.templatesPage.errors.testSendFailed'
])

// GitHub #50/#51 (DF-49/DF-50 · B10/B11): treatment bundles + the catalog
// CSV/XLSX round trip, plus their "Add bundle" entry points in the budget
// and treatment-plan editors — en/ar/fr only, same mechanism as every
// other entry in this map (root CLAUDE.md "Code style", 2026-12-22).
const CATALOG_BUNDLES_AND_IMPORT_KEYS = new Set([
  'catalogBundles.title', 'catalogBundles.description', 'catalogBundles.new', 'catalogBundles.edit',
  'catalogBundles.delete', 'catalogBundles.deleteConfirm', 'catalogBundles.noItems', 'catalogBundles.noMembers',
  'catalogBundles.name', 'catalogBundles.namePlaceholder', 'catalogBundles.price', 'catalogBundles.members',
  'catalogBundles.addMemberPlaceholder', 'catalogBundles.each', 'catalogBundles.quantity',
  'catalogBundles.membersTotal', 'catalogBundles.savings', 'catalogBundles.priceExceedsMembers',
  'catalogBundles.memberCount', 'catalogBundles.created', 'catalogBundles.updated', 'catalogBundles.deleted',
  'catalogBundles.createError', 'catalogBundles.updateError', 'catalogBundles.deleteError',
  'catalogBundles.loadError', 'catalogBundles.deleteConflict',
  'catalogImport.title', 'catalogImport.description', 'catalogImport.exportCsv', 'catalogImport.exportXlsx',
  'catalogImport.uploadTitle', 'catalogImport.uploadHelp', 'catalogImport.chooseFile', 'catalogImport.check',
  'catalogImport.commit', 'catalogImport.total', 'catalogImport.toCreate', 'catalogImport.toUpdate',
  'catalogImport.created', 'catalogImport.updated', 'catalogImport.errorsFound', 'catalogImport.noErrors',
  'catalogImport.importSuccess', 'catalogImport.importFailed', 'catalogImport.historyTitle',
  'catalogImport.noHistory', 'catalogImport.row',
  'common.export', 'clinical.plans.addBundle', 'budget.items.addBundle'
])

// GitHub #155: New/duplicate/publish/archive/version-history/send-to-
// patient actions on the email templates admin page, shipped en/ar/fr
// only, same mechanism as every other entry in this map.
const EMAIL_TEMPLATE_LIFECYCLE_155_KEYS = new Set([
  'notifications.templatesPage.new',
  'notifications.templatesPage.templateKeyField',
  'notifications.templatesPage.duplicate',
  'notifications.templatesPage.duplicateTitle',
  'notifications.templatesPage.duplicateNewKey',
  'notifications.templatesPage.duplicateNewLocale',
  'notifications.templatesPage.duplicateHint',
  'notifications.templatesPage.duplicated',
  'notifications.templatesPage.publish',
  'notifications.templatesPage.published',
  'notifications.templatesPage.archive',
  'notifications.templatesPage.archived',
  'notifications.templatesPage.archiveConfirmTitle',
  'notifications.templatesPage.archiveConfirmNoFallback',
  'notifications.templatesPage.restore',
  'notifications.templatesPage.restored',
  'notifications.templatesPage.versions',
  'notifications.templatesPage.versionsTitle',
  'notifications.templatesPage.versionsEmpty',
  'notifications.templatesPage.versionCreatedAt',
  'notifications.templatesPage.statusDraft',
  'notifications.templatesPage.statusPublished',
  'notifications.templatesPage.statusArchived',
  'notifications.templatesPage.requiredVariablesField',
  'notifications.templatesPage.requiredVariablesHint',
  'notifications.templatesPage.triggerEventField',
  'notifications.templatesPage.triggerEventHint',
  'notifications.templatesPage.sendToPatient',
  'notifications.templatesPage.sendToPatientTitle',
  'notifications.templatesPage.sendToPatientHint',
  'notifications.templatesPage.patientField',
  'notifications.templatesPage.errors.duplicateFailed',
  'notifications.templatesPage.errors.publishFailed',
  'notifications.templatesPage.errors.archiveFailed',
  'notifications.templatesPage.errors.versionsFailed',
  'notifications.templatesPage.errors.restoreFailed',
  'notifications.templatesPage.errors.sendFailed'
])

// GitHub #58/#59: the undo-check-in action and the arrival toast shipped
// en/ar/fr only (root CLAUDE.md "Code style") — translator review
// pending for the other legacy host locales, same mechanism as every
// other entry in this map.
// Staff-push-infra follow-up (GitHub #59): the notification bell and the
// browser-push settings card shipped en/ar/fr only, same reasoning.
const STAFF_PUSH_INFRA_KEYS = new Set([
  'notifications.bell.open',
  'notifications.bell.title',
  'notifications.bell.empty',
  'notifications.staffPush.cardTitle',
  'notifications.staffPush.cardDescription',
  'notifications.staffPush.enable',
  'notifications.staffPush.disable',
  'notifications.staffPush.testNotification',
  'notifications.staffPush.testSent',
  'notifications.staffPush.testFailed',
  'notifications.staffPush.enableFailed',
  'notifications.staffPush.state.unsupported',
  'notifications.staffPush.state.permissionDenied',
  'notifications.staffPush.state.permissionNotRequested',
  'notifications.staffPush.state.disabled',
  'notifications.staffPush.state.enabled',
  'notifications.staffPush.state.unavailable'
])

const DF58_59_ARRIVAL_ALERT_KEYS = new Set([
  'appointments.transitions.undoCheckedIn',
  'appointments.arrivalToast',
  'appointments.arrivalToastUnknownPatient'
])

// F6 Task 31 (treasury account preview + staged bank_transfer/direct_debit
// collection in CollectAmountModal/BudgetCollectModal/InvoiceCollectModal)
// shipped en/ar/fr only — translator review pending for the rest, same
// mechanism as every other entry in this map.
const F6_TASK31_STAGED_COLLECTION_KEYS = new Set([
  'shared.collect.stage',
  'shared.collect.accountPreview',
  'shared.collect.accountAutoAssigned',
  'shared.collect.accountRoutingAmbiguous',
  'invoice.collect.stagedSuccess'
])

const PARTIAL_TRANSLATION_EXCEPTIONS: Record<string, Set<string>> = {
  // GitHub #46 (DF-45): ar/fr were exempted from the business-category/
  // progress-verb batch (shipped en/es only) — but ar/fr are two of this
  // repo's three MANDATORY locales (root CLAUDE.md "Code style": "only
  // English, Arabic, and French... must never be skipped"), so exempting
  // them here was itself the bug this ticket reported, not a legitimate
  // exception. Closed by translating the 15 keys directly into ar.json/
  // fr.json and removing both from this map — MODULES_PARTIAL_KEYS stays
  // registered for the secondary locales below, where the policy allows
  // the gap.
  'host/de.json': union(MODULES_PARTIAL_KEYS, DATE_PICKER_PARTIAL_KEYS, PASSWORD_RECOVERY_PARTIAL_KEYS, NOV20_HOST_UI_POLISH_KEYS, LOGO_AND_PHONE_INPUT_PARTIAL_KEYS, B34_NOTIFICATION_TYPES_KEYS, BATCH5_CLINIC_SWITCHER_KEYS, B19_ROLE_MANAGEMENT_KEYS, BATCH6_AND_10_ORGANIZATION_KEYS, BATCH4_DEPARTMENTS_KEYS, BATCH3_SHARED_LOCATIONS_KEYS, B12_AGENT_APPROVALS_AND_B18_BRAND_COLOR_KEYS, QUIET_HOURS_KEYS, EMAIL_VERIFICATION_KEYS, INTEGRATION_HEALTH_KEYS, PATIENT_IMPORT_UI_KEYS, PATIENT_XLSX_IMPORT_KEYS, PATIENT_DUPLICATE_REVIEW_KEYS, DEC06_CONFIRM_DIALOG_SYNC_KEYS, DF84_DELIVERY_FAILED_KEYS, DF137_DROPDOWN_UNSET_STATE_KEYS, DF105_PATIENT_TIMELINE_TITLES_KEYS, DF119_UNASSIGNED_INBOX_KEYS, ORG_FINANCIAL_AND_TEMPLATE_PREVIEW_KEYS, CATALOG_BUNDLES_AND_IMPORT_KEYS, EMAIL_TEMPLATE_LIFECYCLE_155_KEYS, DF58_59_ARRIVAL_ALERT_KEYS, STAFF_PUSH_INFRA_KEYS, F6_TASK31_STAGED_COLLECTION_KEYS),
  // DF137_DROPDOWN_UNSET_STATE_KEYS and B12_AGENT_APPROVALS_AND_B18_BRAND_COLOR_KEYS added
  // 2026-12-20 (QA-infrastructure completion program): both were already established
  // exceptions for every OTHER full locale (de/hi/hu/it/pl/pt/ta/te) but missing from this
  // one line specifically — confirmed by direct grep that es.json genuinely lacks
  // 'settings.brandColorPick'/'patients.nationalIdTypeSelect' (same as every other locale
  // missing them), not a new translation gap, just a stale union call that was never updated
  // when those two constants were introduced.
  'host/es.json': union(MODULES_PARTIAL_KEYS, PASSWORD_RECOVERY_PARTIAL_KEYS, NOV20_HOST_UI_POLISH_KEYS, LOGO_AND_PHONE_INPUT_PARTIAL_KEYS, B34_NOTIFICATION_TYPES_KEYS, BATCH5_CLINIC_SWITCHER_KEYS, B19_ROLE_MANAGEMENT_KEYS, BATCH6_AND_10_ORGANIZATION_KEYS, BATCH4_DEPARTMENTS_KEYS, BATCH3_SHARED_LOCATIONS_KEYS, B12_AGENT_APPROVALS_AND_B18_BRAND_COLOR_KEYS, EMAIL_VERIFICATION_KEYS, INTEGRATION_HEALTH_KEYS, PATIENT_DUPLICATE_REVIEW_KEYS, DEC06_CONFIRM_DIALOG_SYNC_KEYS, DF84_DELIVERY_FAILED_KEYS, DF137_DROPDOWN_UNSET_STATE_KEYS, DF105_PATIENT_TIMELINE_TITLES_KEYS, DF119_UNASSIGNED_INBOX_KEYS, ORG_FINANCIAL_AND_TEMPLATE_PREVIEW_KEYS, CATALOG_BUNDLES_AND_IMPORT_KEYS, EMAIL_TEMPLATE_LIFECYCLE_155_KEYS, DF58_59_ARRIVAL_ALERT_KEYS, STAFF_PUSH_INFRA_KEYS, F6_TASK31_STAGED_COLLECTION_KEYS),
  'host/hi.json': union(MODULES_PARTIAL_KEYS, DATE_PICKER_PARTIAL_KEYS, PASSWORD_RECOVERY_PARTIAL_KEYS, NOV20_HOST_UI_POLISH_KEYS, LOGO_AND_PHONE_INPUT_PARTIAL_KEYS, B34_NOTIFICATION_TYPES_KEYS, BATCH5_CLINIC_SWITCHER_KEYS, B19_ROLE_MANAGEMENT_KEYS, BATCH6_AND_10_ORGANIZATION_KEYS, BATCH4_DEPARTMENTS_KEYS, BATCH3_SHARED_LOCATIONS_KEYS, B12_AGENT_APPROVALS_AND_B18_BRAND_COLOR_KEYS, QUIET_HOURS_KEYS, EMAIL_VERIFICATION_KEYS, INTEGRATION_HEALTH_KEYS, PATIENT_IMPORT_UI_KEYS, PATIENT_XLSX_IMPORT_KEYS, PATIENT_DUPLICATE_REVIEW_KEYS, DEC06_CONFIRM_DIALOG_SYNC_KEYS, DF84_DELIVERY_FAILED_KEYS, DF137_DROPDOWN_UNSET_STATE_KEYS, DF105_PATIENT_TIMELINE_TITLES_KEYS, DF119_UNASSIGNED_INBOX_KEYS, ORG_FINANCIAL_AND_TEMPLATE_PREVIEW_KEYS, CATALOG_BUNDLES_AND_IMPORT_KEYS, EMAIL_TEMPLATE_LIFECYCLE_155_KEYS, DF58_59_ARRIVAL_ALERT_KEYS, STAFF_PUSH_INFRA_KEYS, F6_TASK31_STAGED_COLLECTION_KEYS),
  'host/hu.json': union(MODULES_PARTIAL_KEYS, DATE_PICKER_PARTIAL_KEYS, PASSWORD_RECOVERY_PARTIAL_KEYS, NOV20_HOST_UI_POLISH_KEYS, LOGO_AND_PHONE_INPUT_PARTIAL_KEYS, B34_NOTIFICATION_TYPES_KEYS, BATCH5_CLINIC_SWITCHER_KEYS, B19_ROLE_MANAGEMENT_KEYS, BATCH6_AND_10_ORGANIZATION_KEYS, BATCH4_DEPARTMENTS_KEYS, BATCH3_SHARED_LOCATIONS_KEYS, B12_AGENT_APPROVALS_AND_B18_BRAND_COLOR_KEYS, QUIET_HOURS_KEYS, EMAIL_VERIFICATION_KEYS, INTEGRATION_HEALTH_KEYS, PATIENT_IMPORT_UI_KEYS, PATIENT_XLSX_IMPORT_KEYS, PATIENT_DUPLICATE_REVIEW_KEYS, DEC06_CONFIRM_DIALOG_SYNC_KEYS, DF84_DELIVERY_FAILED_KEYS, DF137_DROPDOWN_UNSET_STATE_KEYS, DF105_PATIENT_TIMELINE_TITLES_KEYS, DF119_UNASSIGNED_INBOX_KEYS, ORG_FINANCIAL_AND_TEMPLATE_PREVIEW_KEYS, CATALOG_BUNDLES_AND_IMPORT_KEYS, EMAIL_TEMPLATE_LIFECYCLE_155_KEYS, DF58_59_ARRIVAL_ALERT_KEYS, STAFF_PUSH_INFRA_KEYS, F6_TASK31_STAGED_COLLECTION_KEYS),
  'host/it.json': union(MODULES_PARTIAL_KEYS, DATE_PICKER_PARTIAL_KEYS, PASSWORD_RECOVERY_PARTIAL_KEYS, NOV20_HOST_UI_POLISH_KEYS, LOGO_AND_PHONE_INPUT_PARTIAL_KEYS, B34_NOTIFICATION_TYPES_KEYS, BATCH5_CLINIC_SWITCHER_KEYS, B19_ROLE_MANAGEMENT_KEYS, BATCH6_AND_10_ORGANIZATION_KEYS, BATCH4_DEPARTMENTS_KEYS, BATCH3_SHARED_LOCATIONS_KEYS, B12_AGENT_APPROVALS_AND_B18_BRAND_COLOR_KEYS, QUIET_HOURS_KEYS, EMAIL_VERIFICATION_KEYS, INTEGRATION_HEALTH_KEYS, PATIENT_IMPORT_UI_KEYS, PATIENT_XLSX_IMPORT_KEYS, PATIENT_DUPLICATE_REVIEW_KEYS, DEC06_CONFIRM_DIALOG_SYNC_KEYS, DF84_DELIVERY_FAILED_KEYS, DF137_DROPDOWN_UNSET_STATE_KEYS, DF105_PATIENT_TIMELINE_TITLES_KEYS, DF119_UNASSIGNED_INBOX_KEYS, ORG_FINANCIAL_AND_TEMPLATE_PREVIEW_KEYS, CATALOG_BUNDLES_AND_IMPORT_KEYS, EMAIL_TEMPLATE_LIFECYCLE_155_KEYS, DF58_59_ARRIVAL_ALERT_KEYS, STAFF_PUSH_INFRA_KEYS, F6_TASK31_STAGED_COLLECTION_KEYS),
  'host/pl.json': union(MODULES_PARTIAL_KEYS, DATE_PICKER_PARTIAL_KEYS, PASSWORD_RECOVERY_PARTIAL_KEYS, NOV20_HOST_UI_POLISH_KEYS, LOGO_AND_PHONE_INPUT_PARTIAL_KEYS, B34_NOTIFICATION_TYPES_KEYS, BATCH5_CLINIC_SWITCHER_KEYS, B19_ROLE_MANAGEMENT_KEYS, BATCH6_AND_10_ORGANIZATION_KEYS, BATCH4_DEPARTMENTS_KEYS, BATCH3_SHARED_LOCATIONS_KEYS, B12_AGENT_APPROVALS_AND_B18_BRAND_COLOR_KEYS, QUIET_HOURS_KEYS, EMAIL_VERIFICATION_KEYS, INTEGRATION_HEALTH_KEYS, PATIENT_IMPORT_UI_KEYS, PATIENT_XLSX_IMPORT_KEYS, PATIENT_DUPLICATE_REVIEW_KEYS, DEC06_CONFIRM_DIALOG_SYNC_KEYS, DF84_DELIVERY_FAILED_KEYS, DF137_DROPDOWN_UNSET_STATE_KEYS, DF105_PATIENT_TIMELINE_TITLES_KEYS, DF119_UNASSIGNED_INBOX_KEYS, ORG_FINANCIAL_AND_TEMPLATE_PREVIEW_KEYS, CATALOG_BUNDLES_AND_IMPORT_KEYS, EMAIL_TEMPLATE_LIFECYCLE_155_KEYS, DF58_59_ARRIVAL_ALERT_KEYS, STAFF_PUSH_INFRA_KEYS, F6_TASK31_STAGED_COLLECTION_KEYS),
  'host/pt.json': union(MODULES_PARTIAL_KEYS, DATE_PICKER_PARTIAL_KEYS, PASSWORD_RECOVERY_PARTIAL_KEYS, NOV20_HOST_UI_POLISH_KEYS, LOGO_AND_PHONE_INPUT_PARTIAL_KEYS, B34_NOTIFICATION_TYPES_KEYS, BATCH5_CLINIC_SWITCHER_KEYS, B19_ROLE_MANAGEMENT_KEYS, BATCH6_AND_10_ORGANIZATION_KEYS, BATCH4_DEPARTMENTS_KEYS, BATCH3_SHARED_LOCATIONS_KEYS, B12_AGENT_APPROVALS_AND_B18_BRAND_COLOR_KEYS, QUIET_HOURS_KEYS, EMAIL_VERIFICATION_KEYS, INTEGRATION_HEALTH_KEYS, PATIENT_IMPORT_UI_KEYS, PATIENT_XLSX_IMPORT_KEYS, PATIENT_DUPLICATE_REVIEW_KEYS, DEC06_CONFIRM_DIALOG_SYNC_KEYS, DF84_DELIVERY_FAILED_KEYS, DF137_DROPDOWN_UNSET_STATE_KEYS, DF105_PATIENT_TIMELINE_TITLES_KEYS, DF119_UNASSIGNED_INBOX_KEYS, ORG_FINANCIAL_AND_TEMPLATE_PREVIEW_KEYS, CATALOG_BUNDLES_AND_IMPORT_KEYS, EMAIL_TEMPLATE_LIFECYCLE_155_KEYS, DF58_59_ARRIVAL_ALERT_KEYS, STAFF_PUSH_INFRA_KEYS, F6_TASK31_STAGED_COLLECTION_KEYS),
  'host/ta.json': union(MODULES_PARTIAL_KEYS, DATE_PICKER_PARTIAL_KEYS, PASSWORD_RECOVERY_PARTIAL_KEYS, NOV20_HOST_UI_POLISH_KEYS, LOGO_AND_PHONE_INPUT_PARTIAL_KEYS, B34_NOTIFICATION_TYPES_KEYS, BATCH5_CLINIC_SWITCHER_KEYS, B19_ROLE_MANAGEMENT_KEYS, BATCH6_AND_10_ORGANIZATION_KEYS, BATCH4_DEPARTMENTS_KEYS, BATCH3_SHARED_LOCATIONS_KEYS, B12_AGENT_APPROVALS_AND_B18_BRAND_COLOR_KEYS, QUIET_HOURS_KEYS, EMAIL_VERIFICATION_KEYS, INTEGRATION_HEALTH_KEYS, PATIENT_IMPORT_UI_KEYS, PATIENT_XLSX_IMPORT_KEYS, PATIENT_DUPLICATE_REVIEW_KEYS, DEC06_CONFIRM_DIALOG_SYNC_KEYS, DF84_DELIVERY_FAILED_KEYS, DF137_DROPDOWN_UNSET_STATE_KEYS, DF105_PATIENT_TIMELINE_TITLES_KEYS, DF119_UNASSIGNED_INBOX_KEYS, ORG_FINANCIAL_AND_TEMPLATE_PREVIEW_KEYS, CATALOG_BUNDLES_AND_IMPORT_KEYS, EMAIL_TEMPLATE_LIFECYCLE_155_KEYS, DF58_59_ARRIVAL_ALERT_KEYS, STAFF_PUSH_INFRA_KEYS, F6_TASK31_STAGED_COLLECTION_KEYS),
  'host/te.json': union(MODULES_PARTIAL_KEYS, DATE_PICKER_PARTIAL_KEYS, PASSWORD_RECOVERY_PARTIAL_KEYS, NOV20_HOST_UI_POLISH_KEYS, LOGO_AND_PHONE_INPUT_PARTIAL_KEYS, B34_NOTIFICATION_TYPES_KEYS, BATCH5_CLINIC_SWITCHER_KEYS, B19_ROLE_MANAGEMENT_KEYS, BATCH6_AND_10_ORGANIZATION_KEYS, BATCH4_DEPARTMENTS_KEYS, BATCH3_SHARED_LOCATIONS_KEYS, B12_AGENT_APPROVALS_AND_B18_BRAND_COLOR_KEYS, QUIET_HOURS_KEYS, EMAIL_VERIFICATION_KEYS, INTEGRATION_HEALTH_KEYS, PATIENT_IMPORT_UI_KEYS, PATIENT_XLSX_IMPORT_KEYS, PATIENT_DUPLICATE_REVIEW_KEYS, DEC06_CONFIRM_DIALOG_SYNC_KEYS, DF84_DELIVERY_FAILED_KEYS, DF137_DROPDOWN_UNSET_STATE_KEYS, DF105_PATIENT_TIMELINE_TITLES_KEYS, DF119_UNASSIGNED_INBOX_KEYS, ORG_FINANCIAL_AND_TEMPLATE_PREVIEW_KEYS, CATALOG_BUNDLES_AND_IMPORT_KEYS, EMAIL_TEMPLATE_LIFECYCLE_155_KEYS, DF58_59_ARRIVAL_ALERT_KEYS, STAFF_PUSH_INFRA_KEYS, F6_TASK31_STAGED_COLLECTION_KEYS)
}

// 2026-11-20: the same UI-polish pass touched a batch of module layers
// (treasury ledger table, attendance tables, leads modal a11y, staff_tasks
// add-task modal, activity_journal payload viewer, recalls settings,
// medication_catalog add/edit modal, prescriptions templates hint,
// documents list/modal, lab_orders redesign, copilot engine picker) —
// en/ar/fr only, translator review pending for the rest. Module-layer
// locales have no built-in partial-translation allowance (unlike the host
// map above), so each module's new keys are registered here, once per
// locale it ships besides en/ar/fr.
const NOV20_MODULE_PARTIAL_KEYS: Record<string, Set<string>> = {
  treasury: new Set(['treasury.date', 'treasury.type', 'treasury.entryMemo']),
  // GitHub #200: the "all time" preset + its incomplete-custom-range
  // guard shipped en/fr/ar only — translator review pending for the
  // rest, same mechanism as every other entry in this map.
  accounting_export: new Set([
    'accountingExport.presets.allTime',
    'accountingExport.allTimeSelected',
    'accountingExport.incompleteCustomRange'
  ]),
  staff_attendance: new Set(['staffAttendance.type', 'staffAttendance.time', 'staffAttendance.hours']),
  // 2026-12-08: Task 5 (lead conversion inherits the shared duplicate-review
  // contract, patient-import hardening) added leads.convert.duplicateFound
  // and leads.convert.createAnyway — en/ar/fr only, same mechanism as the
  // rest of this Set.
  leads: new Set(['leads.editModalDescription', 'leads.convert.description', 'leads.convert.duplicateFound', 'leads.convert.createAnyway']),
  staff_tasks: new Set(['staffTasks.addDescription']),
  activity_journal: new Set(['journal.detailDescription', 'journal.noPayload']),
  expenses: new Set(['expenses.allCategories']),
  // Pre-existing gap, unrelated to any batch above: schedules.availability.
  // confirmOutsideTitle (the useConfirm() migration, commit 99ce083f) shipped
  // en/ar/fr only and was never registered here. Found while confirming the
  // full locale-parity suite passes as part of the 2026-12-08 patient-import
  // i18n registration task — not otherwise in scope for that task.
  schedules: new Set(['schedules.availability.confirmOutsideTitle']),
  // 2026-12-10: Phase 7 ("fully managed WhatsApp" mandate) replaced the
  // entire doctor-facing settings page — the old technical keys this Set
  // previously allowlisted (central.*, the manual template-mapping UI,
  // raw credential fields) are gone from every locale, not just
  // partially translated, so they're removed below rather than kept.
  // The new doctor-facing vocabulary ships en/fr/ar only, same
  // mechanism as every other entry in this map — translator review
  // pending for the rest, which fall back to English in the meantime.
  whatsapp_kapso: new Set([
    'whatsapp_kapso.status.not_connected',
    'whatsapp_kapso.status.awaiting_authorization',
    'whatsapp_kapso.status.action_required',
    'whatsapp_kapso.status.processing_issue',
    'whatsapp_kapso.status.connected_preparing',
    'whatsapp_kapso.status.operational',
    'whatsapp_kapso.status.limited',
    'whatsapp_kapso.status.temporarily_unavailable',
    'whatsapp_kapso.status.disconnected',
    'whatsapp_kapso.statusHelp.not_connected',
    'whatsapp_kapso.statusHelp.awaiting_authorization',
    'whatsapp_kapso.statusHelp.action_required',
    'whatsapp_kapso.statusHelp.processing_issue',
    'whatsapp_kapso.statusHelp.connected_preparing',
    'whatsapp_kapso.statusHelp.operational',
    'whatsapp_kapso.statusHelp.limited',
    'whatsapp_kapso.statusHelp.temporarily_unavailable',
    'whatsapp_kapso.statusHelp.disconnected',
    'whatsapp_kapso.phoneLabel',
    'whatsapp_kapso.businessLabel',
    'whatsapp_kapso.connect',
    'whatsapp_kapso.reconnect',
    'whatsapp_kapso.disconnect',
    'whatsapp_kapso.disconnectConfirmTitle',
    'whatsapp_kapso.disconnectConfirmBody',
    'whatsapp_kapso.disconnected',
    'whatsapp_kapso.disconnectError',
    'whatsapp_kapso.connectError',
    'whatsapp_kapso.continueInWindow',
    'whatsapp_kapso.chooseWay.title',
    'whatsapp_kapso.chooseWay.coexistenceTitle',
    'whatsapp_kapso.chooseWay.coexistenceDescription',
    'whatsapp_kapso.chooseWay.dedicatedTitle',
    'whatsapp_kapso.chooseWay.dedicatedDescription',
    'whatsapp_kapso.chooseWay.continue',
    'whatsapp_kapso.existingProvider.title',
    'whatsapp_kapso.existingProvider.description',
    'whatsapp_kapso.existingProvider.request',
    'whatsapp_kapso.existingProvider.requested',
    'whatsapp_kapso.notifications.title',
    'whatsapp_kapso.notifications.description',
    'whatsapp_kapso.notifications.manage',
    'whatsapp_kapso.quota.title',
    'whatsapp_kapso.quota.unavailable',
    'whatsapp_kapso.quota.remaining',
    'whatsapp_kapso.quota.resets',
    // Tier 2 item 13 (master ledger backlog, 2026-12-15): restored the
    // self-managed (bring-your-own-Kapso-account) credential form Phase 7
    // removed with no replacement surface — shipped en/fr/ar only, same
    // mechanism as the rest of this Set.
    'whatsapp_kapso.selfManaged.title',
    'whatsapp_kapso.selfManaged.description',
    'whatsapp_kapso.selfManaged.configure',
    'whatsapp_kapso.selfManaged.apiKey',
    'whatsapp_kapso.selfManaged.webhookSecret',
    'whatsapp_kapso.selfManaged.phoneNumberId',
    'whatsapp_kapso.selfManaged.businessAccountId',
    'whatsapp_kapso.selfManaged.displayPhoneNumber',
    'whatsapp_kapso.selfManaged.isActive',
    'whatsapp_kapso.selfManaged.saved'
  ]),
  telephony: new Set([
    'telephony.calls.agentExtension',
    'telephony.calls.allDirections',
    'telephony.calls.clearFilters',
    'telephony.calls.configureGateway',
    'telephony.calls.direction.inbound',
    'telephony.calls.direction.outbound',
    'telephony.calls.directionCol',
    'telephony.calls.disconnectedDescription',
    'telephony.calls.disconnectedTitle',
    'telephony.calls.emptyHint',
    'telephony.calls.note',
    'telephony.calls.notePlaceholder'
  ]),
  recalls: new Set([
    'recalls.settings.months',
    'recalls.settings.categoryKeyLabel',
    'recalls.settings.categoryReasonLabel'
  ]),
  medication_catalog: new Set(['medications.addDescription', 'medications.seedHelp']),
  prescriptions: new Set(['prescriptions.templatesHint']),
  documents: new Set([
    'documents.content.removeMedication',
    'documents.createdAt',
    'documents.statusLabel',
    'documents.generate',
    'documents.download',
    'documents.archive',
    'documents.modalDescription'
  ]),
  lab_orders: new Set([
    'labOrders.addSubtitle',
    'labOrders.goToContacts',
    'labOrders.sections.patientAndLab',
    'labOrders.sections.orderDetails',
    'labOrders.sections.dates'
  ]),
  copilot: new Set([
    'copilot.settings.engine.description',
    'copilot.settings.engine.providerUnconfigured',
    'copilot.settings.engine.modelHelp',
    // Per-clinic OpenRouter API key override + live provider-usage display
    // (commits 18a3ff63, 26515742) — shipped en/ar/fr only, same as the
    // three keys above; never added here. Found while closing out a
    // Phase 1 regression pass.
    'copilot.settings.engine.apiKey',
    'copilot.settings.engine.apiKeyHelp',
    'copilot.settings.engine.apiKeyStored',
    'copilot.settings.engine.testConnection',
    'copilot.settings.engine.testSuccess',
    'copilot.settings.engine.testFailed',
    'copilot.settings.providerUsage.title',
    'copilot.settings.providerUsage.description',
    'copilot.settings.providerUsage.usage',
    'copilot.settings.providerUsage.limit',
    'copilot.settings.providerUsage.limitHelp',
    'copilot.settings.providerUsage.remaining',
    'copilot.settings.providerUsage.unlimited',
    'copilot.settings.providerUsage.refresh',
    'copilot.settings.providerUsage.refreshed',
    'copilot.settings.providerUsage.refreshFailed',
    'copilot.settings.providerUsage.lastSynced',
    'copilot.settings.providerUsage.neverSynced',
    'copilot.settings.providerUsage.noKey'
  ])
}
const NOV20_MODULE_PARTIAL_LOCALES = [
  'de.json', 'es.json', 'hi.json', 'hu.json', 'it.json', 'pl.json', 'pt.json', 'ta.json', 'te.json'
]
for (const [mod, keys] of Object.entries(NOV20_MODULE_PARTIAL_KEYS)) {
  for (const localeFile of NOV20_MODULE_PARTIAL_LOCALES) {
    PARTIAL_TRANSLATION_EXCEPTIONS[`${mod}/${localeFile}`] = keys
  }
}

// GitHub #82 (DF-81): the new `appointment.updated` journal-event label
// shipped en/ar/fr only, per this repo's i18n translation-scope policy
// (root CLAUDE.md's "Code style" — only those three are actively kept in
// sync on a new key) — not backfilled into the other 9 locales below.
const DF81_ACTIVITY_JOURNAL_PARTIAL_KEYS = new Set(['journal.events.appointment_updated'])
for (const localeFile of NOV20_MODULE_PARTIAL_LOCALES) {
  const key = `activity_journal/${localeFile}`
  PARTIAL_TRANSLATION_EXCEPTIONS[key] = union(
    PARTIAL_TRANSLATION_EXCEPTIONS[key] ?? new Set(),
    DF81_ACTIVITY_JOURNAL_PARTIAL_KEYS
  )
}

// GitHub #140 (DF-139): the orthodontics plan-link picker's new loading/
// error/empty-state prompts shipped en/ar/fr only, same policy as above.
const DF139_ORTHO_PLAN_ITEM_PARTIAL_KEYS = new Set([
  'orthodontics.plan.selectItem',
  'orthodontics.plan.loadingItems',
  'orthodontics.plan.loadItemsFailed',
  'orthodontics.plan.noItems'
])
for (const localeFile of NOV20_MODULE_PARTIAL_LOCALES) {
  const key = `orthodontics/${localeFile}`
  PARTIAL_TRANSLATION_EXCEPTIONS[key] = union(
    PARTIAL_TRANSLATION_EXCEPTIONS[key] ?? new Set(),
    DF139_ORTHO_PLAN_ITEM_PARTIAL_KEYS
  )
}

type Tree = Record<string, unknown>

function flatten(obj: Tree, prefix = ''): Map<string, string> {
  const out = new Map<string, string>()
  for (const [k, v] of Object.entries(obj)) {
    const path = prefix ? `${prefix}.${k}` : k
    if (v !== null && typeof v === 'object') {
      for (const [ck, cv] of flatten(v as Tree, path)) out.set(ck, cv)
    } else {
      out.set(path, String(v))
    }
  }
  return out
}

function loadJson(path: string): Tree {
  return JSON.parse(readFileSync(path, 'utf-8')) as Tree
}

function deepMerge(base: Tree, override: Tree): Tree {
  const out: Tree = { ...base }
  for (const [key, value] of Object.entries(override)) {
    const current = out[key]
    out[key] = (
      current !== null && typeof current === 'object' && !Array.isArray(current)
      && value !== null && typeof value === 'object' && !Array.isArray(value)
    )
      ? deepMerge(current as Tree, value as Tree)
      : value
  }
  return out
}

function placeholders(message: string): string[] {
  return [...new Set(message.match(/\{[^}]*\}/g) ?? [])].sort()
}

function pluralVariants(message: string): number {
  return message.split(' | ').length
}

function comparePair(name: string, enPath: string, xxPath: string) {
  const en = flatten(loadJson(enPath))
  const xx = flatten(loadJson(xxPath))
  const exceptions = PARTIAL_TRANSLATION_EXCEPTIONS[name]
  const problems: string[] = []
  for (const k of en.keys()) {
    if (!xx.has(k) && !exceptions?.has(k)) problems.push(`missing (add to ${name}): ${k}`)
  }
  for (const k of xx.keys()) {
    if (!en.has(k)) problems.push(`orphan (not in en — translate everywhere or delete): ${k}`)
  }
  for (const [key, enValue] of en) {
    const value = xx.get(key)
    if (value === undefined) continue // already reported as missing
    const expected = placeholders(enValue)
    const actual = placeholders(value)
    if (expected.join(',') !== actual.join(',')) {
      problems.push(`${key}: placeholders [${actual}] != en [${expected}]`)
    }
    const enVariants = pluralVariants(enValue)
    const variants = pluralVariants(value)
    if (enVariants === 1 ? variants !== 1 : variants < 2) {
      problems.push(`${key}: ${variants} plural variants vs en ${enVariants}`)
    }
  }
  expect(problems, `${name}:\n${problems.join('\n')}`).toEqual([])
}

/** Overlay: no missing-key check; orphans/placeholders/plurals vs merged en. */
function compareOverlay(name: string, enFlat: Map<string, string>, xxPath: string) {
  const xx = flatten(loadJson(xxPath))
  const problems: string[] = []
  for (const [key, value] of xx) {
    const enValue = enFlat.get(key)
    if (enValue === undefined) {
      problems.push(`orphan (not in en — translate everywhere or delete): ${key}`)
      continue
    }
    const expected = placeholders(enValue)
    const actual = placeholders(value)
    if (expected.join(',') !== actual.join(',')) {
      problems.push(`${key}: placeholders [${actual}] != en [${expected}]`)
    }
    const enVariants = pluralVariants(enValue)
    const variants = pluralVariants(value)
    if (enVariants === 1 ? variants !== 1 : variants < 2) {
      problems.push(`${key}: ${variants} plural variants vs en ${enVariants}`)
    }
  }
  expect(problems, `${name}:\n${problems.join('\n')}`).toEqual([])
}

describe('locale key parity', () => {
  const hostEn = resolve(HOST_LOCALES, 'en.json')
  const hostLocales = readdirSync(HOST_LOCALES).filter(f => f.endsWith('.json') && f !== 'en.json')

  it('host app: every full locale matches en.json exactly', () => {
    const full = hostLocales.filter(f => !OVERLAY_LOCALES.has(f))
    expect(full.length).toBeGreaterThan(0)
    for (const file of full) {
      comparePair(`host/${file}`, hostEn, resolve(HOST_LOCALES, file))
    }
  })

  it('host app: overlay locales are deltas (no missing-key, orphans/placeholders/plurals vs merged en)', () => {
    const overlays = hostLocales.filter(f => OVERLAY_LOCALES.has(f))
    expect(overlays.length).toBeGreaterThan(0)

    // Merged English tree: host + every module layer (overlays may override
    // module namespaces from the host file — #509).
    let mergedEn = loadJson(hostEn)
    for (const mod of readdirSync(MODULES_ROOT)) {
      const i18nDir = resolve(MODULES_ROOT, mod, 'frontend/i18n/locales')
      if (!existsSync(i18nDir)) continue
      for (const file of readdirSync(i18nDir)) {
        if (!file.endsWith('.json')) continue
        // notifications-en.json, en.json, …
        if (file !== 'en.json' && !file.endsWith('-en.json')) continue
        mergedEn = deepMerge(mergedEn, loadJson(resolve(i18nDir, file)))
      }
    }
    const enFlat = flatten(mergedEn)

    for (const file of overlays) {
      compareOverlay(`host/${file}`, enFlat, resolve(HOST_LOCALES, file))
    }
  })

  it('module layers: every locale matches its module en.json', () => {
    const modules = readdirSync(MODULES_ROOT)
    let compared = 0
    for (const mod of modules) {
      const i18nDir = resolve(MODULES_ROOT, mod, 'frontend/i18n/locales')
      if (!existsSync(i18nDir)) continue
      for (const file of readdirSync(i18nDir)) {
        if (!file.endsWith('.json')) continue
        // Overlay locales live only on the host (#509).
        if (OVERLAY_LOCALES.has(file)) continue
        // English sources are the reference, not compared against themselves.
        if (file === 'en.json' || file.endsWith('-en.json')) continue
        // Module layers only actively translate en/ar/fr — a legacy
        // locale (es/de/it/pt/pt-BR/pl/hu/ta/te/hi) is allowed to drift
        // and fall back to English, same policy the host-level checks
        // above already apply via their own per-file exception maps.
        if (!MAINTAINED_LOCALE_CODES.has(localeCodeOf(file))) continue
        // notifications-pt.json → notifications-en.json; pt.json → en.json
        const resolvedEn = file.includes('-')
          ? file.replace(/-([a-z]{2})(?:-[A-Z]{2})?\.json$/, '-en.json')
          : 'en.json'
        const enPath = resolve(i18nDir, resolvedEn)
        if (!existsSync(enPath)) continue
        comparePair(`${mod}/${file}`, enPath, resolve(i18nDir, file))
        compared++
      }
    }
    // Sanity: the suite must actually be comparing something — if the
    // glob breaks (path change), fail loudly instead of passing vacuously.
    expect(compared).toBeGreaterThan(10)
  })

  // A locale file that exists on disk but is not declared in the layer's
  // nuxt.config is silently never loaded (#322/#330).
  it('module layers: locale files on disk match the nuxt.config declaration', () => {
    for (const mod of readdirSync(MODULES_ROOT)) {
      const i18nDir = resolve(MODULES_ROOT, mod, 'frontend/i18n/locales')
      const config = resolve(MODULES_ROOT, mod, 'frontend/nuxt.config.ts')
      if (!existsSync(i18nDir) || !existsSync(config)) continue
      const onDisk = readdirSync(i18nDir).filter(f => f.endsWith('.json')).sort()
      const declared = [...readFileSync(config, 'utf-8').matchAll(/file:\s*['"]([^'"]+)['"]/g)]
        .map(m => m[1])
        .sort()
      expect(onDisk, `${mod}: locale files on disk vs i18n.locales in nuxt.config.ts`).toEqual(declared)
    }
  })
})
