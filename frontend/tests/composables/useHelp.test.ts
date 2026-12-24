import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

const routeState = vi.hoisted(() => ({
  path: '/patients/abc-123',
  query: {} as Record<string, unknown>,
  matched: [{ path: '/patients/:id' }]
}))

vi.mock('vue-router', async importOriginal => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useRoute: () => routeState
}))

// Maintained portal locales: en/fr/ar (root CLAUDE.md "Code style"), es
// preserved for backward compatibility. `localeState.code` is read by
// the mocked `useI18n` below so each test can pick the active UI
// locale without touching the real i18n plugin.
const localeState = vi.hoisted(() => ({ code: 'en' }))
mockNuxtImport('useI18n', () => () => ({ locale: { value: localeState.code } }))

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

const DOCS = 'https://docs.example'

async function helpUrlFor(query: Record<string, unknown>): Promise<string> {
  routeState.query = query
  const help = await runInSetup(() => {
    const config = useRuntimeConfig()
    config.public.docsUrl = DOCS
    return useHelp()
  })
  return help.helpUrl.value
}

describe('useHelp', () => {
  beforeEach(() => {
    routeState.path = '/patients/abc-123'
    routeState.matched = [{ path: '/patients/:id' }]
    routeState.query = {}
    localeState.code = 'en'
  })

  it('anchors into the parent fragment for a named diagnosis sub-view', async () => {
    const url = await helpUrlFor({ tab: 'clinical', clinicalMode: 'diagnosis', diagnosisView: 'periodontogram' })
    expect(url).toBe(`${DOCS}/en/help/patients_id.html#periodontogram`)
  })

  it('does not anchor without a diagnosis query', async () => {
    const url = await helpUrlFor({})
    expect(url).toBe(`${DOCS}/en/help/patients_id.html`)
  })

  it('does not anchor for the odontogram default diagnosis view', async () => {
    const url = await helpUrlFor({ tab: 'clinical', clinicalMode: 'diagnosis' })
    expect(url).toBe(`${DOCS}/en/help/patients_id.html`)
  })

  it('does not anchor when diagnosisView leaks outside diagnosis mode', async () => {
    const url = await helpUrlFor({ tab: 'clinical', clinicalMode: 'plans', diagnosisView: 'periodontogram' })
    expect(url).toBe(`${DOCS}/en/help/patients_id.html`)
  })

  it('does not anchor on a bare diagnosisView without the mode param', async () => {
    const url = await helpUrlFor({ tab: 'clinical', diagnosisView: 'periodontogram' })
    expect(url).toBe(`${DOCS}/en/help/patients_id.html`)
  })
})

describe('useHelp — portal locale mapping (en/fr/ar maintained, es preserved)', () => {
  beforeEach(() => {
    routeState.path = '/patients/abc-123'
    routeState.matched = [{ path: '/patients/:id' }]
    routeState.query = {}
  })

  async function langFor(code: string): Promise<string> {
    localeState.code = code
    const help = await runInSetup(() => {
      const config = useRuntimeConfig()
      config.public.docsUrl = DOCS
      return useHelp()
    })
    return help.lang.value
  }

  it('maps ar (and region variants) to the ar portal locale', async () => {
    expect(await langFor('ar')).toBe('ar')
  })

  it('maps fr to the fr portal locale', async () => {
    expect(await langFor('fr')).toBe('fr')
  })

  it('preserves es for backward compatibility', async () => {
    expect(await langFor('es')).toBe('es')
  })

  it('falls back to en for every other legacy/unmaintained UI locale', async () => {
    for (const code of ['pt', 'pt-BR', 'ta', 'te', 'hi', 'de', 'hu', 'pl', 'it']) {
      expect(await langFor(code)).toBe('en')
    }
  })

  it('falls back to en when no locale is set', async () => {
    expect(await langFor('')).toBe('en')
  })
})
