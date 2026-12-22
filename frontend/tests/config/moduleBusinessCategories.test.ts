import { existsSync, readdirSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import {
  getModuleBusinessCategories,
  getModulePrimaryBusinessCategory,
  MODULE_BUSINESS_CATEGORIES,
  MODULE_BUSINESS_CATEGORY_BY_NAME,
  moduleMatchesAnyBusinessCategory,
  normalizeBusinessCategoryTokens
} from '~/config/moduleBusinessCategories'

describe('getModuleBusinessCategories — resolver (GitHub #207)', () => {
  it('returns the single legacy category for an unchanged module', () => {
    expect(getModuleBusinessCategories('patients')).toEqual(['patients'])
  })

  it('returns an ordered, multi-membership list with the primary first', () => {
    expect(getModuleBusinessCategories('imaging_ai')).toEqual(['clinical', 'ai', 'imaging'])
  })

  it('keeps imaging_viewer in Clinical and adds Imaging, per the spec', () => {
    expect(getModuleBusinessCategories('imaging_viewer')).toEqual(['clinical', 'imaging'])
  })

  it('keeps copilot and reports in Platform and adds AI/Analytics', () => {
    expect(getModuleBusinessCategories('copilot')).toEqual(['platform', 'ai'])
    expect(getModuleBusinessCategories('reports')).toEqual(['platform', 'analytics', 'financial'])
  })

  it('derives financial from billing/accounting membership without a second list', () => {
    expect(getModuleBusinessCategories('billing')).toContain('financial')
    expect(getModuleBusinessCategories('payments')).toContain('financial')
    expect(getModuleBusinessCategories('budget')).toContain('financial')
    expect(getModuleBusinessCategories('catalog')).toContain('financial')
    expect(getModuleBusinessCategories('treasury')).toContain('financial')
    expect(getModuleBusinessCategories('expenses')).toContain('financial')
    expect(getModuleBusinessCategories('accounting_export')).toContain('financial')
  })

  it('never includes financial for a non-financial, non-reports module', () => {
    expect(getModuleBusinessCategories('patients')).not.toContain('financial')
    expect(getModuleBusinessCategories('agenda')).not.toContain('financial')
  })

  it('adds calendar_sync under Scheduling (primary) and Integrations', () => {
    expect(getModuleBusinessCategories('calendar_sync')).toEqual(['scheduling', 'integrations'])
  })

  it('adds Staff to staff_tasks/staff_attendance/schedules without displacing Scheduling', () => {
    expect(getModuleBusinessCategories('staff_tasks')).toEqual(['scheduling', 'staff'])
    expect(getModuleBusinessCategories('staff_attendance')).toEqual(['scheduling', 'staff'])
    expect(getModuleBusinessCategories('schedules')).toEqual(['scheduling', 'staff'])
  })

  it('adds Scheduling/Communications to recalls/recall_reminders without displacing Patients', () => {
    expect(getModuleBusinessCategories('recalls')).toEqual(['patients', 'scheduling'])
    expect(getModuleBusinessCategories('recall_reminders')).toEqual(['patients', 'scheduling', 'communications'])
  })

  it('adds Documents to prescriptions without displacing Clinical', () => {
    expect(getModuleBusinessCategories('prescriptions')).toEqual(['clinical', 'documents'])
  })

  it('adds Integrations to the integration-shaped modules', () => {
    expect(getModuleBusinessCategories('integrations')).toEqual(['platform', 'integrations'])
    expect(getModuleBusinessCategories('whatsapp_kapso')).toEqual(['communications', 'integrations'])
    expect(getModuleBusinessCategories('whatsapp_webhook')).toEqual(['communications', 'integrations'])
    expect(getModuleBusinessCategories('payment_gateways')).toEqual(['billing', 'integrations', 'financial'])
  })

  it('returns an empty list for an unmapped module', () => {
    expect(getModuleBusinessCategories('zz_totally_unmapped_module')).toEqual([])
  })
})

describe('getModulePrimaryBusinessCategory', () => {
  it('returns the first (legacy) assignment, not a newly-added one', () => {
    expect(getModulePrimaryBusinessCategory('imaging_ai')).toBe('clinical')
    expect(getModulePrimaryBusinessCategory('calendar_sync')).toBe('scheduling')
  })

  it('returns undefined for an unmapped module', () => {
    expect(getModulePrimaryBusinessCategory('zz_totally_unmapped_module')).toBeUndefined()
  })
})

describe('moduleMatchesAnyBusinessCategory — OR-semantics predicate (GitHub #207)', () => {
  it('matches with no filter selected (no-op)', () => {
    expect(moduleMatchesAnyBusinessCategory('patients', [])).toBe(true)
  })

  it('AI only matches Copilot and Imaging AI, not Imaging Viewer', () => {
    expect(moduleMatchesAnyBusinessCategory('copilot', ['ai'])).toBe(true)
    expect(moduleMatchesAnyBusinessCategory('imaging_ai', ['ai'])).toBe(true)
    expect(moduleMatchesAnyBusinessCategory('imaging_viewer', ['ai'])).toBe(false)
  })

  it('Imaging only matches Viewer and Imaging AI, not Copilot', () => {
    expect(moduleMatchesAnyBusinessCategory('imaging_viewer', ['imaging'])).toBe(true)
    expect(moduleMatchesAnyBusinessCategory('imaging_ai', ['imaging'])).toBe(true)
    expect(moduleMatchesAnyBusinessCategory('copilot', ['imaging'])).toBe(false)
  })

  it('AI + Imaging together still match Imaging AI exactly once (OR, not AND)', () => {
    expect(moduleMatchesAnyBusinessCategory('imaging_ai', ['ai', 'imaging'])).toBe(true)
  })

  it('Scheduling or Integrations both discover Calendar Sync', () => {
    expect(moduleMatchesAnyBusinessCategory('calendar_sync', ['scheduling'])).toBe(true)
    expect(moduleMatchesAnyBusinessCategory('calendar_sync', ['integrations'])).toBe(true)
    expect(moduleMatchesAnyBusinessCategory('calendar_sync', ['scheduling', 'integrations'])).toBe(true)
  })

  it('Financial matches billing/accounting-tagged modules and reports', () => {
    for (const name of ['billing', 'payments', 'budget', 'catalog', 'treasury', 'expenses', 'accounting_export', 'reports']) {
      expect(moduleMatchesAnyBusinessCategory(name, ['financial'])).toBe(true)
    }
  })

  it('an unmapped module never matches any category filter', () => {
    expect(moduleMatchesAnyBusinessCategory('zz_totally_unmapped_module', ['clinical'])).toBe(false)
  })
})

describe('normalizeBusinessCategoryTokens — URL query normalization (GitHub #207)', () => {
  it('parses a simple comma-separated value', () => {
    expect(normalizeBusinessCategoryTokens('ai,imaging')).toEqual(['ai', 'imaging'])
  })

  it('preserves legacy multi-category links (e.g. bcat=billing,accounting)', () => {
    expect(normalizeBusinessCategoryTokens('billing,accounting')).toEqual(['billing', 'accounting'])
  })

  it('dedupes repeated tokens', () => {
    expect(normalizeBusinessCategoryTokens('ai,ai,imaging')).toEqual(['ai', 'imaging'])
  })

  it('drops unknown/invalid tokens instead of blanking the whole catalog', () => {
    expect(normalizeBusinessCategoryTokens('ai,not-a-real-category,imaging')).toEqual(['ai', 'imaging'])
  })

  it('drops blank tokens from stray commas', () => {
    expect(normalizeBusinessCategoryTokens('ai,,imaging,')).toEqual(['ai', 'imaging'])
  })

  it('returns [] for undefined/non-string input', () => {
    expect(normalizeBusinessCategoryTokens(undefined)).toEqual([])
  })

  it('returns [] when every token is invalid', () => {
    expect(normalizeBusinessCategoryTokens('not-a-real-category')).toEqual([])
  })
})

describe('MODULE_BUSINESS_CATEGORY_BY_NAME — map integrity', () => {
  it('every direct list is nonempty with no internal duplicates', () => {
    for (const [name, categories] of Object.entries(MODULE_BUSINESS_CATEGORY_BY_NAME)) {
      expect(categories.length, `${name} has an empty category list`).toBeGreaterThan(0)
      expect(new Set(categories).size, `${name} has a duplicate category`).toBe(categories.length)
    }
  })

  it('every directly-assigned category ID is a known, valid category', () => {
    const valid = new Set(MODULE_BUSINESS_CATEGORIES)
    for (const [name, categories] of Object.entries(MODULE_BUSINESS_CATEGORY_BY_NAME)) {
      for (const c of categories) {
        expect(valid.has(c), `${name} has unknown category "${c}"`).toBe(true)
      }
    }
  })

  it('financial is never directly assigned — it must always be derived', () => {
    for (const [name, categories] of Object.entries(MODULE_BUSINESS_CATEGORY_BY_NAME)) {
      expect(categories.includes('financial' as never), `${name} directly lists 'financial'`).toBe(false)
    }
  })
})

/**
 * GitHub #207's own definition-of-done: "Add a CI check against the
 * authoritative module catalog that flags missing assignments, stale
 * mappings and invalid keys." The issue's own investigation found exactly
 * one gap this way (calendar_sync, 60 directories vs. 59 mappings) — this
 * test is what would have caught it, and fails the same way on any future
 * module added without a matching category assignment, or any mapping left
 * behind for a module that no longer exists on disk.
 *
 * Mirrors the existing `MODULE_LAYERS_PATH` resolution pattern used by
 * `no-hardcoded-regional-locale.test.ts`: `/module_layers` inside the
 * backend container, `../backend/app/modules` from a local checkout.
 */
const MODULES_ROOT = existsSync('/module_layers') ? '/module_layers' : `${process.cwd()}/../backend/app/modules`

// Modules excluded/deferred by GitHub #208's final product decision are
// intentionally never shown on the module admin screen (see
// `~/config/restrictedModules.ts`), so a missing business-category
// assignment for one of them is not a gap this check should flag.
const RESTRICTED_FOR_CATALOG_CHECK = new Set([
  'india_gst', 'nav_online', 'sdi_it', 'sistema_ts', 'verifactu', 'razorpay', 'sms_gateway', 'telephony'
])

function discoveredModuleDirs(): string[] {
  if (!existsSync(MODULES_ROOT)) return []
  return readdirSync(MODULES_ROOT, { withFileTypes: true })
    .filter(e => e.isDirectory() && !e.name.startsWith('_') && !e.name.startsWith('.'))
    .map(e => e.name)
}

describe('Module catalog consistency (GitHub #207 CI check)', () => {
  const dirs = discoveredModuleDirs()

  it.skipIf(dirs.length === 0)('every backend module directory has a business-category assignment', () => {
    const missing = dirs.filter(
      name => !RESTRICTED_FOR_CATALOG_CHECK.has(name) && !MODULE_BUSINESS_CATEGORY_BY_NAME[name]
    )
    expect(missing, 'modules missing from MODULE_BUSINESS_CATEGORY_BY_NAME').toEqual([])
  })

  it.skipIf(dirs.length === 0)('no stale mapping for a module directory that no longer exists', () => {
    const dirSet = new Set(dirs)
    const stale = Object.keys(MODULE_BUSINESS_CATEGORY_BY_NAME).filter(name => !dirSet.has(name))
    expect(stale, 'mapping entries with no matching backend module directory').toEqual([])
  })
})
