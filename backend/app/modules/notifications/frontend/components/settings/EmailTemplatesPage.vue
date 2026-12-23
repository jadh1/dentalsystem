<script setup lang="ts">
import type { EmailTemplate, EmailTemplatePreviewResult, EmailTemplateVersion } from '../../composables/useEmailTemplates'
import type { Patient } from '~/types'

// String fields as non-nullable here (unlike the API's EmailTemplateUpdate,
// which allows null to clear a field) — UInput/UTextarea's v-model wants
// `string`, and the form always has a value (possibly empty) to submit.
interface TemplateEditForm {
  subject: string
  body_html: string
  body_text: string
  description: string
  is_active: boolean
  required_variables: string
  trigger_event: string
}

/**
 * SUB-G — frontend for the existing, backend-complete email-template
 * CRUD (`/api/v1/notifications/templates`). System templates are
 * read-only here; editing one creates a clinic-specific override
 * (same precedence the backend already applies at send time).
 *
 * GitHub #155: New/Duplicate/Publish/Archive/version history/explicit
 * manual send-by-id, layered on top of the above without disturbing it
 * — overriding a system template still creates a live row immediately,
 * exactly as before.
 */

const { t } = useI18n()
const {
  templates,
  isLoading,
  isSaving,
  isPreviewing,
  isTestSending,
  isDuplicating,
  isPublishing,
  isArchiving,
  fetchTemplates,
  createTemplate,
  updateTemplate,
  deleteTemplate,
  previewTemplate,
  sendTestEmail,
  duplicateTemplate,
  publishTemplate,
  archiveTemplate,
  fetchVersions,
  restoreVersion,
  sendTemplateToPatient
} = useEmailTemplates()
const { formatDateTime } = useOrgDateTime()

// Communications Repair Program, Stage 1: the catalog this page reads
// from (list_templates' virtual-entry merge) only covers the three
// locales the program is actually scoped to -- EMAIL_LOCALES on the
// backend (notifications/email_template_catalog.py). The repository
// has 10 further locale directories under templates/email/, each
// missing the same 9 newer template files; widening this list to them
// is a separate, explicitly out-of-scope decision (see the ledger's
// Stage 1 closure report), not an oversight.
const localeFilter = ref<string>('en')
const localeOptions = [
  { value: 'en', label: 'English' },
  { value: 'fr', label: 'Français' },
  { value: 'ar', label: 'العربية' }
]

async function load() {
  await fetchTemplates({ locale: localeFilter.value })
}
watch(localeFilter, load)
onMounted(load)

// `templates` is `readonly(...)`-wrapped (useEmailTemplates.ts), so its
// elements are deeply readonly; the handlers below assign a row straight
// into a plain `ref<EmailTemplate | null>`, which needs the mutable
// shape back — the usual cast for unwrapping a Vue `readonly()` source.
const sorted = computed(() =>
  ([...templates.value] as EmailTemplate[]).sort((a, b) => a.template_key.localeCompare(b.template_key))
)

function formatDate(iso: string): string {
  // SA-1: the organization's configured date_format/time_format, not the
  // UI language — see useOrgDateTime.ts.
  return formatDateTime(iso)
}

// ---- Edit modal -----------------------------------------------------
const showEdit = ref(false)
const editTarget = ref<EmailTemplate | null>(null)
const editForm = ref<TemplateEditForm>({ subject: '', body_html: '', body_text: '', description: '', is_active: true, required_variables: '', trigger_event: '' })
// A key not in the fixed 22-entry catalog is GitHub #155's "custom"
// template — only those get the declared variable-schema field; a
// catalog key derives its schema from its own real file instead. The
// catalog always synthesizes a "file" entry for every known key/locale
// (`_virtual_email_entry`), so the presence of one for this exact key
// in the currently loaded (locale-filtered) list is the tell.
const isCustomKey = computed(() => {
  if (!editTarget.value) return false
  return !templates.value.some(t => t.template_key === editTarget.value!.template_key && t.source === 'file')
})

