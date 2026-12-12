// Read-only dependency-license audit (SD-6 / E8), frontend half.
//
//   npx license-checker --production --json | node scripts/audit-licenses.mjs
//
// This had never been run before (no tooling existed for it at all —
// confirmed via grep across package.json, CI workflows). It mirrors
// the backend half's classification exactly (backend/scripts/audit_
// licenses.py) so both halves flag copyleft / weak-copyleft licenses
// the same way. Purely a read-only report — license-checker only
// inspects already-installed node_modules metadata, it never touches
// package.json or package-lock.json. Classification here is
// engineering input only; final sign-off on any flagged package stays
// a legal/product-owner decision.
import { readFileSync } from 'node:fs'

const COPYLEFT_RE = /(^|[^A-Za-z])(GPL|LGPL|AGPL|MPL|EPL|CDDL|CPL|OSL|EUPL|SSPL)/i

async function readStdin() {
  const chunks = []
  for await (const chunk of process.stdin) chunks.push(chunk)
  return Buffer.concat(chunks).toString('utf8')
}

const input = process.stdin.isTTY ? readFileSync(process.argv[2], 'utf8') : await readStdin()
const data = JSON.parse(input)

const flagged = []
for (const [pkg, info] of Object.entries(data)) {
  const license = Array.isArray(info.licenses) ? info.licenses.join(' OR ') : (info.licenses ?? 'UNKNOWN')
  if (COPYLEFT_RE.test(license)) {
    flagged.push({ pkg, license })
  }
}

console.log(`Total packages scanned: ${Object.keys(data).length}`)
console.log(`Copyleft / weak-copyleft flagged: ${flagged.length}`)
for (const { pkg, license } of flagged.sort((a, b) => a.pkg.localeCompare(b.pkg))) {
  console.log(` - ${pkg} | ${license}`)
}

if (flagged.length > 0) {
  console.log(
    '\nEngineering read: library use (no modification, no static linking) is the normal case for ' +
    'these. Sign-off on whether that holds for this deployment is a legal/product-owner decision, ' +
    'not an engineering self-approval.'
  )
}
