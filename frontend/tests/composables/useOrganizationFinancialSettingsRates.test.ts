import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mockNuxtImport } from '@nuxt/test-utils/runtime'

/**
 * DF-07 (GitHub #8): `fetchRates()` always fetched page 1 of 50, with
 * no way to reach a later page — once the append-only exchange-rate
 * history grew past 50 rows, an older rate (still needed to interpret
 * an old invoice) became unreachable from the settings screen even
 * though it was still stored. `ratesPage`/`setRatesPage` move page
 * ownership into the composable so the UI can page through the full
 * history.
 */

const { getMock } = vi.hoisted(() => ({ getMock: vi.fn() }))

mockNuxtImport('useApi', () => () => ({ get: getMock, post: vi.fn() }))
mockNuxtImport('useToast', () => () => ({ add: vi.fn() }))
mockNuxtImport('useI18n', () => () => ({ t: (k: string) => k }))

describe('useOrganizationFinancialSettings exchange-rate pagination', () => {
  beforeEach(() => {
    getMock.mockReset()
  })

  it('fetches page 1 by default and exposes the real total', async () => {
    getMock.mockResolvedValueOnce({ data: [{ id: 'r1' }], total: 73 })
    const { useOrganizationFinancialSettings } = await import(
      '~/composables/useOrganizationFinancialSettings'
    )
    const { fetchRates, ratesTotal, ratesPage, ratesPageSize } = useOrganizationFinancialSettings()

    await fetchRates()

    expect(getMock).toHaveBeenCalledWith(
      '/api/v1/organizations/exchange-rates',
      expect.objectContaining({ query: { page: 1, page_size: 50 } })
    )
    expect(ratesTotal.value).toBe(73)
    expect(ratesPage.value).toBe(1)
    expect(ratesPageSize).toBe(50)
  })

  it('setRatesPage reaches a later page of an append-only history beyond page 1', async () => {
    getMock
      .mockResolvedValueOnce({ data: [{ id: 'r1' }], total: 73 })
      .mockResolvedValueOnce({ data: [{ id: 'r51' }], total: 73 })
    const { useOrganizationFinancialSettings } = await import(
      '~/composables/useOrganizationFinancialSettings'
    )
    const { fetchRates, setRatesPage, rates, ratesPage } = useOrganizationFinancialSettings()

    await fetchRates()
    setRatesPage(2)
    await vi.waitFor(() => expect(ratesPage.value).toBe(2))

    expect(getMock).toHaveBeenLastCalledWith(
      '/api/v1/organizations/exchange-rates',
      expect.objectContaining({ query: { page: 2, page_size: 50 } })
    )
    expect(rates.value).toEqual([{ id: 'r51' }])
  })
})
