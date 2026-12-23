import { STORAGE_KEYS } from '~/constants/storage'
import type { Composer } from 'vue-i18n'
import type { CodeLang } from '~/types'
import { SUPPORTED_LOCALES } from '~/constants/languages'

export default defineNuxtPlugin(async (nuxtApp) => {
  const i18n = nuxtApp.$i18n as Composer

  // TEMPORARY one-time migration (delete entirely after one release): the
  // locale storage key was renamed from the old `dentisflow:locale` to
  // `STORAGE_KEYS.LOCALE` (`dentisflow:locale`) as part of the product
  // rename. A user who never visits after the rename ships would otherwise
  // silently lose their saved language preference and fall back to
  // Accept-Language/`en`. If the new key is absent but the old one is
  // still there, carry its value over to the new localStorage key and
  // cookie (setLocale below writes the renamed cookie; the explicit
  // localStorage.setItem mirrors what useLocale().changeLocale normally
  // does), then remove the old key so this block has nothing left to do
  // on the next visit.
  if (!localStorage.getItem(STORAGE_KEYS.LOCALE)) {
    const legacyLocale = localStorage.getItem('dentisflow:locale') as CodeLang
    if (legacyLocale && SUPPORTED_LOCALES.includes(legacyLocale)) {
      localStorage.setItem(STORAGE_KEYS.LOCALE, legacyLocale)
      await i18n.setLocale(legacyLocale)
    }
    localStorage.removeItem('dentisflow:locale')
  }

  const savedLocale = localStorage.getItem(STORAGE_KEYS.LOCALE) as CodeLang

  // The `dentisflow_locale` cookie (written by setLocale, read during SSR —
  // see the i18n block in nuxt.config.ts) is the authoritative store since
  // #235. localStorage is kept as a fallback ONLY for pre-cookie users (no
  // cookie ever written) — it must never override an SSR render that
  // *did* resolve from a real cookie, even if localStorage disagrees.
  //
  // Found live (CI repair #203/#204/#384): a disposable-CI trace of a
  // real production-build failure showed SSR correctly returning
  // `lang="ar" dir="rtl"` for a request carrying the `ar` cookie, yet the
  // live DOM read `dir="ltr"` once hydration finished. Root cause: this
  // plugin ran on an EARLIER navigation in the same browser session (the
  // test fixture's own login flow, pinned to `en`), which left `en` in
  // localStorage via `i18n.setLocale`'s own persistence side effect. The
  // unconditional `savedLocale !== i18n.locale.value` check then "restored"
  // that stale `en` over the correctly cookie-resolved `ar` on the very
  // next navigation — silently reverting a correct SSR render. Whether
  // this actually fires in a real user's browser depends on timing (how
  // much wall-clock time elapses between the two navigations), which is
  // exactly why it surfaced as an intermittent-looking e2e failure rather
  // than a universal one — but it is a real defect, not a flake: any user
  // who changes locale via the cookie-driven mechanism on one tab/visit
  // while an older `en` value still sits in localStorage from a previous
  // session can have this same navigation silently un-do their choice.
  const cookieLocale = useCookie<CodeLang | null>('dentisflow_locale').value
  if (
    !cookieLocale
    && savedLocale
    && SUPPORTED_LOCALES.includes(savedLocale)
    && savedLocale !== i18n.locale.value
  ) {
    await i18n.setLocale(savedLocale)
  }
})
