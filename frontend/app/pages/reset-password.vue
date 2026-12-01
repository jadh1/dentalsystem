<script setup lang="ts">
/**
 * Self-service password recovery, step 2: consume the reset token from
 * the email link and pick a new password. Public route (guest layout).
 * Mirrors set-password.vue's fields, but never auto-logs in — resetting
 * a password revokes every other session, so the natural next step is
 * signing back in deliberately, not landing in the app already "in".
 */
definePageMeta({
  layout: 'guest'
})

const { t } = useI18n()
const route = useRoute()
const api = useApi()
const { public: { productName } } = useRuntimeConfig()

const token = computed(() => (typeof route.query.token === 'string' ? route.query.token : ''))
const password = ref('')
const passwordConfirm = ref('')
const isPasswordVisible = ref(false)
const isConfirmVisible = ref(false)
const errors = reactive<Record<string, string>>({})
const errorMessage = ref('')
const isLoading = ref(false)
const isSuccess = ref(false)

function validate(): boolean {
  if (!password.value) errors.password = t('setup.passwordRequired')
  else if (password.value.length < 12) errors.password = t('setup.passwordTooShort')
  else if (!/[a-zA-Z]/.test(password.value) || !/\d/.test(password.value)) errors.password = t('setup.passwordWeak')
  else errors.password = ''
  errors.passwordConfirm = password.value === passwordConfirm.value ? '' : t('setup.passwordMismatch')
  return !errors.password && !errors.passwordConfirm
}

async function onSubmit() {
  errorMessage.value = ''
  if (!validate()) return
  isLoading.value = true
  try {
    await api.post(
      '/api/v1/auth/reset-password',
      { token: token.value, password: password.value },
      { skipAuth: true, errorToast: false }
    )
    isSuccess.value = true
  } catch (error: unknown) {
    const status = (error as { statusCode?: number }).statusCode
    errorMessage.value = status === 400
      ? t('auth.resetPasswordInvalidToken')
      : status === 422
        ? t('setup.passwordWeak')
        : t('auth.resetPasswordError')
  } finally {
    isLoading.value = false
  }
}
</script>

<template>
  <div class="w-full max-w-[440px] p-4 sm:p-6">
    <div class="text-center mb-6">
      <img
        :src="'/branding/logo-icon.svg'"
        :alt="productName"
        width="56"
        height="56"
        class="mx-auto mb-3"
      >
      <h1 class="text-h1 text-default">
        {{ t('auth.resetPasswordTitle') }}
      </h1>
      <p class="text-caption text-muted mt-1">
        {{ t('auth.resetPasswordSubtitle') }}
      </p>
    </div>

    <UCard>
      <div
        v-if="!token"
        class="alert-surface-danger rounded-token-md px-3 py-2 text-body"
        role="alert"
      >
        {{ t('auth.resetPasswordInvalidToken') }}
      </div>

      <div
        v-else-if="isSuccess"
        class="space-y-4 text-center"
      >
        <UIcon
          name="i-lucide-check-circle-2"
          class="w-8 h-8 mx-auto text-success"
        />
        <p class="text-body text-default">
          {{ t('auth.resetPasswordSuccess') }}
        </p>
        <UButton
          to="/login"
          color="primary"
          block
        >
          {{ t('auth.backToLogin') }}
        </UButton>
      </div>

      <form
        v-else
        method="post"
        class="space-y-4"
        @submit.prevent="onSubmit"
      >
        <div
          v-if="errorMessage"
          class="alert-surface-danger rounded-token-md px-3 py-2 flex items-start gap-2"
          role="alert"
        >
          <UIcon
            name="i-lucide-alert-circle"
            class="w-4 h-4 mt-0.5 shrink-0"
            :style="{ color: 'var(--color-danger-accent)' }"
          />
          <span class="text-body">{{ errorMessage }}</span>
        </div>

        <UFormField
          :label="t('setup.password')"
          name="password"
          :error="errors.password || undefined"
          :help="t('setup.passwordHint')"
        >
          <UInput
            v-model="password"
            :type="isPasswordVisible ? 'text' : 'password'"
            class="w-full"
            icon="i-lucide-lock"
            autocomplete="new-password"
            :disabled="isLoading"
            :ui="{ trailing: 'pe-1' }"
          >
            <template #trailing>
              <UButton
                color="neutral"
                variant="link"
                size="sm"
                :icon="isPasswordVisible ? 'i-lucide-eye-off' : 'i-lucide-eye'"
                :aria-label="isPasswordVisible ? t('auth.hidePassword') : t('auth.showPassword')"
                :aria-pressed="isPasswordVisible"
                :disabled="isLoading"
                @click="isPasswordVisible = !isPasswordVisible"
              />
            </template>
          </UInput>
        </UFormField>

        <UFormField
          :label="t('setup.passwordConfirm')"
          name="passwordConfirm"
          :error="errors.passwordConfirm || undefined"
        >
          <UInput
            v-model="passwordConfirm"
            :type="isConfirmVisible ? 'text' : 'password'"
            class="w-full"
            icon="i-lucide-lock"
            autocomplete="new-password"
            :disabled="isLoading"
            :ui="{ trailing: 'pe-1' }"
          >
            <template #trailing>
              <UButton
                color="neutral"
                variant="link"
                size="sm"
                :icon="isConfirmVisible ? 'i-lucide-eye-off' : 'i-lucide-eye'"
                :aria-label="isConfirmVisible ? t('auth.hidePassword') : t('auth.showPassword')"
                :aria-pressed="isConfirmVisible"
                :disabled="isLoading"
                @click="isConfirmVisible = !isConfirmVisible"
              />
            </template>
          </UInput>
        </UFormField>

        <UButton
          type="submit"
          color="primary"
          block
          :loading="isLoading"
          :disabled="isLoading"
        >
          {{ t('auth.resetPasswordSubmit') }}
        </UButton>
      </form>
    </UCard>
  </div>
</template>
