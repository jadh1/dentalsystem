import { mountSuspended } from '@nuxt/test-utils/runtime'
import { describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'

/**
 * SA-1: the organization's chosen date_format/time_format/timezone
 * drive display, not the UI language — see useOrgDateTime.ts's own
 * header for the full rationale. `useState` keys are shared process-
 * wide under the nuxt test environment, so setting them here is the
 * same mechanism useAuth.ts itself writes through on login/`/me`.
 *
 * `useOrgDateTime` pulls in `useLocale`/`useI18n`, which (unlike
 * `useState`) must run inside a component's `setup()` — same
 * constraint `useEntityStatus.test.ts` already works around with this
 * `runInSetup` shape.
 */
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

async function withPreferences<T>(
  prefs: { timezone?: string, dateFormat?: string, timeFormat?: string },
  run: () => T
): Promise<T> {
  const tz = useState<string>('auth:timezone')
  const df = useState<string>('auth:dateFormat')
  const tf = useState<string>('auth:timeFormat')
  const prevTz = tz.value
  const prevDf = df.value
  const prevTf = tf.value
  if (prefs.timezone !== undefined) tz.value = prefs.timezone
  if (prefs.dateFormat !== undefined) df.value = prefs.dateFormat
  if (prefs.timeFormat !== undefined) tf.value = prefs.timeFormat
  try {
    return await runInSetup(run)
  } finally {
    tz.value = prevTz
    df.value = prevDf
    tf.value = prevTf
  }
}

describe('useOrgDateTime', () => {
  it('formats an instant using the organization date_format, not locale order', async () => {
    const { useOrgDateTime } = await import('~/composables/useOrgDateTime')
    expect(
      await withPreferences({ timezone: 'UTC', dateFormat: 'DD/MM/YYYY' }, () =>
        useOrgDateTime().formatDate('2026-03-05T10:00:00Z'))
    ).toBe('05/03/2026')
    expect(
      await withPreferences({ timezone: 'UTC', dateFormat: 'MM/DD/YYYY' }, () =>
        useOrgDateTime().formatDate('2026-03-05T10:00:00Z'))
    ).toBe('03/05/2026')
    expect(
      await withPreferences({ timezone: 'UTC', dateFormat: 'YYYY-MM-DD' }, () =>
        useOrgDateTime().formatDate('2026-03-05T10:00:00Z'))
    ).toBe('2026-03-05')
  })

  it('converts an instant into the organization timezone before formatting', async () => {
    const { useOrgDateTime } = await import('~/composables/useOrgDateTime')
    // Same instant, next calendar day in Auckland.
    expect(
      await withPreferences({ timezone: 'Pacific/Auckland', dateFormat: 'YYYY-MM-DD' }, () =>
        useOrgDateTime().formatDate('2026-03-05T20:00:00Z'))
    ).toBe('2026-03-06')
  })

  it('never shifts a date-only value, regardless of timezone', async () => {
    const { useOrgDateTime } = await import('~/composables/useOrgDateTime')
    expect(
      await withPreferences({ timezone: 'Pacific/Auckland', dateFormat: 'YYYY-MM-DD' }, () =>
        useOrgDateTime().formatDate('2026-03-05'))
    ).toBe('2026-03-05')
  })

  it('respects time_format for 12h vs 24h', async () => {
    const { useOrgDateTime } = await import('~/composables/useOrgDateTime')
    expect(
      await withPreferences({ timezone: 'UTC', timeFormat: '24h' }, () =>
        useOrgDateTime().formatTime('2026-03-05T14:30:00Z'))
    ).toBe('14:30')
    expect(
      await withPreferences({ timezone: 'UTC', timeFormat: '12h' }, () =>
        useOrgDateTime().formatTime('2026-03-05T14:30:00Z'))
    ).toMatch(/2:30\s?PM/i)
  })

  it('renders a plain Date verbatim, with no further timezone conversion', async () => {
    const { useOrgDateTime } = await import('~/composables/useOrgDateTime')
    // The wall-clock contract (parseWallClock): a Date already holding
    // the clinic's local Y-M-D-h-m must not be shifted again.
    const wallClock = new Date(2026, 2, 5, 9, 0) // 2026-03-05 09:00, local components
    const prefs = { timezone: 'Pacific/Auckland', dateFormat: 'YYYY-MM-DD', timeFormat: '24h' }
    expect(await withPreferences(prefs, () => useOrgDateTime().formatDate(wallClock))).toBe('2026-03-05')
    expect(await withPreferences(prefs, () => useOrgDateTime().formatTime(wallClock))).toBe('09:00')
  })

  it('formatDateTime combines both', async () => {
    const { useOrgDateTime } = await import('~/composables/useOrgDateTime')
    expect(
      await withPreferences({ timezone: 'UTC', dateFormat: 'YYYY-MM-DD', timeFormat: '24h' }, () =>
        useOrgDateTime().formatDateTime('2026-03-05T14:30:00Z'))
    ).toBe('2026-03-05 14:30')
  })
})
