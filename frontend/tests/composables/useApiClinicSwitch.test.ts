import { describe, expect, it, vi, beforeEach } from 'vitest'
import { mockNuxtImport } from '@nuxt/test-utils/runtime'

/**
 * Phase 4 Batch 5 (K-3): every authenticated call must carry the
 * switcher's active clinic so the backend's get_clinic_context
 * resolves against the clinic the user actually picked, not always
 * their first membership. Before this, there was no way at all for a
 * multi-clinic user to operate on anything but memberships[0].
 */
const refresh = vi.fn(async () => true)
const logout = vi.fn(async () => {})

mockNuxtImport('useAuth', () => () => ({ refresh, logout }))
mockNuxtImport('useToast', () => () => ({ add: vi.fn() }))
mockNuxtImport('useI18n', () => () => ({ t: (key: string, fallback?: string) => fallback ?? key }))

async function get(path: string, options: Record<string, unknown> = {}) {
  const { useApi } = await import('~/composables/useApi')
  return await useApi().get(path, options)
}

async function setActiveClinic(id: string | null) {
  const { useClinicState } = await import('~/composables/useClinic')
  const { currentClinic } = useClinicState()
  currentClinic.value = id ? ({ id } as never) : null
}

describe('useApi() clinic_id auto-injection', () => {
  beforeEach(async () => {
    refresh.mockClear()
    logout.mockClear()
    await setActiveClinic(null)
  })

  it('adds no clinic_id when no clinic is active yet', async () => {
    const fetchMock = vi.fn(async () => ({ data: [] }))
    vi.stubGlobal('$fetch', fetchMock)

    await get('/api/v1/patients')

    const calledUrl = fetchMock.mock.calls[0]?.[0] as string
    expect(calledUrl).not.toContain('clinic_id')
  })

  it('adds the switcher\'s active clinic_id to every call', async () => {
    await setActiveClinic('clinic-aaa')
    const fetchMock = vi.fn(async () => ({ data: [] }))
    vi.stubGlobal('$fetch', fetchMock)

    await get('/api/v1/patients')

    const calledUrl = fetchMock.mock.calls[0]?.[0] as string
    expect(calledUrl).toContain('clinic_id=clinic-aaa')
  })

  it('lets an explicit query.clinic_id override the active clinic (the switch-in-flight case)', async () => {
    await setActiveClinic('clinic-aaa')
    const fetchMock = vi.fn(async () => ({ data: [] }))
    vi.stubGlobal('$fetch', fetchMock)

    await get('/api/v1/auth/clinics/clinic-bbb', { query: { clinic_id: 'clinic-bbb' } })

    const calledUrl = fetchMock.mock.calls[0]?.[0] as string
    expect(calledUrl).toContain('clinic_id=clinic-bbb')
    expect(calledUrl).not.toContain('clinic-aaa')
  })

  it('never adds clinic_id to a skipAuth call (login, public links)', async () => {
    await setActiveClinic('clinic-aaa')
    const fetchMock = vi.fn(async () => ({ data: [] }))
    vi.stubGlobal('$fetch', fetchMock)

    await get('/api/v1/budget/public/budgets/tok123', { skipAuth: true })

    const calledUrl = fetchMock.mock.calls[0]?.[0] as string
    expect(calledUrl).not.toContain('clinic_id')
  })
})
