<script setup lang="ts">
/**
 * Self-service password recovery, step 1: request a reset email.
 * Public route (guest layout). Always shows the same generic
 * confirmation regardless of whether the email matched an account —
 * the backend's /auth/forgot-password never varies its response either,
 * so there is nothing here to branch on.
 */
definePageMeta({
  layout: 'guest'
})

const { t, locale } = useI18n()
const api = useApi()
const { public: { productName } } = useRuntimeConfig()

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/

const email = ref('')
const emailError = ref('')
const isLoading = ref(false)
const isSubmitted = ref(false)

function validate(): boolean {
  emailError.value = ''
  const value = email.value.trim()
  if (!value) {
    emailError.value = t('auth.emailRequired')
  } else if (!EMAIL_RE.test(value)) {
    emailError.value = t('auth.emailInvalid')
  }
  return !emailError.value
}

async function onSubmit() {
  if (!validate()) return
  isLoading.value = true
  try {
    await api.post(
      '/api/v1/auth/forgot-password',
      { email: email.value.trim(), locale: locale.value },
      { skipAuth: true, errorToast: false }
    )
  } catch {
    // The backend's response never varies by outcome, and neither does
    // this page — a network/rate-limit error still shows the generic
    // confirmation so nothing here can be used to probe for accounts.
  } finally {
    isSubmitted.value = true
    isLoading.value = false
  }
}

watch(email, () => {
  if (emailError.value) emailError.value = ''
})
</script>

<template>
  <div class="w-full max-w-[400px] p-6">
    <div class="text-center mb-6">
      <img
        :src="'/branding/logo-icon.svg'"
        :alt="productName"
        width="56"
        height="56"
        class="mx-auto mb-3"
      >
      <h1 class="text-h1 text-default">
        {{ t('auth.forgotPasswordTitle') }}
      </h1>
      <p class="text-caption text-muted mt-1">
        {{ t('auth.forgotPasswordSubtitle') }}
      </p>
    </div>

    <UCard>
      <div
        v-if="isSubmitted"
        class="space-y-4 text-center"
      >
        <UIcon
          name="i-lucide-mail-check"
          class="w-8 h-8 mx-auto text-primary"
        />
        <p class="text-body text-default">
          {{ t('auth.genericRecoveryMessage') }}
        </p>
        <UButton
          to="/login"
          color="primary"
          variant="soft"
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
        <UFormField
          :label="t('auth.email')"
          name="email"
          :error="emailError || undefined"
        >
          <UInput
            v-model="email"
            type="email"
            class="w-full"
            :placeholder="t('auth.email')"
            icon="i-lucide-mail"
            autocomplete="email"
            :disabled="isLoading"
          />
        </UFormField>

        <UButton
          type="submit"
          color="primary"
          variant="soft"
          block
          :loading="isLoading"
          :disabled="isLoading"
        >
          {{ t('auth.forgotPasswordSubmit') }}
        </UButton>

        <p class="text-center text-caption text-subtle">
          <NuxtLink
            to="/login"
            class="text-primary-accent hover:underline"
          >
            {{ t('auth.backToLogin') }}
          </NuxtLink>
        </p>
      </form>
    </UCard>

    <p class="text-center text-caption text-subtle mt-6">
      &copy; {{ new Date().getFullYear() }} {{ productName }}
    </p>
  </div>
</template>