function openEdit(template: EmailTemplate) {
  editTarget.value = template
  editForm.value = {
    subject: template.subject ?? '',
    body_html: template.body_html ?? '',
    body_text: template.body_text ?? '',
    description: template.description ?? '',
    is_active: template.is_active,
    required_variables: (template.required_variables ?? []).join(', '),
    trigger_event: template.trigger_event ?? ''
  }
  showEdit.value = true
}

function editPayload() {
  return {
    subject: editForm.value.subject,
    body_html: editForm.value.body_html,
    body_text: editForm.value.body_text,
    description: editForm.value.description,
    is_active: editForm.value.is_active,
    required_variables: editForm.value.required_variables
      ? editForm.value.required_variables.split(',').map(v => v.trim()).filter(Boolean)
      : null,
    trigger_event: editForm.value.trigger_event || null
  }
}

async function saveEdit() {
  if (!editTarget.value) return
  const target = editTarget.value
  let result: EmailTemplate | null
  if (target.is_system) {
    // Editing a system template creates the clinic's own override —
    // the backend already prefers a clinic-scoped row at send time.
    result = await createTemplate({
      template_key: target.template_key,
      channel: target.channel,
      locale: target.locale,
      ...editPayload()
    })
  } else {
    // Non-system templates (a legacy DB row or a clinic override) always
    // carry a real id — only a file-backed template with no DB row yet
    // (the `is_system` branch above) can have `id: null`.
    if (!target.id) return
    result = await updateTemplate(target.id, editPayload())
  }
  if (result) {
    showEdit.value = false
    await load()
  }
}

// ---- New template modal (GitHub #155) --------------------------------
interface NewTemplateForm extends TemplateEditForm {
  template_key: string
  locale: string
}
const showNew = ref(false)
const newForm = ref<NewTemplateForm>({
  template_key: '',
  locale: 'en',
  subject: '',
  body_html: '',
  body_text: '',
  description: '',
  is_active: true,
  required_variables: '',
  trigger_event: ''
})

function openNew() {
  newForm.value = {
    template_key: '',
    locale: localeFilter.value,
    subject: '',
    body_html: '',
    body_text: '',
    description: '',
    is_active: true,
    required_variables: '',
    trigger_event: ''
  }
  showNew.value = true
}

async function saveNew() {
  if (!newForm.value.template_key.trim()) return
  const result = await createTemplate({
    template_key: newForm.value.template_key.trim(),
    locale: newForm.value.locale,
    status: 'draft',
    subject: newForm.value.subject,
    body_html: newForm.value.body_html,
    body_text: newForm.value.body_text,
    description: newForm.value.description,
    is_active: newForm.value.is_active,
    required_variables: newForm.value.required_variables
      ? newForm.value.required_variables.split(',').map(v => v.trim()).filter(Boolean)
      : null,
    trigger_event: newForm.value.trigger_event || null
  })
  if (result) {
    showNew.value = false
    await load()
  }
}

// ---- Duplicate modal (GitHub #155) -----------------------------------
const showDuplicate = ref(false)
const duplicateTarget = ref<EmailTemplate | null>(null)
const duplicateNewKey = ref('')
const duplicateNewLocale = ref('')

function openDuplicate(template: EmailTemplate) {
  duplicateTarget.value = template
  duplicateNewKey.value = ''
  duplicateNewLocale.value = ''
  showDuplicate.value = true
}

async function confirmDuplicate() {
  if (!duplicateTarget.value?.id) return
  const result = await duplicateTemplate(duplicateTarget.value.id, {
    new_template_key: duplicateNewKey.value.trim() || undefined,
    new_locale: duplicateNewLocale.value.trim() || undefined
  })
  if (result) {
    showDuplicate.value = false
    await load()
  }
}

// ---- Publish / archive (GitHub #155) ----------------------------------
async function doPublish(template: EmailTemplate) {
  if (!template.id) return
  if (await publishTemplate(template.id)) await load()
}

const showArchiveConfirm = ref(false)
const archiveTarget = ref<EmailTemplate | null>(null)

