/**
 * Derive the active user-manual locale from the current path.
 *
 * VitePress' own `useData().lang` only reflects the single global
 * `lang:` set in `config.ts` (or a per-page frontmatter `lang:`
 * override, which no page here sets) — it is NOT path-derived, since
 * this site doesn't use VitePress' native `locales` i18n feature
 * (only `user-manual/` is multi-lingual; `technical/`/`adr`/etc. are
 * EN-only by policy, which the native feature can't express per-
 * section). `StaleBadge.vue`'s own `isSpanish` check relied on
 * `useData().lang` before this file existed — confirmed it always
 * evaluated false in practice, a genuine pre-existing dead check, not
 * merely unused code — fixed to use this path-based helper instead.
 *
 * Deliberately a plain function with NO `vue`/`vitepress` imports —
 * an earlier version exported a `useManualLocale()` composable from
 * this file (wrapping `useRoute()` + `computed()`), which broke the
 * build with `Cannot read properties of undefined (reading
 * 'shallowRef')` at runtime: `config.ts`'s Vite alias for `vue`
 * applies to `.vue` SFCs but not consistently to this plain `.ts`
 * module, so it pulled in a second, differently-resolved Vue copy.
 * Each `.vue` component below calls `useRoute()`/`computed()` itself
 * (the same pattern `StaleBadge.vue` already used successfully) and
 * only imports this pure function.
 */
export const MANUAL_LOCALES = ["en", "fr", "ar", "es"] as const;
export type ManualLocale = (typeof MANUAL_LOCALES)[number];

export const RTL_LOCALES: ReadonlySet<ManualLocale> = new Set(["ar"]);

/** `/user-manual/ar/payments/...` -> `'ar'`. Any path outside
 * `/user-manual/<locale>/` (the whole rest of the site, which is
 * EN-only) resolves to `'en'`. */
export function manualLocaleFromPath(path: string): ManualLocale {
  const match = path.match(/^\/user-manual\/([a-z]{2})(?:\/|$)/);
  const code = match?.[1];
  return (MANUAL_LOCALES as readonly string[]).includes(code ?? "")
    ? (code as ManualLocale)
    : "en";
}
