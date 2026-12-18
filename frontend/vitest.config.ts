import { defineVitestConfig } from '@nuxt/test-utils/config'
import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

// In Docker, backend modules are mounted at /module_layers (read-only).
// Locally, they live at ../backend/app/modules relative to frontend/.
const moduleLayersPath = existsSync('/module_layers')
  ? '/module_layers'
  : fileURLToPath(new URL('../backend/app/modules', import.meta.url))

export default defineVitestConfig({
  resolve: {
    alias: {
      '#module-layers': moduleLayersPath
    }
  },
  test: {
    environment: 'nuxt',
    globals: true,
    // Playwright E2E specs live under tests/e2e/. They use their own
    // test runner (see playwright.config.ts + scripts/e2e.sh) and must
    // not be picked up by vitest — doing so throws
    // "Playwright Test did not expect test.describe() to be called here".
    exclude: ['**/node_modules/**', '**/dist/**', 'tests/e2e/**'],
    setupFiles: ['./tests/setup.ts'],
    // Informational only (QA Assessment Decision D7 is still open on a
    // threshold) — `npm run test` stays uninstrumented and fast; coverage
    // only collects under the dedicated `test:coverage` script / CI step.
    coverage: {
      provider: 'v8',
      reporter: ['text', 'json', 'html'],
      reportsDirectory: './coverage',
      include: ['app/**', 'module_layers/**'],
      exclude: ['**/*.spec.ts', '**/tests/**', '**/*.d.ts']
    },
    environmentOptions: {
      nuxt: {
        mock: {
          intersectionObserver: true,
          indexedDb: true
        }
      }
    }
  }
})
