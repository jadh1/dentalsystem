<script setup lang="ts">
/**
 * SUB-B: persistent, dismissible-by-fixing-the-underlying-thing banner
 * shown while the signed-in user's email is unverified. Mounted once in
 * the default layout, same spot as OnboardingGuideBar/module banners.
 * Informational only — nothing in the app gates on `email_verified_at`,
 * so this never blocks the user, it just nudges.
 */
const { t } = useI18n()
const auth = useAuth()
const api = useApi()
const toast = useToast()

const isSending = ref(false)
// Backend caps resends at 3/hour; a short client-side cooldown avoids a
// double-click firing two requests for the one click the user meant.
const cooldownUntil = ref(0)
const now = useState('email-verif-banner:tick', () => Date.now())
let interval: ReturnType<typeof setInterval> | undefined
onMounted(() => {
  interval = setInterval(() => {
    now.value = Date.now()
  }, 1000)
})
onUnmounted(() => {
  if (interval) clearInterval(interval)
})

const isCoolingDown = computed(() => now.value < cooldownUntil.value)

async function onResend() {
  if (isSending.value || isCoolingDown.value) return
  isSending.value = true
  try {
    await api.post('/api/v1/auth/resend-verification-email')
    toast.add({ title: t('auth.verifyEmailResendSuccess'), color: 'success' })
    cooldownUntil.value = Date.now() + 30_000
  } catch {
    toast.add({ title: t('auth.verifyEmailResendError'), color: 'error' })
  } finally {
    isSending.value = false
  }
}
</script>

<template>
  <div
    v-if="auth.user.value && !auth.user.value.email_verified_at"
    class="alert-surface-warning -mx-3 sm:-mx-4 md:-mx-6 mb-3 px-3 sm:px-4 md:px-6 py-2 flex items-center gap-3"
    role="status"
  >
    <UIcon
      name="i-lucide-mail-warning"
      class="w-4 h-4 shrink-0"
      :style="{ color: 'var(--color-warning-accent)' }"
    />
    <p class="text-body text-default min-w-0 flex-1">
      {{ t('auth.verifyEmailBannerText') }}
    </p>
    <UButton
      variant="ghost"
      color="warning"
      size="sm"
      class="min-h-[40px]"
      :loading="isSending"
      :disabled="isSending || isCoolingDown"
      @click="onResend"
    >
      {{ t('auth.verifyEmailResend') }}
    </UButton>
  </div>
</template>