async function doArchive(template: EmailTemplate) {
  if (!template.id) return
  const ok = await archiveTemplate(template.id, false)
  if (ok) {
    await load()
    return
  }
  // archiveTemplate already toasted the failure; this specific failure
  // (the "no fallback" warning) is recoverable via an explicit confirm.
  archiveTarget.value = template
  showArchiveConfirm.value = true
}

async function confirmForceArchive() {
  if (!archiveTarget.value?.id) return
  if (await archiveTemplate(archiveTarget.value.id, true)) {
    showArchiveConfirm.value = false
    await load()
  }
}

// ---- Version history (GitHub #155) ------------------------------------
const showVersions = ref(false)
const versionsTarget = ref<EmailTemplate | null>(null)
const versions = ref<EmailTemplateVersion[]>([])
const isLoadingVersions = ref(false)

async function openVersions(template: EmailTemplate) {
  if (!template.id) return
  versionsTarget.value = template
  showVersions.value = true
  isLoadingVersions.value = true
  versions.value = await fetchVersions(template.id)
  isLoadingVersions.value = false
}

async function doRestoreVersion(version: EmailTemplateVersion) {
  if (!versionsTarget.value?.id) return
  const result = await restoreVersion(versionsTarget.value.id, version.id)
  if (result) {
    showVersions.value = false
    await load()
  }
}

// ---- Send to patient (GitHub #155) -------------------------------------
const showSendToPatient = ref(false)
const sendToPatientTarget = ref<EmailTemplate | null>(null)
const sendToPatientSelected = ref<Patient | null>(null)
const isSendingToPatient = ref(false)

function openSendToPatient(template: EmailTemplate) {
  sendToPatientTarget.value = template
  sendToPatientSelected.value = null
  showSendToPatient.value = true
}

async function confirmSendToPatient() {
  if (!sendToPatientTarget.value?.id || !sendToPatientSelected.value) return
  isSendingToPatient.value = true
  try {
    const result = await sendTemplateToPatient(sendToPatientTarget.value.id, {
      patient_id: sendToPatientSelected.value.id
    })
    if (result?.success) {
      showSendToPatient.value = false
    }
  } finally {
    isSendingToPatient.value = false
  }
}

async function removeOverride(template: EmailTemplate) {
  // Only ever called on an existing override row, which always has a real id.
  if (!template.id) return
  if (await deleteTemplate(template.id)) {
    await load()
  }
}

// ---- Preview modal ----------------------------------------------------
// Communications Repair Program, Stage 2.
const showPreview = ref(false)
const previewTarget = ref<EmailTemplate | null>(null)
const previewResult = ref<EmailTemplatePreviewResult | null>(null)
const previewTab = ref<'html' | 'text'>('html')
const previewIsRtl = computed(() => previewTarget.value?.locale === 'ar')

/**
 * @param template the row (or edit target) previewed
 * @param draft when previewing from inside the edit modal, the
 *   in-progress form values -- rendered directly without being saved
 *   anywhere, per the backend's `unsaved_*` contract.
 */
async function openPreview(template: EmailTemplate, draft?: TemplateEditForm) {
  previewTarget.value = template
  previewResult.value = null
  previewTab.value = 'html'
  showPreview.value = true
  const result = await previewTemplate({
    template_key: template.template_key,
    locale: template.locale,
    ...(draft
      ? {
          unsaved_subject: draft.subject,
          unsaved_html: draft.body_html,
          unsaved_text: draft.body_text
        }
      : {})
  })
  previewResult.value = result
}

// ---- Send-test modal ----------------------------------------------------
const showSendTest = ref(false)
const sendTestTarget = ref<EmailTemplate | null>(null)
const sendTestEmailAddress = ref('')

function openSendTest(template: EmailTemplate) {
  sendTestTarget.value = template
  sendTestEmailAddress.value = ''
  showSendTest.value = true
}

async function confirmSendTest() {
  if (!sendTestTarget.value || !sendTestEmailAddress.value) return
  const result = await sendTestEmail({
    template_key: sendTestTarget.value.template_key,
    locale: sendTestTarget.value.locale,
    to_email: sendTestEmailAddress.value
  })
  if (result) {
    showSendTest.value = false
  }
}
</script>

