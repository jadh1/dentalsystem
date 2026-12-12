// Fail if tests/e2e/route-catalog.ts has drifted from the live route
// inventory (same "generated but committed, diff on drift" shape as
// modules-json-freshness in .github/workflows/ci.yml — route-catalog.ts
// additionally carries a hand-reviewed `kind` per route, which a fully
// generated file can't, so unlike modules.json it is committed
// source, not CI-regenerated output: this only diffs the (module,
// path) pairs, never rewrites the file).
//
//   node scripts/check-route-catalog-freshness.mjs
import { readFileSync } from 'node:fs'
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const here = fileURLToPath(new URL('.', import.meta.url))
const live = JSON.parse(execFileSync('node', [`${here}route-inventory.mjs`], { encoding: 'utf8' }))
const liveSet = new Set(live.map(r => `${r.module} ${r.path}`))

const catalogText = readFileSync(`${here}../tests/e2e/route-catalog.ts`, 'utf8')
const catalogPairs = [...catalogText.matchAll(/module: '([^']+)', path: '([^']+)'/g)].map(m => `${m[1]} ${m[2]}`)
const catalogSet = new Set(catalogPairs)

const missing = [...liveSet].filter(k => !catalogSet.has(k))
const stale = [...catalogSet].filter(k => !liveSet.has(k))

if (missing.length === 0 && stale.length === 0) {
  console.log(`route-catalog.ts is fresh (${catalogSet.size} routes).`)
  process.exit(0)
}

if (missing.length > 0) {
  console.error('Routes that exist in the app but are missing from tests/e2e/route-catalog.ts:')
  for (const m of missing) console.error(`  + ${m}`)
}
if (stale.length > 0) {
  console.error('Routes in tests/e2e/route-catalog.ts that no longer exist:')
  for (const s of stale) console.error(`  - ${s}`)
}
console.error('\nUpdate tests/e2e/route-catalog.ts by hand (add `kind` for any new entry), then re-run this check.')
process.exit(1)
