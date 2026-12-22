#!/usr/bin/env node
/**
 * Blocking wrapper around `npm audit` (SB-4, redesigned 2026-12-19).
 *
 * Runs `npm audit --json`, then fails CI unless every vulnerability finding's
 * FULL resolved advisory closure (its own advisories plus every advisory
 * inherited transitively through other vulnerable dependencies — see
 * npm-audit-exceptions/evaluate.mjs) is individually named in the registry
 * at npm-audit-exceptions/data.mjs and that advisory's family has not
 * expired. A bare package name is never sufficient on its own: a brand-new,
 * unlisted advisory on an already-accepted package still fails the build.
 *
 * Adding anything to the registry without a matching, evidence-based ADR
 * exception card is not permitted by policy (CLAUDE.md § Dependency
 * vulnerability management) — this script mirrors what the ADR already
 * decided, it does not make that decision.
 */

import { execSync } from 'node:child_process'
import { evaluateReport } from './npm-audit-exceptions/evaluate.mjs'
import { ADVISORIES, FAMILIES } from './npm-audit-exceptions/data.mjs'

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
  if (Object.keys(vulns).length === 0) {
    console.log('npm audit: no findings.')
    process.exit(0)
  }

  const today = new Date().toISOString().slice(0, 10)
  let result
  try {
    result = evaluateReport(vulns, { advisories: ADVISORIES, families: FAMILIES, today })
  } catch (err) {
    console.error(`npm audit report failed structural validation; failing closed: ${err.message}`)
    process.exit(1)
  }

  for (const { package: name, advisoryIds } of result.accepted) {
    console.log(`ACCEPTED: ${name} — ${advisoryIds.join(', ')}`)
  }
  for (const { package: name, reason } of result.blocking) {
    console.error(`BLOCKING: ${name} — ${reason}`)
  }

  if (result.blocking.length > 0) {
    console.error(`\n${result.blocking.length} finding(s) have no current exception — failing the build.`)
    process.exit(1)
  }

  console.log(`\n${result.accepted.length} finding(s), all covered by a current, dated, advisory-scoped exception.`)
  process.exit(0)
}

main()
