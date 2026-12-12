// Enumerate every real screen in the app: host pages, every module's
// file-based routes, and every registry-contributed settings page.
//
//   node scripts/route-inventory.mjs [--repo-root <path>]
//
// Three sources, because this app has three distinct routing
// mechanisms (SA-10):
//  1. Host file-based pages under frontend/app/pages — same
//     file-to-route convention this repo already uses in
//     scripts/modules-json.mjs's `routesOf`, reused verbatim here so
//     the two scripts can never disagree about what a filename means.
//  2. Each module's own file-based pages under
//     backend/app/modules/<name>/frontend/pages — scanned directly
//     from source, not from modules.json. modules.json reflects
//     whatever subset happens to be installed in one dev environment
//     right now (see root CLAUDE.md, #264); the full route catalog
//     must not depend on that.
//  3. Settings pages contributed at runtime via registerSettingsPage()
//     — these have no page file at all, so they can't be found by
//     walking the filesystem. Extracted by a bounded regex scan of
//     every settings.client.ts / settings.registry.ts plugin.
//
// Output: a JSON array of { module, path } route descriptors.
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const args = process.argv.slice(2)
const rootIdx = args.indexOf('--repo-root')
const REPO_ROOT = rootIdx === -1
  ? join(fileURLToPath(new URL('.', import.meta.url)), '..', '..')
  : args[rootIdx + 1]

function routesUnder(pagesDir) {
  if (!existsSync(pagesDir)) return []
  const routes = []
  const walk = (dir, segs) => {
    for (const entry of readdirSync(dir).sort()) {
      const full = join(dir, entry)
      if (statSync(full).isDirectory()) {
        walk(full, [...segs, entry])
      } else if (entry.endsWith('.vue')) {
        const leaf = entry.slice(0, -4)
        const parts = leaf === 'index' ? segs : [...segs, leaf]
        routes.push('/' + parts.map(p => p.replace(/\[(\.\.\.)?([^\]]+)\]/g, ':$2')).join('/'))
      }
    }
  }
  walk(pagesDir, [])
  return routes
}

function hostRoutes() {
  const dir = join(REPO_ROOT, 'frontend/app/pages')
  return routesUnder(dir)
    // The dynamic per-page catch-all (`/settings/:category/:page`) is a
    // mounting mechanism, not a screen of its own — real settings
    // screens come from source 3. The category landing itself
    // (`/settings/:category`) IS a real screen and stays.
    .filter(r => r !== '/settings/:category/:page')
    .map(r => ({ module: 'host', path: r }))
}

function moduleFileRoutes() {
  const modulesRoot = join(REPO_ROOT, 'backend/app/modules')
  const out = []
  for (const name of readdirSync(modulesRoot).sort()) {
    const pagesDir = join(modulesRoot, name, 'frontend/pages')
    for (const path of routesUnder(pagesDir)) out.push({ module: name, path })
  }
  return out
}

// Bounded scan: `registerSettingsPage({ path: '...', category: '...',
// ... })`. The interface (useSettingsRegistry.ts) always declares
// `path` then `category` as the first two fields, so a forward window
// is enough — no need to balance the object literal's braces, which
// would otherwise have to handle nested arrays/arrow functions too.
function settingsRegistryRoutes() {
  const files = [
    join(REPO_ROOT, 'frontend/app/plugins/settings.registry.ts'),
    ...readdirSync(join(REPO_ROOT, 'backend/app/modules')).sort()
      .map(name => join(REPO_ROOT, 'backend/app/modules', name, 'frontend/plugins/settings.client.ts'))
      .filter(existsSync)
  ]
  const out = []
  for (const file of files) {
    const text = readFileSync(file, 'utf8')
    const callRe = /registerSettingsPage\(\s*\{/g
    let m
    while ((m = callRe.exec(text))) {
      const window = text.slice(m.index, m.index + 400)
      const path = window.match(/path:\s*'([^']+)'/)?.[1]
      const category = window.match(/category:\s*'([^']+)'/)?.[1]
      if (path && category) {
        out.push({ module: file.includes('backend/app/modules') ? file.split('/modules/')[1].split('/')[0] : 'host', path: `/settings/${category}/${path}` })
      }
    }
  }
  return out
}

// The settings category landing (`/settings/:category`) is one real
// screen per category, not a template — DEFAULT_CATEGORIES in
// useSettingsRegistry.ts, duplicated here deliberately: that file
// exports a value, not a type, so importing it would require running
// through Nuxt's module resolution from a plain Node script.
const SETTINGS_CATEGORIES = [
  'general', 'workspace', 'people', 'clinical', 'billing',
  'communications', 'integrations', 'modules', 'account'
]

const raw = [...hostRoutes(), ...moduleFileRoutes(), ...settingsRegistryRoutes()]
const expanded = raw.flatMap(r =>
  r.path === '/settings/:category'
    ? SETTINGS_CATEGORIES.map(c => ({ module: r.module, path: `/settings/${c}` }))
    : [r]
)
const seen = new Set()
const deduped = expanded.filter((r) => {
  const key = `${r.module}\0${r.path}`
  if (seen.has(key)) return false
  seen.add(key)
  return true
})
deduped.sort((a, b) => (a.module === b.module ? a.path.localeCompare(b.path) : a.module.localeCompare(b.module)))

console.log(JSON.stringify(deduped, null, 2))
