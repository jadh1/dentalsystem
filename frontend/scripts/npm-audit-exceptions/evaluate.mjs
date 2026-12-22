/**
 * Pure evaluation logic for the npm-audit exception mechanism (SB-4 redesign).
 *
 * Replaces bare package-name matching with per-advisory matching: a package is
 * only accepted if EVERY advisory id in its resolved transitive closure (its
 * own `via` entries, plus every advisory reachable by following name-only
 * `via` entries to other vulnerable packages) is individually present in the
 * accepted-advisories map and that advisory's family has not expired. A new,
 * unlisted advisory on an already-accepted package blocks the build — nothing
 * is grandfathered by package name alone.
 */

const GHSA_PATTERN = /GHSA-[0-9a-z]{4}-[0-9a-z]{4}-[0-9a-z]{4}/i

/** Extracts the GHSA id from an advisory URL, or null if none is present. */
export function extractAdvisoryId(url) {
  if (typeof url !== 'string') return null
  const match = url.match(GHSA_PATTERN)
  return match ? match[0] : null
}

/**
 * Resolves the full set of advisory ids affecting `name`, following
 * name-only `via` entries transitively. Throws on any shape that isn't a
 * well-formed npm-audit `via` array — never silently returns an empty set
 * for a package that genuinely has a finding.
 */
export function resolveAdvisoryIds(name, vulnerabilities, seen = new Set()) {
  if (seen.has(name)) return new Set()
  seen.add(name)

  const entry = vulnerabilities[name]
  if (!entry) return new Set()

  if (!Array.isArray(entry.via)) {
    throw new Error(`${name}: "via" is not an array (malformed npm audit report)`)
  }

  const ids = new Set()
  for (const item of entry.via) {
    if (typeof item === 'string') {
      for (const id of resolveAdvisoryIds(item, vulnerabilities, seen)) ids.add(id)
      continue
    }
    if (item && typeof item === 'object') {
      const id = extractAdvisoryId(item.url)
      if (!id) {
        throw new Error(
          `${name}: a "via" advisory entry has no extractable GHSA id (malformed npm audit report): ${JSON.stringify(item)}`
        )
      }
      ids.add(id)
      continue
    }
    throw new Error(`${name}: unrecognised "via" entry shape (malformed npm audit report)`)
  }
  return ids
}

/**
 * Evaluates every package in `vulnerabilities` against `advisories`
 * (advisoryId -> { family, ... }) and `families` (familySlug -> { reviewDate, ... }).
 * Returns { accepted: [{package, advisoryIds}], blocking: [{package, reason}] }.
 */
export function evaluateReport(vulnerabilities, { advisories, families, today }) {
  if (!vulnerabilities || typeof vulnerabilities !== 'object' || Array.isArray(vulnerabilities)) {
    throw new Error('evaluateReport: vulnerabilities must be an object map of package -> finding')
  }

  const accepted = []
  const blocking = []

  for (const name of Object.keys(vulnerabilities)) {
    let resolvedIds
    try {
      resolvedIds = resolveAdvisoryIds(name, vulnerabilities)
    } catch (err) {
      blocking.push({ package: name, reason: `malformed report: ${err.message}` })
      continue
    }

    if (resolvedIds.size === 0) {
      blocking.push({ package: name, reason: 'no advisory id could be resolved (malformed report)' })
      continue
    }

    let unknown = null
    let expired = null
    for (const id of resolvedIds) {
      const advisory = advisories[id]
      if (!advisory) {
        unknown = id
        break
      }
      const family = families[advisory.family]
      if (!family) {
        unknown = id
        break
      }
      if (today > family.reviewDate) {
        expired = { id, reviewDate: family.reviewDate }
        break
      }
    }

    if (unknown) {
      blocking.push({ package: name, reason: `unknown advisory ${unknown} — no exception on record` })
      continue
    }
    if (expired) {
      blocking.push({
        package: name,
        reason: `exception for ${expired.id} EXPIRED ${expired.reviewDate} — re-review`
      })
      continue
    }

    accepted.push({ package: name, advisoryIds: [...resolvedIds] })
  }

  return { accepted, blocking }
}
