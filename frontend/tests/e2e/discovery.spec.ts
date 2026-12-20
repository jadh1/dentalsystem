import http from 'node:http'
import type { AddressInfo } from 'node:net'
import { test, expect } from './_fixtures'
import { fetchJsonArray, DiscoveryError } from './_discovery'

/**
 * GitHub #131 (DF-127): `fetchJsonArray` (the shared base of
 * `activeModuleNames`/`firstId` in `_discovery.ts`) must distinguish a
 * genuinely successful empty list from every flavour of setup failure —
 * never silently coerce a 401/429/500/malformed-payload response into
 * the same shape as "the list really is empty".
 *
 * Each test spins up a tiny local HTTP server with a scripted response
 * sequence rather than mocking `page.route()` — `fetchJsonArray` calls
 * `page.context().request.get(...)` (Playwright's Node-side
 * `APIRequestContext`), which does not go through the browser's own
 * network stack at all, so `page.route()` (browser-request
 * interception) cannot see or intercept it.
 */

type Responder = (requestNumber: number) => { status: number, body?: unknown }

async function withMockServer(responder: Responder, run: (baseUrl: string) => Promise<void>) {
  let requestCount = 0
  const server = http.createServer((req, res) => {
    requestCount += 1
    const { status, body } = responder(requestCount)
    res.writeHead(status, { 'content-type': 'application/json' })
    res.end(body === undefined ? '' : JSON.stringify(body))
  })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  const { port } = server.address() as AddressInfo
  try {
    await run(`http://127.0.0.1:${port}`)
  } finally {
    await new Promise<void>(resolve => server.close(() => resolve()))
  }
}

test.describe('_discovery.fetchJsonArray @a11y-setup', () => {
  test('a genuinely empty list is returned as [], not an error', async ({ page }) => {
    await withMockServer(
      () => ({ status: 200, body: { data: [] } }),
      async (baseUrl) => {
        const items = await fetchJsonArray(page, `${baseUrl}/x`)
        expect(items).toEqual([])
      }
    )
  })

  test('a populated list is returned intact', async ({ page }) => {
    await withMockServer(
      () => ({ status: 200, body: { data: [{ name: 'patients' }, { name: 'budget' }] } }),
      async (baseUrl) => {
        const items = await fetchJsonArray<{ name: string }>(page, `${baseUrl}/x`)
        expect(items).toEqual([{ name: 'patients' }, { name: 'budget' }])
      }
    )
  })

  test('429 retries with backoff and succeeds once the limiter clears', async ({ page }) => {
    await withMockServer(
      n => (n < 3 ? { status: 429 } : { status: 200, body: { data: [{ name: 'ok' }] } }),
      async (baseUrl) => {
        const items = await fetchJsonArray<{ name: string }>(page, `${baseUrl}/x`)
        expect(items).toEqual([{ name: 'ok' }])
      }
    )
  })

  test('a 500 throws a labelled DiscoveryError, never an empty list', async ({ page }) => {
    await withMockServer(
      () => ({ status: 500, body: { detail: 'boom' } }),
      async (baseUrl) => {
        await expect(fetchJsonArray(page, `${baseUrl}/x`)).rejects.toThrow(DiscoveryError)
        await expect(fetchJsonArray(page, `${baseUrl}/x`)).rejects.toThrow(/HTTP 500/)
      }
    )
  })

  test('a 429 that never clears still throws, rather than hanging or silently emptying', async ({ page }) => {
    await withMockServer(
      () => ({ status: 429 }),
      async (baseUrl) => {
        await expect(fetchJsonArray(page, `${baseUrl}/x`)).rejects.toThrow(DiscoveryError)
      }
    )
  })

  test('a 2xx with a malformed payload throws, never silently returns []', async ({ page }) => {
    await withMockServer(
      () => ({ status: 200, body: { not_data: 'oops' } }),
      async (baseUrl) => {
        await expect(fetchJsonArray(page, `${baseUrl}/x`)).rejects.toThrow(/malformed payload/)
      }
    )
  })

  test('a 2xx with a non-JSON body throws, never silently returns []', async ({ page }) => {
    const server = http.createServer((_req, res) => {
      res.writeHead(200, { 'content-type': 'text/plain' })
      res.end('not json at all')
    })
    await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
    const { port } = server.address() as AddressInfo
    try {
      await expect(fetchJsonArray(page, `http://127.0.0.1:${port}/x`)).rejects.toThrow(DiscoveryError)
    } finally {
      await new Promise<void>(resolve => server.close(() => resolve()))
    }
  })

  test('a 401 retries behind a forced re-login and succeeds', async ({ page }) => {
    // The real re-login path (login(page, 'admin', true)) posts to the
    // actual backend — exercising the full retry behaviour end to end,
    // not just the mock's own call count, needs the real dev stack this
    // whole suite already depends on.
    await withMockServer(
      n => (n === 1 ? { status: 401 } : { status: 200, body: { data: [{ id: 'row-1' }] } }),
      async (baseUrl) => {
        const items = await fetchJsonArray<{ id: string }>(page, `${baseUrl}/x`)
        expect(items).toEqual([{ id: 'row-1' }])
      }
    )
  })

  test('a 401 that persists after the re-login retry throws, never silently returns []', async ({ page }) => {
    await withMockServer(
      () => ({ status: 401 }),
      async (baseUrl) => {
        await expect(fetchJsonArray(page, `${baseUrl}/x`)).rejects.toThrow(/HTTP 401/)
      }
    )
  })
})
