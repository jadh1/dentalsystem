import { mountSuspended } from '@nuxt/test-utils/runtime'
import { beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h, nextTick } from 'vue'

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
  '--color-primary-solid-text'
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

describe('useClinicAccent', () => {
  // document.documentElement is real, shared DOM, not reset between tests
  // the way a fresh mountSuspended's own app state is.
  beforeEach(() => {
    for (const prop of ACCENT_PROPERTIES) document.documentElement.style.removeProperty(prop)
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
})
