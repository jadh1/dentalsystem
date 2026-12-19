<script setup lang="ts">
/**
 * Tier 2 item 12: the frontend half of
 * `/api/v1/notifications/organizations/email-settings` — sender identity
 * (from_name/from_email/reply_to) and an optional SMTP-connection override.
 * Same self-gating shape as OrganizationDomainsPage.vue (no `permission:`
 * entry in the registry — organization-level permissions aren't part of
 * the clinic-scoped `/me` payload `usePermissions()` reads).
 *
 * `smtp_provider` is deliberately not exposed here: `EmailService
 * ._resolve_org_or_global` never reads it at the org tier (only
 * `smtp_host`'s presence decides whether the org's own SMTP connection is
 * used) — surfacing a field with no effect would mislead an admin into
 * thinking it gates something.
 */

const { t } = useI18n()
const { settings, isLoading, accessDenied, fetchSettings, saveSettings } = useOrganizationEmailSettings()

onMounted(fetchSettings)

const form = reactive({
  from_name: '',
  from_email: '',
  reply_to: '',
  smtp_host: '',
  smtp_port: 587,
  smtp_username: '',
  smtp_password: '',
  smtp_use_tls: true,
  smtp_use_ssl: false,
  allow_clinic_smtp_override: true
})

const hasStoredPassword = ref(false)

watch(settings, (value) => {
  if (!value) return
  form.from_name = value.from_name ?? ''
  form.from_email = value.from_email ?? ''
  form.reply_to = value.reply_to ?? ''
  form.smtp_host = value.smtp_host ?? ''
  form.smtp_port = value.smtp_port
  form.smtp_username = value.smtp_username ?? ''
  form.smtp_password = ''
  form.smtp_use_tls = value.smtp_use_tls
  form.smtp_use_ssl = value.smtp_use_ssl
  form.allow_clinic_smtp_override = value.allow_clinic_smtp_override
  hasStoredPassword.value = value.has_smtp_password
}, { immediate: true })

const isSaving = ref(false)

async function onSave() {
  isSaving.value = true
  try {
    await saveSettings({
      from_name: form.from_name.trim() || null,
      from_email: form.from_email.trim() || null,
      reply_to: form.reply_to.trim() || null,
      smtp_host: form.smtp_host.trim() || null,
      smtp_port: form.smtp_port,
      smtp_username: form.smtp_username.trim() || null,
      // Omitted (not sent) when blank — the backend leaves an existing
      // password untouched on omission; an empty string would clear it.
      ...(form.smtp_password ? { smtp_password: form.smtp_password } : {}),
      smtp_use_tls: form.smtp_use_tls,
      smtp_use_ssl: form.smtp_use_ssl,
      allow_clinic_smtp_override: form.allow_clinic_smtp_override
    })
    form.smtp_password = ''
  } finally {
    isSaving.value = false
  }
}
</script>

<template>
  <SectionCard
    icon="i-lucide-mail"
    :title="t('settings.organizationEmail.title')"
    :description="t('settings.organizationEmail.description')"
  >
    <div
      v-if="isLoading"
      class="space-y-3"
    >
      <USkeleton class="h-12 w-full" />
      <USkeleton class="h-12 w-full" />
    </div>

    <div
      v-else-if="accessDenied"
      class="text-center py-8 text-muted"
    >
      {{ t('settings.organizationEmail.accessDenied') }}
    </div>

    <form
      v-else
      method="post"
      class="space-y-6"
      @submit.prevent="onSave"
    >
      <div class="space-y-4">
        <h3 class="text-ui font-medium text-default">
          {{ t('settings.organizationEmail.identityTitle') }}
        </h3>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <UFormField :label="t('settings.organizationEmail.senderName')">
            <UInput
              v-model="form.from_name"
              class="w-full"
              :placeholder="t('settings.organizationEmail.senderNamePlaceholder')"
            />
          </UFormField>
          <UFormField
            :label="t('settings.organizationEmail.senderEmail')"
            :help="t('settings.organizationEmail.senderEmailHelp')"
          >
            <UInput
              v-model="form.from_email"
              type="email"
              class="w-full"
              placeholder="no-reply@yourclinic.com"
            />
          </UFormField>
          <UFormField :label="t('settings.organizationEmail.replyTo')">
            <UInput
              v-model="form.reply_to"
              type="email"
              class="w-full"
            />
          </UFormField>
        </div>
      </div>

      <div class="space-y-4 border-t border-default pt-4">
        <h3 class="text-ui font-medium text-default">
          {{ t('settings.organizationEmail.smtpTitle') }}
        </h3>
        <p class="text-caption text-subtle">
          {{ t('settings.organizationEmail.smtpDescription') }}
        </p>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <UFormField :label="t('settings.organizationEmail.smtpHost')">
            <UInput
              v-model="form.smtp_host"
              class="w-full"
              placeholder="smtp.yourprovider.com"
            />
          </UFormField>
          <UFormField :label="t('settings.organizationEmail.smtpPort')">
            <UInput
              v-model.number="form.smtp_port"
              type="number"
              class="w-full"
              min="1"
              max="65535"
            />
          </UFormField>
          <UFormField :label="t('settings.organizationEmail.smtpUsername')">
            <UInput
              v-model="form.smtp_username"
              class="w-full"
            />
          </UFormField>
          <UFormField
            :label="t('settings.organizationEmail.smtpPassword')"
            :help="hasStoredPassword ? t('settings.organizationEmail.smtpPasswordStored') : undefined"
          >
            <UInput
              v-model="form.smtp_password"
              type="password"
              class="w-full"
              autocomplete="new-password"
              :placeholder="hasStoredPassword ? '••••••••' : ''"
            />
          </UFormField>
        </div>
        <div class="flex flex-wrap gap-6">
          <div class="flex items-center gap-3">
            <USwitch v-model="form.smtp_use_tls" />
            <span class="text-body text-default">{{ t('settings.organizationEmail.smtpUseTls') }}</span>
          </div>
          <div class="flex items-center gap-3">
            <USwitch v-model="form.smtp_use_ssl" />
            <span class="text-body text-default">{{ t('settings.organizationEmail.smtpUseSsl') }}</span>
          </div>
        </div>
      </div>

      <div class="space-y-2 border-t border-default pt-4">
        <div class="flex items-center gap-3">
          <USwitch v-model="form.allow_clinic_smtp_override" />
          <span class="text-body text-default">{{ t('settings.organizationEmail.allowClinicOverride') }}</span>
        </div>
        <p class="text-caption text-subtle">
          {{ t('settings.organizationEmail.allowClinicOverrideHelp') }}
        </p>
      </div>

      <div class="flex justify-end">
        <UButton
          type="submit"
          :loading="isSaving"
        >
          {{ t('common.save') }}
        </UButton>
      </div>
    </form>
  </SectionCard>
</template>
