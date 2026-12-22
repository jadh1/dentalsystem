import { mountSuspended } from '@nuxt/test-utils/runtime'
import { beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h, nextTick } from 'vue'

// `@nuxtjs/color-mode`'s client plugin reads `window.__NUXT_COLOR_MODE__`
// exactly once, at module-eval time, to get the `addColorScheme`/
// `removeColorScheme` helpers normally injected by its build-time head
// script (`virtual:nuxt-color-mode-script`) — absent in this jsdom test
// environment, so every `colorMode.value` write throws `helper
// .removeColorScheme is not a function` unless this exists *before* the
// plugin module is first imported (the first `mountSuspended` in this
// file). Must be set at module scope, not inside `beforeEach`: the real
// plugin module is only evaluated once and caches its own `helper`
// reference, so a later write to this global wouldn't reach it.
if (typeof window !== 'undefined') {
  ;(window as unknown as Record<string, unknown>).__NUXT_COLOR_MODE__ = {
    preference: 'light',
    value: 'light',
    getColorScheme: () => 'light',
    addColorScheme: () => {},
    removeColorScheme: () => {}
  }
}

async function runInSetup<T>(fn: () => T): Promise<T> {
  let captured!: T
  await mountSuspended(defineComponent({
    setup() {
      captured = fn()
      return () => h('div')
    }
  }))
  return captured
}

const ACCENT_PROPERTIES = [
  '--color-primary',
  '--color-primary-hover',
  '--color-primary-soft',
  '--color-primary-soft-text',
  '--color-primary-solid-text',
  '--odontogram-selected'
]

// `useState('clinic:current', ...)`'s initializer only ever runs once per
// Nuxt app instance — and this test environment keeps that instance alive
// across tests in the same file (matching useOnboarding.test.ts's own
// "set .value afterwards" workaround) — so every test must assign .value
// explicitly rather than rely on the initializer re-running.
function setClinic(brandColor: string | null): { value: { brand_color: string | null } } {
  const clinic = useState<{ brand_color: string | null }>('clinic:current', () => ({ brand_color: null }))
  clinic.value = { brand_color: brandColor }
  return clinic
}

// Same persistent-useState caveat as `clinic:current` above —
// `@nuxtjs/color-mode` (bundled by `@nuxt/ui`) backs `useColorMode()`
// with its own `useState('color-mode')`, so it must be forced to a known
// value per test rather than relying on whatever the previous test left.
function setColorMode(mode: 'light' | 'dark'): void {
  useColorMode().value = mode
}

describe('useClinicAccent', () => {
  // document.documentElement is real, shared DOM, not reset between tests
  // the way a fresh mountSuspended's own app state is.
  beforeEach(() => {
    for (const prop of ACCENT_PROPERTIES) document.documentElement.style.removeProperty(prop)
    setColorMode('light')
  })

  it('sets --color-primary from the clinic brand_color', async () => {
    await runInSetup(() => {
      setClinic('#2563eb')
      return useClinicAccent()
    })
    expect(document.documentElement.style.getPropertyValue('--color-primary')).toBe('#2563eb')
  })

  it('leaves no accent properties set when the clinic has no brand_color', async () => {
    await runInSetup(() => {
      setClinic(null)
      return useClinicAccent()
    })
    for (const prop of ACCENT_PROPERTIES) {
      expect(document.documentElement.style.getPropertyValue(prop)).toBe('')
    }
  })

  it('clears a previously applied accent when brand_color is cleared', async () => {
    const clinic = setClinic('#16a34a')
    await runInSetup(() => useClinicAccent())
    expect(document.documentElement.style.getPropertyValue('--color-primary')).toBe('#16a34a')

    clinic.value = { brand_color: null }
    await nextTick()
    expect(document.documentElement.style.getPropertyValue('--color-primary')).toBe('')
  })

  it('ignores a malformed brand_color rather than applying it', async () => {
    await runInSetup(() => {
      setClinic('not-a-color')
      return useClinicAccent()
    })
    expect(document.documentElement.style.getPropertyValue('--color-primary')).toBe('')
  })

  // GitHub #153 close-out (2026-12-22): before this fix, `--color-primary-
  // soft-text` was derived once from `brand_color` alone and never
  // revisited on a light/dark toggle — so a clinic accent that was safe
  // in the mode active at mount silently stayed applied, unsafe, after
  // the user flipped modes without touching the clinic at all.
  it('re-derives --color-primary-soft-text when the color mode changes, without a brand_color change', async () => {
    setColorMode('light')
    // sky-500 (this deployment's own default primary): 2.66:1 against the
    // light canvas (needs tinting) but 6.58:1 against the dark canvas
    // (already safe) — both computed independently, not via the function
    // under test.
    const clinic = setClinic('#0EA5E9')
    await runInSetup(() => useClinicAccent())
    const lightSoftText = document.documentElement.style.getPropertyValue('--color-primary-soft-text')
    expect(lightSoftText).not.toBe('#0EA5E9') // needed tinting, not a no-op

    setColorMode('dark')
    await nextTick()
    const darkSoftText = document.documentElement.style.getPropertyValue('--color-primary-soft-text')
    expect(darkSoftText).toBe('#0EA5E9') // already safe against the dark canvas, no tinting needed
    expect(darkSoftText).not.toBe(lightSoftText)

    clinic.value = { brand_color: null } // avoid leaking this test's clinic into later ones
  })

  // GitHub #153 acceptance criteria: the odontogram's decorative
  // selection ring may inherit the accent, but contrast-tinted, not raw.
  it('sets --odontogram-selected to a contrast-tinted value, not the raw brand_color, when tinting is needed', async () => {
    setColorMode('light')
    // Pale yellow-green: ~1.00:1 against --odontogram-bg (#F4F2EF), computed
    // independently — genuinely needs tinting to clear the 3:1 non-text floor.
    const clinic = setClinic('#ddff99')
    await runInSetup(() => useClinicAccent())
    const ring = document.documentElement.style.getPropertyValue('--odontogram-selected')
    expect(ring).not.toBe('')
    expect(ring).not.toBe('#ddff99')
    clinic.value = { brand_color: null }
  })
})
