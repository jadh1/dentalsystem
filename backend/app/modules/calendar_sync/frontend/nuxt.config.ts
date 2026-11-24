// Nuxt layer for the `calendar_sync` module.
//
// Components auto-resolve with no folder prefix; the i18n block merges our
// `calendar_sync.*` keys into the host locales. Only `en`/`ar`/`fr` are
// shipped (this codebase's actively-maintained UI locale set) — the host's
// `defaultLocale`/`fallbackLocale` is `en`, so any other locale falls back
// to these keys in English rather than showing raw translation keys.
export default defineNuxtConfig({
  components: [
    { path: './components', pathPrefix: false }
  ],
  i18n: {
    locales: [
      { code: 'en', file: 'en.json' },
      { code: 'ar', file: 'ar.json' },
      { code: 'fr', file: 'fr.json' }
    ],
    langDir: 'locales'
  }
})
