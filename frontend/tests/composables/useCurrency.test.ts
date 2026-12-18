import { mountSuspended } from '@nuxt/test-utils/runtime'
import { describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'

/**
 * DF-06 (GitHub #7): `decimals()`/`step()` must read the real
 * per-currency fraction-digit count from Intl, not assume two
 * decimals everywhere — LBP has none, KWD has three.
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

async function withCurrency<T>(currency: string, run: () => T): Promise<T> {
  const clinic = useState<{ currency: string } | null>('clinic:current')
  // useCurrency() pulls in the full useClinic(), whose auth watcher
  // (immediate: true) resets currentClinic to null the moment it sees
  // isAuthenticated === false — which it always is in this test
  // environment unless we fake a logged-in user first. Faking
  // 'auth:user' keeps that watcher's `!isAuth` branch from firing and
  // clobbering the currency we're about to set.
  const user = useState<Record<string, unknown> | null>('auth:user')
  const prevClinic = clinic.value
  const prevUser = user.value
  user.value = { id: 'test-user' }
  clinic.value = { currency }
  try {
    return await runInSetup(run)
  } finally {
    clinic.value = prevClinic
    user.value = prevUser
  }
}

describe('useCurrency decimals/step', () => {
  it('USD has two decimals and a 0.01 step', async () => {
    const { useCurrency } = await import('~/composables/useCurrency')
    // Call decimals()/step() inside the setup callback itself, not on
    // the returned composable afterward — withCurrency's `finally`
    // restores currentClinic/auth:user as soon as the callback
    // returns, and decimals()/step() read currentClinic lazily, so
    // calling them later would read the already-restored state.
    const { decimals, step } = await withCurrency('USD', () => {
      const { decimals, step } = useCurrency()
      return { decimals: decimals(), step: step() }
    })
    expect(decimals).toBe(2)
    expect(step).toBeCloseTo(0.01)
  })

  it('LBP has zero decimals and a whole-unit step', async () => {
    const { useCurrency } = await import('~/composables/useCurrency')
    const { decimals, step } = await withCurrency('LBP', () => {
      const { decimals, step } = useCurrency()
      return { decimals: decimals(), step: step() }
    })
    expect(decimals).toBe(0)
    expect(step).toBe(1)
  })

  it('KWD has three decimals and a 0.001 step', async () => {
    const { useCurrency } = await import('~/composables/useCurrency')
    const { decimals, step } = await withCurrency('KWD', () => {
      const { decimals, step } = useCurrency()
      return { decimals: decimals(), step: step() }
    })
    expect(decimals).toBe(3)
    expect(step).toBeCloseTo(0.001)
  })
})

describe('useCurrency format() — letter-code currency position (GitHub #6, DF-05)', () => {
  it('puts a no-glyph currency code after the digits in the en locale, matching every other locale', async () => {
    const { useCurrency } = await import('~/composables/useCurrency')
    const results = await withCurrency('LBP', () => {
      const { locale } = useI18n()
      locale.value = 'en'
      const { format } = useCurrency()
      return {
        positive: format(9000000),
        negative: format(-9000000),
        zero: format(0)
      }
    })
    // Intl's own separator is a non-breaking space (U+00A0), carried
    // through unchanged by the fix — it only reorders the segments.
    expect(results.positive).toBe('9,000,000\u00A0LBP')
    expect(results.negative).toBe('-9,000,000\u00A0LBP')
    expect(results.zero).toBe('0\u00A0LBP')
  })

  it('never touches a currency with a real glyph ($, €)', async () => {
    const { useCurrency } = await import('~/composables/useCurrency')
    const formatted = await withCurrency('USD', () => {
      const { locale } = useI18n()
      locale.value = 'en'
      return useCurrency().format(9000000)
    })
    expect(formatted).toBe('$9,000,000.00')
  })
})
