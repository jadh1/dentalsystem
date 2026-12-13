#!/usr/bin/env node
/**
 * Blocking wrapper around `npm audit` (SB-4).
 *
 * Runs `npm audit --json`, then fails CI unless every vulnerable package
 * reported belongs to the explicitly named, dated exception family below
 * (everything downstream of the `nuxt@4.4.2` pin — ADR 0054). A finding in
 * any package outside this family fails the build; so does any family
 * member still showing up after the exception's own review date.
 *
 * The expiration date is NOT hardcoded here — it's parsed from the ADR
 * card's own "Review date: YYYY-MM-DD" line at run time (reviewDateFromAdr).
 * A literal date duplicated in this file would drift silently from the ADR
 * the moment one gets edited and not the other; the ADR stays the single
 * source of truth, and editing its date is enough to change what's enforced.
 *
 * Adding a package to this allowlist without a matching ADR exception card
 * is not permitted by policy (CLAUDE.md § Dependency vulnerability
 * management) — this script mirrors what the ADR already decided, it does
 * not make that decision.
 */

import { execSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'

const REPO_ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', '..')
const CARD = 'docs/adr/0054-nuxt-pin-vulnerability-exception.md'

function reviewDateFromAdr(card) {
  const text = readFileSync(join(REPO_ROOT, card), 'utf8')
  const match = text.match(/Review date:\s*(\d{4}-\d{2}-\d{2})/)
  if (!match) {
    throw new Error(`${card}: no 'Review date: YYYY-MM-DD' line found`)
  }
  return match[1]
}

// Every package confirmed (SA-5 reconciliation, 2026-12-11) to trace to the
// nuxt@4.4.2 pin's own @nuxt/kit version floor — not independently fixable.
const ACCEPTED_PACKAGES = new Set([
  'nuxt',
  '@nuxt/schema',
  '@nuxt/nitro-server',
  '@nuxt/vite-builder',
  'css-select',
  'css-what',
  'svgo',
  'postcss-svgo',
  'cssnano',
  'cssnano-preset-default',
  '@nuxt/devtools',
  '@nuxt/devtools-kit',
  'simple-git',
  '@simple-git/argv-parser',
  'vue-i18n',
  '@intlify/core',
  '@intlify/core-base',
  '@intlify/message-compiler',
  '@intlify/shared',
  'vitest',
  '@vitest/mocker',
  'tinypool',
  '@nuxt/test-utils',
  '@nuxt/ui'
])

function main() {
  let raw
  try {
    raw = execSync('npm audit --json --package-lock-only', {
      encoding: 'utf8',
      maxBuffer: 1024 * 1024 * 16
    })
  } catch (err) {
    // npm audit exits non-zero whenever it finds anything — the JSON is on stdout regardless.
    raw = err.stdout
  }

  let report
  try {
    report = JSON.parse(raw)
  } catch {
    console.error('npm audit produced non-JSON output; failing closed.')
    console.error(raw)
    process.exit(1)
  }

  const vulns = report.vulnerabilities ?? {}
  const names = Object.keys(vulns)
  if (names.length === 0) {
    console.log('npm audit: no findings.')
    process.exit(0)
  }

  const today = new Date().toISOString().slice(0, 10)
  const expires = reviewDateFromAdr(CARD)
  const accepted = []
  const blocking = []

  for (const name of names) {
    if (ACCEPTED_PACKAGES.has(name)) {
      if (today <= expires) {
        accepted.push(`${name} (accepted until ${expires}, ${CARD})`)
      } else {
        blocking.push(`${name} — EXCEPTION EXPIRED ${expires}, re-review ${CARD}`)
      }
    } else {
      blocking.push(`${name} — no exception on record`)
    }
  }

  for (const line of accepted) console.log(`ACCEPTED: ${line}`)
  for (const line of blocking) console.error(`BLOCKING: ${line}`)

  if (blocking.length > 0) {
    console.error(`\n${blocking.length} finding(s) have no current exception — failing the build.`)
    process.exit(1)
  }

  console.log(`\n${accepted.length} finding(s), all covered by a current, dated exception.`)
  process.exit(0)
}

main()
