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
  // #235. localStorage is kept as a fallback: pre-cookie users get their
  // saved language restored here, and setLocale then writes the cookie so
  // the next server render already uses it.
  if (savedLocale && SUPPORTED_LOCALES.includes(savedLocale) && savedLocale !== i18n.locale.value) {
    await i18n.setLocale(savedLocale)
  }
})
