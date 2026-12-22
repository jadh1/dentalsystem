import NProgress from 'nprogress'
import { afterAll, vi } from 'vitest'

// GitHub #153: `@nuxtjs/color-mode`'s client plugin (bundled by `@nuxt/
// ui`) reads `window.__NUXT_COLOR_MODE__` once, at its own module-eval
// time, for the `addColorScheme`/`removeColorScheme` helpers normally
// injected by its build-time head script — absent in this Vitest "nuxt"
// environment, so any test that actually changes `useColorMode().value`
// (not just reads it) throws `helper.removeColorScheme is not a
// function` from inside Vue's watcher scheduler. Setting this here,
// before any test file's own module code runs, is the earliest hook
// point `setupFiles` offers.
if (typeof window !== 'undefined') {
  ;(window as unknown as Record<string, unknown>).__NUXT_COLOR_MODE__ = {
    preference: 'light',
    value: 'light',
    getColorScheme: () => 'light',
    addColorScheme: () => {},
    removeColorScheme: () => {}
  }
}

// app/plugins/nprogress.client.ts finishes every navigation on two chained
// 200 ms timers, the last of which touches `document`. A test file that
// navigates near its end (useListQuery.test.ts does, on every test) leaves
// them in flight; when the runner tears the nuxt environment down first,
// the timer throws "document is not defined" and vitest fails the run after
// every test has passed (#734). Settle the bar before the file ends.
afterAll(async () => {
  if (typeof document === 'undefined') return
  // A navigation that never reached afterEach leaves the trickle timer
  // running too; finishing it stops that loop.
  if (NProgress.isStarted()) NProgress.done(true)
  await vi.waitFor(() => {
    if (document.getElementById('nprogress')) {
      throw new Error('NProgress bar is still animating')
    }
  }, { timeout: 3000, interval: 50 })
})
