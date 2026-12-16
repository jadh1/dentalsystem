<script setup lang="ts">
import type { EmailTemplate, EmailTemplatePreviewResult } from '../../composables/useEmailTemplates'

// String fields as non-nullable here (unlike the API's EmailTemplateUpdate,
// which allows null to clear a field) — UInput/UTextarea's v-model wants
// `string`, and the form always has a value (possibly empty) to submit.
interface TemplateEditForm {
  subject: string
  body_html: string
  body_text: string
  description: string
  is_active: boolean
}

/**
 * SUB-G — frontend for the existing, backend-complete email-template
 * CRUD (`/api/v1/notifications/templates`). System templates are
 * read-only here; editing one creates a clinic-specific override
 * (same precedence the backend already applies at send time).
 */

const { t } = useI18n()
const {
  templates,
  isLoading,
  isSaving,
  isPreviewing,
  isTestSending,
  fetchTemplates,
  createTemplate,
  updateTemplate,
  deleteTemplate,
  previewTemplate,
  sendTestEmail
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

const sorted = computed(() =>
  [...templates.value].sort((a, b) => a.template_key.localeCompare(b.template_key))
)

function formatDate(iso: string): string {
  // SA-1: the organization's configured date_format/time_format, not the
  // UI language — see useOrgDateTime.ts.
  return formatDateTime(iso)
}

// ---- Edit modal -----------------------------------------------------
const showEdit = ref(false)
const editTarget = ref<EmailTemplate | null>(null)
const editForm = ref<TemplateEditForm>({ subject: '', body_html: '', body_text: '', description: '', is_active: true })

function openEdit(template: EmailTemplate) {
  editTarget.value = template
  editForm.value = {
    subject: template.subject ?? '',
    body_html: template.body_html ?? '',
    body_text: template.body_text ?? '',
    description: template.description ?? '',
    is_active: template.is_active
  }
  showEdit.value = true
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
      ...editForm.value
    })
  } else {
    // Non-system templates (a legacy DB row or a clinic override) always
    // carry a real id — only a file-backed template with no DB row yet
    // (the `is_system` branch above) can have `id: null`.
    if (!target.id) return
    result = await updateTemplate(target.id, editForm.value)
  }
  if (result) {
    showEdit.value = false
    await load()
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
      <USelectMenu
        v-model="localeFilter"
        :items="localeOptions"
        value-key="value"
        label-key="label"
        class="w-36"
      />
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
  </SectionCard>
</template>
