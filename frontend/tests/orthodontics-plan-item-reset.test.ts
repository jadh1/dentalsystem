import { existsSync, readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

// GitHub #140: switching the plan in OrthoCaseSheet.vue's link-plan picker
// used to clear the item OPTIONS but leave `pickedItem` itself pointing at
// the previous plan's item, while Save only checked both ids were
// truthy — so Save could submit the new plan with the old item still
// attached. Static source checks (no mount infra for this module-layer
// component yet, same gap noted elsewhere in this session).

// Mirrors vitest.config.ts's own moduleLayersPath resolution — see
// dropdown-explicit-unset-state.test.ts's identical comment for why this
// isn't fileURLToPath(new URL(..., import.meta.url)) anymore.
const moduleLayersPath = existsSync('/module_layers')
  ? '/module_layers'
  : `${process.cwd()}/../backend/app/modules`

const source = readFileSync(
  `${moduleLayersPath}/orthodontics/frontend/components/OrthoCaseSheet.vue`,
  'utf-8'
)

describe('OrthoCaseSheet.vue plan-switch item reset', () => {
  it('resets pickedItem synchronously inside the plan watcher, before the real await', () => {
    const watcherStart = source.indexOf('watch(pickedPlan, async (id) => {')
    const watcherBlock = source.slice(watcherStart, watcherStart + 900)
    const resetIndex = watcherBlock.indexOf('pickedItem.value = \'\'')
    // The real network call, not the word "await" inside a comment.
    const firstRealAwaitIndex = watcherBlock.indexOf('await api.get')
    expect(resetIndex).toBeGreaterThan(-1)
    expect(firstRealAwaitIndex).toBeGreaterThan(-1)
    expect(resetIndex).toBeLessThan(firstRealAwaitIndex)
  })

  it('discards a stale (superseded) plan-items response via a monotonic request id', () => {
    expect(source).toContain('let pickedPlanRequestId = 0')
    expect(source).toContain('const requestId = ++pickedPlanRequestId')
    expect(source).toMatch(/if \(requestId !== pickedPlanRequestId\) return/)
  })

  it('Save requires the picked item to actually belong to the currently-loaded plan items', () => {
    expect(source).toContain('const pickedItemBelongsToPlan = computed(() =>')
    expect(source).toMatch(/pickedPlanItems\.value\.some\(it => it\.id === pickedItem\.value\)/)
    const saveFn = source.slice(
      source.indexOf('async function savePlanLink'),
      source.indexOf('async function savePlanLink') + 200
    )
    expect(saveFn).toContain('if (!canSavePlanLink.value) return')
  })

  it('the item select only renders once items are loaded, not just non-empty-length truthy', () => {
    expect(source).not.toMatch(/v-if="pickedPlanItems\.length > 0"/)
    expect(source).toContain('t(\'orthodontics.plan.loadingItems\')')
    expect(source).toContain('t(\'orthodontics.plan.loadItemsFailed\')')
    expect(source).toContain('t(\'orthodontics.plan.noItems\')')
  })
})
