/**
 * useClinicAccent — applies a clinic's chosen brand_color as the app's
 * live `primary` accent (GitHub #153), scoped to wherever this is called
 * from. Call only from `default.vue` (the authenticated layout) — never
 * from `guest.vue` — so login/register pages always render the default
 * theme regardless of any clinic's choice.
 *
 * `--color-primary` is the single token Nuxt UI's stock component
 * recipes actually consume for `primary` (`bg-primary`/`text-primary`/
 * `ring-primary`, always with an opacity modifier, never a numbered
 * shade — see colorAccent.ts's own docstring for how this was confirmed
 * against the compiled theme). Setting it via inline style on
 * `document.documentElement` wins over every stylesheet rule
 * (`main.css`'s own `:root`/`.dark` definitions included) regardless of
 * cascade layers, so one assignment re-themes buttons, links, tabs and
 * focus rings together.
 */
import { deriveAccent, isValidHexColor } from '~/utils/colorAccent'

const ACCENT_PROPERTIES = [
  '--color-primary',
  '--color-primary-hover',
  '--color-primary-soft',
  '--color-primary-soft-text',
  '--color-primary-solid-text'
] as const

function applyAccent(hex: string | null | undefined): void {
  if (!import.meta.client) return
  const root = document.documentElement.style
  if (!hex || !isValidHexColor(hex)) {
    for (const prop of ACCENT_PROPERTIES) root.removeProperty(prop)
    return
  }
  const accent = deriveAccent(hex)
  root.setProperty('--color-primary', accent.primary)
  root.setProperty('--color-primary-hover', accent.hover)
  root.setProperty('--color-primary-soft', accent.soft)
  root.setProperty('--color-primary-soft-text', accent.softText)
  root.setProperty('--color-primary-solid-text', accent.solidText)
}

export function useClinicAccent(): void {
  const { currentClinic } = useClinicState()
  watch(() => currentClinic.value?.brand_color, applyAccent, { immediate: true })
}