<template>
  <SectionCard
    icon="i-lucide-file-text"
    :title="t('notifications.templatesPage.title')"
  >
    <template #actions>
      <div class="flex items-center gap-2">
        <USelectMenu
          v-model="localeFilter"
          :items="localeOptions"
          value-key="value"
          label-key="label"
          class="w-36"
        />
        <UButton
          icon="i-lucide-plus"
          size="sm"
          @click="openNew"
        >
          {{ t('notifications.templatesPage.new') }}
        </UButton>
      </div>
    </template>

    <p class="text-caption text-subtle mb-4">
      {{ t('notifications.templatesPage.description') }}
    </p>

    <div
      v-if="isLoading"
      class="space-y-3"
    >
      <USkeleton class="h-14 w-full" />
      <USkeleton class="h-14 w-full" />
      <USkeleton class="h-14 w-full" />
    </div>

    <div
      v-else-if="sorted.length === 0"
      class="text-center py-8 text-muted"
    >
      {{ t('notifications.templatesPage.empty') }}
    </div>

    <div
      v-else
      class="divide-y divide-[var(--color-border-subtle)]"
    >
      <div
        v-for="template in sorted"
        :key="`${template.template_key}-${template.locale}`"
        class="py-3 flex items-center justify-between gap-3 flex-wrap"
      >
        <div class="min-w-0">
          <div class="flex items-center gap-2">
            <span class="font-mono text-sm font-medium text-default">{{ template.template_key }}</span>
            <UBadge
              v-if="template.is_system"
              color="neutral"
              variant="subtle"
              size="xs"
            >
              {{ t('notifications.templatesPage.system') }}
            </UBadge>
            <UBadge
              v-else
              color="primary"
              variant="subtle"
              size="xs"
            >
              {{ t('notifications.templatesPage.custom') }}
            </UBadge>
            <UBadge
              v-if="!template.is_active"
              color="neutral"
              variant="outline"
              size="xs"
            >
              {{ t('notifications.templatesPage.inactive') }}
            </UBadge>
            <UBadge
              v-if="template.status === 'draft'"
              color="warning"
              variant="subtle"
              size="xs"
            >
              {{ t('notifications.templatesPage.statusDraft') }}
            </UBadge>
            <UBadge
              v-else-if="template.status === 'archived'"
              color="neutral"
              variant="outline"
              size="xs"
            >
              {{ t('notifications.templatesPage.statusArchived') }}
            </UBadge>
          </div>
          <p class="text-caption text-subtle truncate">
            {{ template.subject || template.description || '—' }}
          </p>
          <p
            v-if="template.updated_at"
            class="text-caption text-subtle"
          >
            {{ t('notifications.templatesPage.updatedAt') }}: {{ formatDate(template.updated_at) }}
          </p>
        </div>
        <div class="flex gap-2 shrink-0">
          <UButton
            size="sm"
            variant="ghost"
            color="neutral"
            icon="i-lucide-eye"
            @click="openPreview(template)"
          >
            {{ t('notifications.templatesPage.preview') }}
          </UButton>
          <UButton
            size="sm"
            variant="ghost"
            color="neutral"
            icon="i-lucide-send"
            @click="openSendTest(template)"
          >
            {{ t('notifications.templatesPage.sendTest') }}
          </UButton>
          <UButton
            size="sm"
            variant="soft"
            icon="i-lucide-pencil"
            @click="openEdit(template)"
          >
            {{ template.is_system ? t('notifications.templatesPage.override') : t('common.edit') }}
          </UButton>
          <UButton
            v-if="template.id"
            size="sm"
            variant="ghost"
            color="neutral"
            icon="i-lucide-copy"
            @click="openDuplicate(template)"
          >
            {{ t('notifications.templatesPage.duplicate') }}
          </UButton>
          <UButton
            v-if="template.id"
            size="sm"
            variant="ghost"
            color="neutral"
            icon="i-lucide-history"
            @click="openVersions(template)"
          >
            {{ t('notifications.templatesPage.versions') }}
          </UButton>
          <UButton
            v-if="template.status === 'draft'"
            size="sm"
            variant="soft"
            color="success"
            icon="i-lucide-upload"
            :loading="isPublishing"
            @click="doPublish(template)"
          >
            {{ t('notifications.templatesPage.publish') }}
          </UButton>
          <UButton
            v-if="template.id && template.status === 'published' && !template.is_system"
            size="sm"
            variant="ghost"
            color="neutral"
            icon="i-lucide-send"
            @click="openSendToPatient(template)"
          >
            {{ t('notifications.templatesPage.sendToPatient') }}
          </UButton>
          <UButton
            v-if="template.id && template.status !== 'archived'"
            size="sm"
            variant="ghost"
            color="neutral"
            icon="i-lucide-archive"
            :loading="isArchiving"
            @click="doArchive(template)"
          >
            {{ t('notifications.templatesPage.archive') }}
          </UButton>
          <UButton
            v-if="!template.is_system"
            size="sm"
            variant="ghost"
            color="neutral"
            icon="i-lucide-trash-2"
            @click="removeOverride(template)"
          >
            {{ t('notifications.templatesPage.revert') }}
          </UButton>
        </div>
      </div>
    </div>

    <!-- Edit/override modal -->
    <UModal
      v-model:open="showEdit"
      :ui="{ content: 'max-w-3xl' }"
    >
      <template #content>
        <UCard v-if="editTarget">
          <template #header>
            <h3 class="font-semibold text-default font-mono">
              {{ editTarget.template_key }}
            </h3>
          </template>

          <form
            class="space-y-4"
            @submit.prevent="saveEdit"
          >
            <p
              v-if="editTarget.is_system"
              class="text-caption text-subtle"
            >
              {{ t('notifications.templatesPage.overrideHint') }}
            </p>

            <UFormField :label="t('notifications.templatesPage.subject')">
              <UInput
                v-model="editForm.subject"
                class="w-full"
              />
            </UFormField>

            <UFormField :label="t('notifications.templatesPage.bodyHtml')">
              <UTextarea
                v-model="editForm.body_html"
                class="w-full font-mono text-xs"
                :rows="10"
              />
            </UFormField>

            <UFormField :label="t('notifications.templatesPage.bodyText')">
              <UTextarea
                v-model="editForm.body_text"
                class="w-full font-mono text-xs"
                :rows="5"
              />
            </UFormField>

            <UFormField :label="t('notifications.templatesPage.descriptionField')">
              <UInput
                v-model="editForm.description"
                class="w-full"
              />
            </UFormField>

            <template v-if="isCustomKey">
              <UFormField
                :label="t('notifications.templatesPage.requiredVariablesField')"
                :help="t('notifications.templatesPage.requiredVariablesHint')"
              >
                <UInput
                  v-model="editForm.required_variables"
                  placeholder="patient_name, clinic_name"
                  class="w-full"
                />
              </UFormField>

              <UFormField
                :label="t('notifications.templatesPage.triggerEventField')"
                :help="t('notifications.templatesPage.triggerEventHint')"
              >
                <UInput
                  v-model="editForm.trigger_event"
                  class="w-full"
                />
              </UFormField>
            </template>

            <div class="flex items-center gap-2">
              <USwitch v-model="editForm.is_active" />
              <span class="text-sm text-muted">{{ t('notifications.templatesPage.active') }}</span>
            </div>

            <div class="flex justify-between gap-2 pt-2">
              <UButton
                variant="ghost"
                color="neutral"
                icon="i-lucide-eye"
                @click="editTarget && openPreview(editTarget, editForm)"
              >
                {{ t('notifications.templatesPage.preview') }}
              </UButton>
              <div class="flex gap-2">
                <UButton
                  variant="ghost"
                  :disabled="isSaving"
                  @click="showEdit = false"
                >
                  {{ t('common.cancel') }}
                </UButton>
                <UButton
                  type="submit"
                  :loading="isSaving"
                >
                  {{ t('common.save') }}
                </UButton>
              </div>
            </div>
          </form>
        </UCard>
      </template>
    </UModal>

    <!-- Preview modal -->
    <UModal
      v-model:open="showPreview"
      :ui="{ content: 'max-w-3xl' }"
    >
      <template #content>
        <UCard v-if="previewTarget">
          <template #header>
            <h3 class="font-semibold text-default">
              {{ t('notifications.templatesPage.previewTitle', { key: previewTarget.template_key }) }}
            </h3>
          </template>

          <div
            v-if="isPreviewing"
            class="space-y-3"
          >
            <USkeleton class="h-6 w-1/2" />
            <USkeleton class="h-64 w-full" />
          </div>

          <div
            v-else-if="previewResult"
            class="space-y-4"
          >
            <UAlert
              v-if="previewResult.missing_variables.length > 0"
              color="warning"
              variant="subtle"
              icon="i-lucide-triangle-alert"
              :title="t('notifications.templatesPage.previewMissingVariables', { vars: previewResult.missing_variables.join(', ') })"
            />

            <UFormField :label="t('notifications.templatesPage.previewSubject')">
              <p class="text-sm font-medium text-default">
                {{ previewResult.subject }}
              </p>
            </UFormField>

            <UTabs
              v-model="previewTab"
              :items="[
                { label: t('notifications.templatesPage.previewHtmlTab'), value: 'html' },
                { label: t('notifications.templatesPage.previewTextTab'), value: 'text' }
              ]"
            />

            <iframe
              v-if="previewTab === 'html'"
              :srcdoc="previewResult.html"
              :dir="previewIsRtl ? 'rtl' : 'ltr'"
              sandbox=""
              class="w-full h-96 border border-[var(--color-border-subtle)] rounded-md bg-white"
            />
            <pre
              v-else
              :dir="previewIsRtl ? 'rtl' : 'ltr'"
              class="w-full h-96 overflow-auto border border-[var(--color-border-subtle)] rounded-md p-3 text-xs whitespace-pre-wrap"
            >{{ previewResult.text || '—' }}</pre>
          </div>

          <template #footer>
            <div class="flex justify-end">
              <UButton
                variant="ghost"
                @click="showPreview = false"
              >
                {{ t('common.close') }}
              </UButton>
            </div>
          </template>
        </UCard>
      </template>
    </UModal>

    <!-- Send-test modal -->
    <UModal v-model:open="showSendTest">
      <template #content>
        <UCard v-if="sendTestTarget">
          <template #header>
            <h3 class="font-semibold text-default">
              {{ t('notifications.templatesPage.sendTestTitle') }}
            </h3>
          </template>

          <form
            class="space-y-4"
            @submit.prevent="confirmSendTest"
          >
            <p class="text-caption text-subtle">
              {{ t('notifications.templatesPage.sendTestHint') }}
            </p>
            <UFormField :label="t('notifications.templatesPage.recipient')">
              <UInput
                v-model="sendTestEmailAddress"
                type="email"
                required
                :placeholder="t('notifications.templatesPage.recipientPlaceholder')"
                class="w-full"
              />
            </UFormField>
            <div class="flex justify-end gap-2 pt-2">
              <UButton
                variant="ghost"
                :disabled="isTestSending"
                @click="showSendTest = false"
              >
                {{ t('common.cancel') }}
              </UButton>
              <UButton
                type="submit"
                icon="i-lucide-send"
                :loading="isTestSending"
                :disabled="!sendTestEmailAddress"
              >
                {{ t('notifications.templatesPage.send') }}
              </UButton>
            </div>
          </form>
        </UCard>
      </template>
    </UModal>

    <!-- New template modal (GitHub #155) -->
    <UModal
      v-model:open="showNew"
      :ui="{ content: 'max-w-3xl' }"
    >
      <template #content>
        <UCard>
          <template #header>
            <h3 class="font-semibold text-default">
              {{ t('notifications.templatesPage.new') }}
            </h3>
          </template>

          <form
            class="space-y-4"
            @submit.prevent="saveNew"
          >
            <div class="grid grid-cols-2 gap-4">
              <UFormField :label="t('notifications.templatesPage.templateKeyField')">
                <UInput
                  v-model="newForm.template_key"
                  required
                  class="w-full"
                />
              </UFormField>
              <UFormField :label="t('notifications.templatesPage.duplicateNewLocale')">
                <USelectMenu
                  v-model="newForm.locale"
                  :items="localeOptions"
                  value-key="value"
                  label-key="label"
                  class="w-full"
                />
              </UFormField>
            </div>

            <UFormField :label="t('notifications.templatesPage.subject')">
              <UInput
                v-model="newForm.subject"
                class="w-full"
              />
            </UFormField>

            <UFormField :label="t('notifications.templatesPage.bodyHtml')">
              <UTextarea
                v-model="newForm.body_html"
                class="w-full font-mono text-xs"
                :rows="10"
              />
            </UFormField>

            <UFormField :label="t('notifications.templatesPage.bodyText')">
              <UTextarea
                v-model="newForm.body_text"
                class="w-full font-mono text-xs"
                :rows="5"
              />
            </UFormField>

            <UFormField :label="t('notifications.templatesPage.descriptionField')">
              <UInput
                v-model="newForm.description"
                class="w-full"
              />
            </UFormField>

            <UFormField
              :label="t('notifications.templatesPage.requiredVariablesField')"
              :help="t('notifications.templatesPage.requiredVariablesHint')"
            >
              <UInput
                v-model="newForm.required_variables"
                placeholder="patient_name, clinic_name"
                class="w-full"
              />
            </UFormField>

            <UFormField
              :label="t('notifications.templatesPage.triggerEventField')"
              :help="t('notifications.templatesPage.triggerEventHint')"
            >
              <UInput
                v-model="newForm.trigger_event"
                class="w-full"
              />
            </UFormField>

            <div class="flex justify-end gap-2 pt-2">
              <UButton
                variant="ghost"
                :disabled="isSaving"
                @click="showNew = false"
              >
                {{ t('common.cancel') }}
              </UButton>
              <UButton
                type="submit"
                :loading="isSaving"
                :disabled="!newForm.template_key.trim()"
              >
                {{ t('common.save') }}
              </UButton>
            </div>
          </form>
        </UCard>
      </template>
    </UModal>

    <!-- Duplicate modal (GitHub #155) -->
    <UModal v-model:open="showDuplicate">
      <template #content>
        <UCard v-if="duplicateTarget">
          <template #header>
            <h3 class="font-semibold text-default">
              {{ t('notifications.templatesPage.duplicateTitle') }}
            </h3>
          </template>

          <form
            class="space-y-4"
            @submit.prevent="confirmDuplicate"
          >
            <p class="text-caption text-subtle">
              {{ t('notifications.templatesPage.duplicateHint') }}
            </p>
            <UFormField :label="t('notifications.templatesPage.duplicateNewKey')">
              <UInput
                v-model="duplicateNewKey"
                class="w-full"
              />
            </UFormField>
            <UFormField :label="t('notifications.templatesPage.duplicateNewLocale')">
              <USelectMenu
                v-model="duplicateNewLocale"
                :items="[{ value: '', label: '—' }, ...localeOptions]"
                value-key="value"
                label-key="label"
                class="w-full"
              />
            </UFormField>
            <div class="flex justify-end gap-2 pt-2">
              <UButton
                variant="ghost"
                :disabled="isDuplicating"
                @click="showDuplicate = false"
              >
                {{ t('common.cancel') }}
              </UButton>
              <UButton
                type="submit"
                :loading="isDuplicating"
                :disabled="!duplicateNewKey.trim() && !duplicateNewLocale.trim()"
              >
                {{ t('notifications.templatesPage.duplicate') }}
              </UButton>
            </div>
          </form>
        </UCard>
      </template>
    </UModal>

    <!-- Archive confirmation modal (GitHub #155) -->
    <UModal v-model:open="showArchiveConfirm">
      <template #content>
        <UCard v-if="archiveTarget">
          <template #header>
            <h3 class="font-semibold text-default">
              {{ t('notifications.templatesPage.archiveConfirmTitle') }}
            </h3>
          </template>
          <UAlert
            color="warning"
            variant="subtle"
            icon="i-lucide-triangle-alert"
            :description="t('notifications.templatesPage.archiveConfirmNoFallback')"
          />
          <template #footer>
            <div class="flex justify-end gap-2">
              <UButton
                variant="ghost"
                @click="showArchiveConfirm = false"
              >
                {{ t('common.cancel') }}
              </UButton>
              <UButton
                color="warning"
                :loading="isArchiving"
                @click="confirmForceArchive"
              >
                {{ t('notifications.templatesPage.archive') }}
              </UButton>
            </div>
          </template>
        </UCard>
      </template>
    </UModal>

    <!-- Version history modal (GitHub #155) -->
    <UModal
      v-model:open="showVersions"
      :ui="{ content: 'max-w-2xl' }"
    >
      <template #content>
        <UCard v-if="versionsTarget">
          <template #header>
            <h3 class="font-semibold text-default">
              {{ t('notifications.templatesPage.versionsTitle', { key: versionsTarget.template_key }) }}
            </h3>
          </template>

          <div
            v-if="isLoadingVersions"
            class="space-y-3"
          >
            <USkeleton class="h-12 w-full" />
            <USkeleton class="h-12 w-full" />
          </div>
          <p
            v-else-if="versions.length === 0"
            class="text-center py-6 text-muted"
          >
            {{ t('notifications.templatesPage.versionsEmpty') }}
          </p>
          <div
            v-else
            class="divide-y divide-[var(--color-border-subtle)]"
          >
            <div
              v-for="version in versions"
              :key="version.id"
              class="py-3 flex items-center justify-between gap-3"
            >
              <div class="min-w-0">
                <p class="text-sm font-medium text-default truncate">
                  {{ version.subject || '—' }}
                </p>
                <p class="text-caption text-subtle">
                  {{ t('notifications.templatesPage.versionCreatedAt') }}: {{ formatDate(version.created_at) }}
                </p>
              </div>
              <UButton
                size="sm"
                variant="ghost"
                icon="i-lucide-rotate-ccw"
                @click="doRestoreVersion(version)"
              >
                {{ t('notifications.templatesPage.restore') }}
              </UButton>
            </div>
          </div>

          <template #footer>
            <div class="flex justify-end">
              <UButton
                variant="ghost"
                @click="showVersions = false"
              >
                {{ t('common.close') }}
              </UButton>
            </div>
          </template>
        </UCard>
      </template>
    </UModal>

    <!-- Send-to-patient modal (GitHub #155) -->
    <UModal v-model:open="showSendToPatient">
      <template #content>
        <UCard v-if="sendToPatientTarget">
          <template #header>
            <h3 class="font-semibold text-default">
              {{ t('notifications.templatesPage.sendToPatientTitle', { key: sendToPatientTarget.template_key }) }}
            </h3>
          </template>

          <form
            class="space-y-4"
            @submit.prevent="confirmSendToPatient"
          >
            <p class="text-caption text-subtle">
              {{ t('notifications.templatesPage.sendToPatientHint') }}
            </p>
            <UFormField :label="t('notifications.templatesPage.patientField')">
              <PatientSearch v-model="sendToPatientSelected" />
            </UFormField>
            <div class="flex justify-end gap-2 pt-2">
              <UButton
                variant="ghost"
                :disabled="isSendingToPatient"
                @click="showSendToPatient = false"
              >
                {{ t('common.cancel') }}
              </UButton>
              <UButton
                type="submit"
                icon="i-lucide-send"
                :loading="isSendingToPatient"
                :disabled="!sendToPatientSelected"
              >
                {{ t('notifications.templatesPage.send') }}
              </UButton>
            </div>
          </form>
        </UCard>
      </template>
    </UModal>
  </SectionCard>
</template>
