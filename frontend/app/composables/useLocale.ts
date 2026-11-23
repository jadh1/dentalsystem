import { STORAGE_KEYS } from '~/constants/storage'
import type { CodeLang } from '~/types'

// This deployment only shows EN/AR/FR in the language picker. The other
// locales stay fully registered (translations keep shipping, direct
// ?locale= / cookie selection keeps working) — they're hidden from the
// dropdown, not removed.
const VISIBLE_LOCALES: CodeLang[] = ['en', 'ar', 'fr']

export function useLocale() {
  const { locale, setLocale, locales } = useI18n()

  const availableLocales = computed(() =>
    (locales.value as Array<{ code: CodeLang, name: string }>)
      .filter(l => VISIBLE_LOCALES.includes(l.code))
      .map(l => ({
        code: l.code,
        name: l.name
      }))
  )

  async function changeLocale(code: CodeLang): Promise<void> {
    if (import.meta.client) {
      localStorage.setItem(STORAGE_KEYS.LOCALE, code)
    }
    await setLocale(code)
  }

  return {
    locale,
    currentLocale: computed(() => locale.value),
    availableLocales,
    changeLocale
  }
}
