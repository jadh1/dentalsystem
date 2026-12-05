<script setup lang="ts">
/**
 * SUB-B: lands here from the link mailed by /resend-verification-email
 * (or the one sent at account creation). Public route — verifying only
 * needs the token, not an active session, though a signed-in user who
 * clicks it stays signed in; their next /me simply comes back verified.
 */
definePageMeta({
  layout: 'guest'
})

const { t } = useI18n()
const route = useRoute()
const api = useApi()
const auth = useAuth()
const { public: { productName } } = useRuntimeConfig()

type Status = 'verifying' | 'success' | 'error'

const token = computed(() => (typeof route.query.token === 'string' ? route.query.token : ''))
const status = ref<Status>(token.value ? 'verifying' : 'error')
const errorMessage = ref('')

onMounted(async () => {
  if (!token.value) {
    errorMessage.value = t('auth.verifyEmailInvalidToken')
    return
  }
  try {
    await api.post(
      '/api/v1/auth/verify-email',
      { token: token.value },
      { skipAuth: true, errorToast: false }
    )
    status.value = 'success'
    if (auth.isAuthenticated.value) {
      await auth.fetchUser()
    }
  } catch (error: unknown) {
    const code = (error as { statusCode?: number }).statusCode
    errorMessage.value = code === 400
      ? t('auth.verifyEmailInvalidToken')
      : t('auth.verifyEmailError')
    status.value = 'error'
  }
})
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
        {{ t('auth.verifyEmailTitle') }}
      </h1>
    </div>

    <UCard>
      <div
        v-if="status === 'verifying'"
        class="flex items-center justify-center gap-2 py-4 text-body text-muted"
      >
        <UIcon
          name="i-lucide-loader-2"
          class="w-4 h-4 animate-spin"
        />
        {{ t('auth.verifyEmailVerifying') }}
      </div>

      <div
        v-else-if="status === 'success'"
        class="space-y-4 text-center"
      >
        <UIcon
          name="i-lucide-check-circle-2"
          class="w-8 h-8 mx-auto text-success"
        />
        <p class="text-body text-default">
          {{ t('auth.verifyEmailSuccess') }}
        </p>
        <UButton
          :to="auth.isAuthenticated.value ? '/' : '/login'"
          color="primary"
          block
        >
          {{ auth.isAuthenticated.value ? t('auth.verifyEmailGoToApp') : t('auth.backToLogin') }}
        </UButton>
      </div>

      <div
        v-else
        class="space-y-4 text-center"
      >
        <div
          class="alert-surface-danger rounded-token-md px-3 py-2 text-body"
          role="alert"
        >
          {{ errorMessage }}
        </div>
        <UButton
          to="/login"
          color="primary"
          block
        >
          {{ t('auth.backToLogin') }}
        </UButton>
      </div>
    </UCard>
  </div>
</template>
