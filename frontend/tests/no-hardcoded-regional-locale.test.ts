import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

/**
 * SA-11: no new hardcoded `'es-ES'`/`'en-US'`-style regional locale tag
 * may creep back into date/time formatting. The family this guards
 * against: a `locale.value === 'es' ? 'es-ES' : 'en-US'` ternary (or
 * a bare hardcoded tag) silently drops every other UI language to a
 * single fallback, and/or formats by the *UI* language instead of the
 * organization's configured `date_format`/`time_format`
 * (`useOrgDateTime`, SA-1) — use that composable instead.
 *
 * Blanket scan with an explicit exemption list, not the other
 * direction — new call sites are the thing being prevented, so there
 * is no fixed file list to assert against; the two exemptions below
 * are the only currently-reviewed, legitimate exceptions.
 */

const MODULE_LAYERS_PATH = existsSync('/module_layers') ? '/module_layers' : `${process.cwd()}/../backend/app/modules`
const HOST_FRONTEND_PATH = `${process.cwd()}/app`

// Spain's "declaración responsable" (RD 1007/2023 art. 13) is a legal
// document whose body text is hardcoded Spanish throughout regardless
// of the signer's UI language — formatting just its dates through the
// org/UI locale while the surrounding prose stays Spanish would be
// inconsistent, not more correct. See the comment at this exact
// function in the file itself.
const EXEMPT = new Set([
  'verifactu/frontend/pages/settings/verifactu/producer.vue',
  // Mentions 'en-GB' only in a comment about phone-parsing country-code
  // vs. locale-tag confusion — not a date-formatting call at all.
  'frontend/app/components/shared/PhoneInput.vue'
])

const REGIONAL_TAG = /['"](?:es-ES|en-US|es-US|en-GB)['"]/

// `Intl.DateTimeFormat('en-US', {...multi-line options...}).formatToParts(...)`
// is a distinct, legitimate pattern (useOrgDateTime.ts, wallClock.ts,
// telephony's callTime.ts): a fixed, stable locale used only to pull
// numeric Y/M/D parts for date *math*, never shown to a user — not the
// "pick a regional tag to display a date in" defect this guards
// against, which always ends in .format(/.toLocaleDateString(/
// .toLocaleString(. The options object can span several lines, so this
// checks a window after the match rather than just the matched line.
function isStableNumericPartsExtraction(lines: string[], matchedIndex: number): boolean {
  return lines.slice(matchedIndex, matchedIndex + 15).some(l => l.includes('formatToParts'))
}

function walk(dir: string, out: string[]): void {
  if (!existsSync(dir)) return
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === 'node_modules' || entry.name.startsWith('.')) continue
    const full = `${dir}/${entry.name}`
    if (entry.isDirectory()) walk(full, out)
    else if (entry.name.endsWith('.vue') || entry.name.endsWith('.ts')) out.push(full)
  }
}

function toRelative(path: string): string {
  if (path.startsWith(MODULE_LAYERS_PATH)) {
    // <MODULE_LAYERS_PATH>/<module>/frontend/... -> <module>/frontend/...
    return path.slice(MODULE_LAYERS_PATH.length + 1)
  }
  return `frontend/app/${path.slice(HOST_FRONTEND_PATH.length + 1)}`
}

function scan(): string[] {
  const files: string[] = []
  walk(HOST_FRONTEND_PATH, files)
  if (existsSync(MODULE_LAYERS_PATH)) {
    for (const moduleName of readdirSync(MODULE_LAYERS_PATH)) {
      walk(`${MODULE_LAYERS_PATH}/${moduleName}/frontend`, files)
    }
  }

  const offenders: string[] = []
  for (const path of files) {
    const relative = toRelative(path)
    if (EXEMPT.has(relative)) continue
    const lines = readFileSync(path, 'utf8').split('\n')
    const hasDisplayUsage = lines.some(
      (line, i) => REGIONAL_TAG.test(line) && !isStableNumericPartsExtraction(lines, i)
    )
    if (hasDisplayUsage) offenders.push(relative)
  }
  return offenders
}

describe('no hardcoded regional locale tags', () => {
  it('finds none outside the reviewed exemption list', () => {
    expect(scan()).toEqual([])
  })

  it('the exemption list itself is not stale', () => {
    for (const relative of EXEMPT) {
      const resolved = relative.startsWith('frontend/app/')
        ? `${HOST_FRONTEND_PATH}/${relative.slice('frontend/app/'.length)}`
        : `${MODULE_LAYERS_PATH}/${relative}`
      expect(existsSync(resolved), `${relative} no longer exists`).toBe(true)
      expect(REGIONAL_TAG.test(readFileSync(resolved, 'utf8')), `${relative} no longer needs the exemption`).toBe(true)
    }
  })
})
