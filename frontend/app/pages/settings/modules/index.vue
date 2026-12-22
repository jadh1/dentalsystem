<script setup lang="ts">
import type { ModuleInfo, ModuleState } from '~/types'
import { PERMISSIONS } from '~/config/permissions'
import {
  MODULE_BUSINESS_CATEGORIES,
  moduleMatchesAnyBusinessCategory,
  normalizeBusinessCategoryTokens
} from '~/config/moduleBusinessCategories'
import { errorMessage } from '~/utils/error'
import { isModuleInstallEligible, isModuleUninstallEligible } from '~/utils/moduleEligibility'

const { t } = useI18n()
const toast = useToast()
const { can } = usePermissions()
const modulesNav = useModules()

const admin = useModuleAdmin()

const canRead = computed(() => can(PERMISSIONS.admin.clinicRead))
const canWrite = computed(() => can(PERMISSIONS.admin.clinicWrite))

// Modal state.
type ConfirmVariant = 'install' | 'uninstall' | 'upgrade' | 'apply' | 'bulk-install' | 'bulk-uninstall'
const showConfirm = ref(false)
const confirmVariant = ref<ConfirmVariant>('install')
const confirmTargetName = ref<string | undefined>(undefined)
const confirmScheduled = ref<string[]>([])
const confirmLoading = ref(false)
const confirmError = ref<string | null>(null)
const confirmForceAvailable = ref(false)

const showDetail = ref(false)
const detailModule = ref<ModuleInfo | null>(null)

const restarting = ref(false)
// Captured when Apply is confirmed (or resumed on mount) so the overlay can
// show a concrete count instead of a generic "please wait".
const applyModuleCount = ref(0)
const elapsedSeconds = ref(0)
let elapsedTimer: ReturnType<typeof setInterval> | null = null
watch(restarting, (on) => {
  if (on) {
    elapsedSeconds.value = 0
    elapsedTimer = setInterval(() => {
      elapsedSeconds.value += 1
    }, 1000)
  } else if (elapsedTimer) {
    clearInterval(elapsedTimer)
    elapsedTimer = null
  }
})
onBeforeUnmount(() => {
  if (elapsedTimer) clearInterval(elapsedTimer)
})

const pendingModules = computed(() =>
  admin.modules.value.filter(m =>
    ['to_install', 'to_upgrade', 'to_remove'].includes(m.state)
  )
)

const hasDoctorIssues = computed(() => admin.doctor.value?.ok === false)

// --- List state (search / filter / pagination, URL-synced) --------------
const route = useRoute()
const router = useRouter()

const PAGE_SIZE = 20
const SEARCH_DEBOUNCE = 300
const isSyncingFromUrl = ref(false)

// Installed/Not-installed bucketing — see docs in the plan: `error` is a
// defensive TS union member never actually emitted by the backend's
// 6-value ModuleState enum, so it needs no bucket of its own; granular
// per-state detail stays visible via the unchanged per-card StatusBadge.
const INSTALL_STATUS_BUCKETS: Record<'installed' | 'not_installed', ModuleState[]> = {
  installed: ['installed', 'to_upgrade', 'to_remove'],
  not_installed: ['uninstalled', 'to_install', 'disabled']
}

const search = ref(String(route.query.q ?? ''))
const installStatus = ref<string[]>(
  typeof route.query.status === 'string' && route.query.status in INSTALL_STATUS_BUCKETS
    ? [route.query.status]
    : []
)
const categoryFilter = ref<string[]>(
  typeof route.query.category === 'string'
    ? route.query.category.split(',').filter(Boolean)
    : []
)
const businessCategoryFilter = ref<string[]>(
  normalizeBusinessCategoryTokens(typeof route.query.bcat === 'string' ? route.query.bcat : undefined)
)
const page = ref(Number(route.query.page) > 0 ? Number(route.query.page) : 1)

const installStatusItems = computed(() => [
  { value: 'installed', label: t('settings.modules.installStatus.installed') },
  { value: 'not_installed', label: t('settings.modules.installStatus.notInstalled') }
])
const categoryItems = computed(() => [
  { value: 'official', label: t('settings.modules.category.official') },
  { value: 'community', label: t('settings.modules.category.community') }
])
const businessCategoryItems = computed(() =>
  MODULE_BUSINESS_CATEGORIES.map(value => ({
    value,
    label: t(`settings.modules.businessCategory.${value}`)
  }))
)

const filteredModules = computed(() => {
  const q = search.value.trim().toLowerCase()
  const bucket = installStatus.value[0] as 'installed' | 'not_installed' | undefined
  const categories = categoryFilter.value
  const businessCategories = businessCategoryFilter.value
  return admin.modules.value.filter((m) => {
    if (q && !m.name.toLowerCase().includes(q) && !m.summary.toLowerCase().includes(q)) {
      return false
    }
    if (bucket && !INSTALL_STATUS_BUCKETS[bucket].includes(m.state)) {
      return false
    }
    if (categories.length > 0 && !categories.includes(m.category)) {
      return false
    }
    if (businessCategories.length > 0 && !moduleMatchesAnyBusinessCategory(m.name, businessCategories)) {
      return false
    }
    return true
  })
})

const totalPages = computed(() => Math.max(1, Math.ceil(filteredModules.value.length / PAGE_SIZE)))

const paginatedModules = computed(() => {
  const start = (page.value - 1) * PAGE_SIZE
  return filteredModules.value.slice(start, start + PAGE_SIZE)
})

// Keep the URL page in range when filters shrink the result set.
watch([filteredModules, page], () => {
  if (page.value > totalPages.value) {
    page.value = totalPages.value
  }
})

// Search/filter changes replace the URL entry; paging pushes one so the
// browser Back button walks pages.
let fromSearchOrFilterReset = false

function pushUrl(mode: 'replace' | 'push' = 'replace') {
  const next = { ...route.query }
  delete next.q
  delete next.status
  delete next.category
  delete next.bcat
  delete next.page
  const q = search.value.trim()
  if (q) next.q = q
  if (installStatus.value[0]) next.status = installStatus.value[0]
  if (categoryFilter.value.length) next.category = categoryFilter.value.join(',')
  if (businessCategoryFilter.value.length) next.bcat = businessCategoryFilter.value.join(',')
  if (page.value > 1) next.page = String(page.value)

  const cur = route.query
  let changed = false
  const allKeys = new Set([...Object.keys(cur), ...Object.keys(next)])
  for (const key of allKeys) {
    const a = next[key] ?? ''
    const b = (Array.isArray(cur[key]) ? (cur[key] as string[]).join(',') : (cur[key] as string)) ?? ''
    if (a !== b) {
      changed = true
      break
    }
  }
  if (changed) router[mode]({ query: next })
}

// Debounced: reset to page 1 and sync the URL once typing pauses. Skipped
// while restoring state from the URL (back/forward).
let searchTimer: ReturnType<typeof setTimeout> | null = null
watch(search, () => {
  if (isSyncingFromUrl.value) return
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = setTimeout(() => {
    searchTimer = null
    fromSearchOrFilterReset = true
    page.value = 1
    pushUrl() // no-op when the page watcher already pushed
    fromSearchOrFilterReset = false
  }, SEARCH_DEBOUNCE)
})
onBeforeUnmount(() => {
  if (searchTimer) clearTimeout(searchTimer)
})

// Reset page to 1 and update URL on filter change
watch([installStatus, categoryFilter, businessCategoryFilter], () => {
  if (isSyncingFromUrl.value) return
  fromSearchOrFilterReset = true
  page.value = 1
  pushUrl()
})

watch(page, () => {
  if (!isSyncingFromUrl.value) {
    if (fromSearchOrFilterReset) {
      pushUrl()
      fromSearchOrFilterReset = false
    } else {
      pushUrl('push')
    }
  }
})

// Restore state from URL without triggering watchers
watch(
  () => route.query,
  async (q) => {
    isSyncingFromUrl.value = true

    const parsedSearch = String(q.q ?? '')
    // Skip while a debounced push is pending: the URL still holds the
    // previous value and would clobber what the user is typing.
    if (!searchTimer && parsedSearch !== search.value) search.value = parsedSearch

    const parsedStatus = typeof q.status === 'string' && q.status in INSTALL_STATUS_BUCKETS ? [q.status] : []
    if (JSON.stringify(parsedStatus) !== JSON.stringify(installStatus.value)) {
      installStatus.value = parsedStatus
    }

    const parsedCategory = typeof q.category === 'string' ? q.category.split(',').filter(Boolean) : []
    if (JSON.stringify(parsedCategory) !== JSON.stringify(categoryFilter.value)) {
      categoryFilter.value = parsedCategory
    }

    const parsedBusinessCategory = normalizeBusinessCategoryTokens(typeof q.bcat === 'string' ? q.bcat : undefined)
    if (JSON.stringify(parsedBusinessCategory) !== JSON.stringify(businessCategoryFilter.value)) {
      businessCategoryFilter.value = parsedBusinessCategory
    }

    const nextPage = Number(q.page) > 0 ? Number(q.page) : 1
    if (nextPage !== page.value) page.value = nextPage

    await nextTick()
    isSyncingFromUrl.value = false
  },
  { deep: true }
)

function resetFilters() {
  search.value = ''
  installStatus.value = []
  categoryFilter.value = []
  businessCategoryFilter.value = []
  page.value = 1
}

// --- Bulk selection (name-keyed; survives pagination/filter changes) ----
const selected = ref<Set<string>>(new Set())
const byName = computed(() => new Map(admin.modules.value.map(m => [m.name, m])))

const selectableFilteredModules = computed(() =>
  filteredModules.value.filter(m => isModuleInstallEligible(m) || isModuleUninstallEligible(m))
)
const allSelected = computed(() =>
  selectableFilteredModules.value.length > 0
  && selectableFilteredModules.value.every(m => selected.value.has(m.name))
)
function countSelected(predicate: (m: ModuleInfo) => boolean): number {
  let count = 0
  for (const name of selected.value) {
    const module = byName.value.get(name)
    if (module && predicate(module)) count += 1
  }
  return count
}
const selectedInstallCount = computed(() => countSelected(isModuleInstallEligible))
const selectedUninstallCount = computed(() => countSelected(isModuleUninstallEligible))

function toggleSelected(name: string, value: boolean) {
  const next = new Set(selected.value)
  if (value) next.add(name)
  else next.delete(name)
  selected.value = next
}

function toggleSelectAll() {
  const next = new Set(selected.value)
  if (allSelected.value) {
    for (const m of selectableFilteredModules.value) next.delete(m.name)
  } else {
    for (const m of selectableFilteredModules.value) next.add(m.name)
  }
  selected.value = next
}

function clearSelection() {
  selected.value = new Set()
}

// Prune selections that are no longer actionable (e.g. after Apply Changes
// moved a module out of either eligible state) — but never in reaction to
// filter/search/page changes, so switching filters never silently drops a
// selection the user made under a different view.
watch(admin.modules, () => {
  const next = new Set<string>()
  for (const name of selected.value) {
    const module = byName.value.get(name)
    if (module && (isModuleInstallEligible(module) || isModuleUninstallEligible(module))) {
      next.add(name)
    }
  }
  if (next.size !== selected.value.size) selected.value = next
})

onMounted(async () => {
  if (!canRead.value) {
    return
  }
  try {
    await admin.refresh()
  } catch (err: unknown) {
    toast.add({
      title: t('common.error'),
      description: errorMessage(err, t('common.networkError')),
      color: 'error'
    })
    return
  }

  // Note: a non-empty `status.pending` here only means some module is in
  // `to_install`/`to_upgrade`/`to_remove` — i.e. scheduled, not necessarily
  // mid-restart (see `ModuleService.status()`). That's the normal "Pending
  // changes" banner state, not evidence of an in-flight restart, so it must
  // never trigger the blocking overlay on its own: a restart genuinely in
  // flight makes `admin.refresh()` above fail (backend unreachable), which
  // already returns early — there is no reachable-but-still-restarting state
  // to resume into here.
})

function openInstallConfirm(name: string) {
  confirmVariant.value = 'install'
  confirmTargetName.value = name
  confirmScheduled.value = computeInstallPreview(name)
  confirmError.value = null
  confirmForceAvailable.value = false
  showConfirm.value = true
}

function openUninstallConfirm(name: string) {
  confirmVariant.value = 'uninstall'
  confirmTargetName.value = name
  confirmScheduled.value = []
  confirmError.value = null
  confirmForceAvailable.value = false
  showConfirm.value = true
}

function openUpgradeConfirm(name: string) {
  confirmVariant.value = 'upgrade'
  confirmTargetName.value = name
  confirmScheduled.value = []
  confirmError.value = null
  confirmForceAvailable.value = false
  showConfirm.value = true
}

function openApplyConfirm() {
  // Belt-and-suspenders duplicate-submission guard: the button already
  // disables itself while `restarting` (Nuxt UI's `UButton` loading state),
  // but this makes the rule explicit at the handler level too.
  if (restarting.value) return
  confirmVariant.value = 'apply'
  confirmTargetName.value = undefined
  confirmScheduled.value = pendingModules.value.map(m => m.name)
  confirmError.value = null
  confirmForceAvailable.value = false
  showConfirm.value = true
}

function openBulkInstallConfirm() {
  const names = [...selected.value].filter((n) => {
    const module = byName.value.get(n)
    return module && isModuleInstallEligible(module)
  })
  if (names.length === 0) return
  confirmVariant.value = 'bulk-install'
  confirmTargetName.value = undefined
  confirmScheduled.value = names
  confirmError.value = null
  confirmForceAvailable.value = false
  showConfirm.value = true
}

function openBulkUninstallConfirm() {
  const names = [...selected.value].filter((n) => {
    const module = byName.value.get(n)
    return module && isModuleUninstallEligible(module)
  })
  if (names.length === 0) return
  confirmVariant.value = 'bulk-uninstall'
  confirmTargetName.value = undefined
  confirmScheduled.value = names
  confirmError.value = null
  confirmForceAvailable.value = false
  showConfirm.value = true
}

function viewDetails(name: string) {
  const module = admin.modules.value.find(m => m.name === name)
  if (!module) {
    return
  }
  detailModule.value = module
  showDetail.value = true
}

// GitHub #148 (DF-147): `install`/`upgrade` can genuinely schedule
// nothing (already installed, already pending/up to date) — the
// backend's own 202 already distinguishes this via an empty
// `scheduled` list (`requires_restart: bool(scheduled)`), but the UI
// used to show the identical "scheduled" toast either way. Only
// `install`/`upgrade` carry a reliable signal here; `uninstall`'s own
// endpoint always reports `scheduled: [name]` even on its no-op path,
// so it isn't included (a backend-side gap, out of this fix's scope).
function notifyScheduled(scheduled: string[]) {
  toast.add({
    title: scheduled.length > 0
      ? t('settings.modules.toasts.scheduled')
      : t('settings.modules.toasts.noChanges'),
    color: 'success'
  })
}

// GitHub #148: the mutation above already succeeded — `admin.install`/
// `uninstall`/`upgrade` no longer let a trailing refresh failure read
// back as a rejected mutation (see `refreshAfterMutation` in
// useModuleAdmin.ts), but that refresh failure is still real and the
// displayed list can be stale. Surface it as its own warning with a
// read-only retry, never by resubmitting the mutation.
function notifyStaleListIfNeeded() {
  if (!admin.error.value) return
  toast.add({
    title: t('settings.modules.toasts.staleList'),
    color: 'warning',
    actions: [{ label: t('common.retry'), onClick: () => admin.refresh() }]
  })
}

async function onConfirm(force: boolean) {
  const name = confirmTargetName.value
  confirmLoading.value = true
  confirmError.value = null
  try {
    if (confirmVariant.value === 'install' && name) {
      const scheduled = await admin.install(name, force)
      notifyScheduled(scheduled)
      notifyStaleListIfNeeded()
      showConfirm.value = false
    } else if (confirmVariant.value === 'uninstall' && name) {
      await admin.uninstall(name, force)
      toast.add({
        title: t('settings.modules.toasts.scheduled'),
        color: 'success'
      })
      notifyStaleListIfNeeded()
      showConfirm.value = false
    } else if (confirmVariant.value === 'upgrade' && name) {
      const scheduled = await admin.upgrade(name)
      notifyScheduled(scheduled)
      notifyStaleListIfNeeded()
      showConfirm.value = false
    } else if (confirmVariant.value === 'apply') {
      // Close the modal BEFORE awaiting the long restart/poll: `restarting`
      // is already true by this point (set synchronously inside runApply,
      // before its first await), so the existing full-screen overlay takes
      // over immediately instead of sitting hidden behind a still-open
      // modal with no progress text for up to 3 minutes.
      applyModuleCount.value = pendingModules.value.length
      showConfirm.value = false
      await runApply()
    } else if (confirmVariant.value === 'bulk-install' || confirmVariant.value === 'bulk-uninstall') {
      await onBulkConfirm(confirmVariant.value, force)
    }
  } catch (err: unknown) {
    const detail = errorMessage(err, t('common.error'))
    confirmError.value = detail
    // If uninstall was blocked by reverse-deps or removable=false, offer force.
    if (
      (confirmVariant.value === 'uninstall' || confirmVariant.value === 'bulk-uninstall')
      && /required by|removable=False/.test(detail)
    ) {
      confirmForceAvailable.value = true
    }
  } finally {
    confirmLoading.value = false
  }
}

async function onBulkConfirm(variant: 'bulk-install' | 'bulk-uninstall', force: boolean) {
  const names = confirmScheduled.value
  const result = variant === 'bulk-install'
    ? await admin.bulkInstall(names, force)
    : await admin.bulkUninstall(names, force)

  if (result.succeeded.length > 0) {
    const next = new Set(selected.value)
    for (const n of result.succeeded) next.delete(n)
    selected.value = next
  }

  if (result.failed.length === 0) {
    toast.add({
      title: t('settings.modules.toasts.scheduled'),
      color: 'success'
    })
    notifyStaleListIfNeeded()
    showConfirm.value = false
    return
  }

  if (result.succeeded.length > 0) {
    toast.add({
      title: t('settings.modules.toasts.bulkPartial', {
        succeeded: result.succeeded.length,
        failed: result.failed.length
      }),
      color: 'warning'
    })
  }
  // Narrow the modal to just the failed subset so a retry (optionally with
  // force) doesn't re-attempt the ones that already succeeded.
  confirmScheduled.value = result.failed.map(f => f.name)
  confirmError.value = result.failed.map(f => `${f.name}: ${f.error}`).join('; ')
  if (variant === 'bulk-uninstall' && result.failed.some(f => /required by|removable=False/.test(f.error))) {
    confirmForceAvailable.value = true
  }
}

async function runApply() {
  // GitHub #149: captured BEFORE the restart/poll even starts, so an
  // unrelated module's pre-existing or concurrent error/pending state can
  // never be mistaken for *this* operation's own outcome.
  const requestedNames = pendingModules.value.map(m => m.name)
  restarting.value = true
  try {
    await admin.restart()
  } catch (err: unknown) {
    restarting.value = false
    toast.add({
      title: t('settings.modules.restart.failed'),
      description: errorMessage(err, t('settings.modules.restart.failed')),
      color: 'error'
    })
    return
  }
  await handleApplyOutcome(await admin.pollUntilSettled({ names: requestedNames }), requestedNames)
}

/**
 * Render the outcome of a poll started by `runApply()`. `'failed'` only
 * fires when the backend itself recorded an `error_message` for one of
 * `requestedNames` (GitHub #149 — scoped, not the system-wide queue) — a
 * timeout or network blip during the restart (`'unknown'`) is never
 * presented as a failure, since the install may well still be in progress
 * or may already have completed.
 */
async function handleApplyOutcome(
  outcome: Awaited<ReturnType<typeof admin.pollUntilSettled>>,
  requestedNames: string[]
): Promise<void> {
  restarting.value = false
  // Best-effort refresh so the list reflects the new state when reachable;
  // a still-failing refresh here must not override the poll's own verdict.
  try {
    await admin.refresh()
    await modulesNav.ensureLoaded(true)
  } catch {
    // Backend may still be unreachable right at the poll boundary — the
    // list simply stays stale until the next successful refresh.
  }

  if (outcome.status === 'failed') {
    const errored = (admin.status.value?.errored ?? []).filter(name => requestedNames.includes(name))
    toast.add({
      title: t('settings.modules.restart.failed'),
      description: (errored.length > 0 ? errored : requestedNames).join(', '),
      color: 'error'
    })
  } else if (outcome.status === 'unknown') {
    toast.add({
      title: t('settings.modules.restart.statusUnknown'),
      color: 'warning'
    })
  } else {
    // GitHub #149: an empty pending/errored queue only means the backend
    // finished *scheduling* work — it does not by itself prove a just-
    // requested module actually mounted. `doctor()`'s own
    // `missing_dependencies` (GitHub #150: now also flags a dependency
    // that exists but isn't active, not just one that's missing outright)
    // is the one place that distinguishes a real mount failure from a
    // genuine success once the queue has drained.
    const unmountable = (admin.doctor.value?.missing_dependencies ?? [])
      .filter(d => requestedNames.includes(d.module))
    if (unmountable.length > 0) {
      toast.add({
        title: t('settings.modules.restart.mountIncomplete'),
        description: unmountable.map(d => `${d.module}: ${d.missing}`).join(', '),
        color: 'warning'
      })
    } else {
      toast.add({
        title: t('settings.modules.toasts.applied'),
        color: 'success'
      })
    }
  }
}

// Rough install preview: module + every uninstalled dep recursively. The
// authoritative chain is computed server-side and returned in `scheduled`
// after the install call; this is only for the confirmation modal.
function computeInstallPreview(name: string): string[] {
  const seen = new Set<string>()
  const out: string[] = []
  function visit(current: string) {
    if (seen.has(current)) {
      return
    }
    seen.add(current)
    const module = byName.value.get(current)
    if (!module) {
      return
    }
    for (const dep of module.depends) {
      const depModule = byName.value.get(dep)
      if (depModule && depModule.state !== 'installed') {
        visit(dep)
      }
    }
    out.push(current)
  }
  visit(name)
  return out
}
</script>

<template>
  <div class="space-y-6">
    <div>
      <SettingsBackLink
        to="/settings"
        :label="t('settings.title')"
      />
      <h1 class="text-display text-default">
        {{ t('settings.modules.title') }}
      </h1>
      <p class="text-muted mt-1">
        {{ t('settings.modules.subtitle') }}
      </p>
    </div>

    <div
      v-if="!canRead"
      class="rounded-md border border-default p-6 text-sm text-muted"
    >
      {{ t('common.forbidden', 'Acceso denegado') }}
    </div>

    <template v-else>
      <!-- Doctor banner -->
      <ModuleDoctorBanner
        v-if="hasDoctorIssues && admin.doctor.value"
        :report="admin.doctor.value"
      />

      <!-- Pending changes banner -->
      <div
        v-if="pendingModules.length > 0"
        class="rounded-md border border-[var(--color-info-soft)] bg-[var(--color-info-soft)] px-4 py-3 flex items-center justify-between gap-3 flex-wrap"
      >
        <div class="text-sm">
          <span class="font-semibold">
            {{ t('settings.modules.pending.banner') }}
          </span>
          <span class="ms-1 text-subtle">
            {{ pendingModules.map(m => m.name).join(', ') }}
          </span>
        </div>
        <UButton
          v-if="canWrite"
          color="primary"
          icon="i-lucide-play"
          :loading="restarting"
          @click="openApplyConfirm"
        >
          {{ t('settings.modules.pending.apply') }}
        </UButton>
      </div>

      <!-- Loading skeleton -->
      <div
        v-if="admin.loading.value && admin.modules.value.length === 0"
        class="space-y-3"
      >
        <USkeleton class="h-24 w-full" />
        <USkeleton class="h-24 w-full" />
        <USkeleton class="h-24 w-full" />
      </div>

      <!-- Error state -->
      <UAlert
        v-else-if="admin.error.value && admin.modules.value.length === 0"
        color="error"
        icon="i-lucide-x-circle"
        :title="t('common.error')"
        :description="admin.error.value"
        :actions="[{ label: t('common.retry'), onClick: () => admin.refresh() }]"
      />

      <!-- Module list -->
      <div
        v-else
        class="space-y-3"
      >
        <!-- Search + install-status + category filters -->
        <FilterBar
          :active-count="installStatus.length + categoryFilter.length + businessCategoryFilter.length"
          @reset="resetFilters"
        >
          <template #search>
            <SearchBar
              v-model="search"
              :placeholder="t('settings.modules.searchPlaceholder')"
              max-width="max-w-xs"
            />
          </template>
          <FilterChipMulti
            v-model="installStatus"
            :items="installStatusItems"
            :multiple="false"
            :label="t('settings.modules.filterInstallStatus')"
            icon="i-lucide-circle-dot"
          />
          <FilterChipMulti
            v-model="businessCategoryFilter"
            :items="businessCategoryItems"
            :label="t('settings.modules.filterBusinessCategory')"
            icon="i-lucide-layout-grid"
          />
          <FilterChipMulti
            v-model="categoryFilter"
            :items="categoryItems"
            :label="t('settings.modules.filterCategory')"
            icon="i-lucide-tag"
          />
        </FilterBar>

        <!-- Bulk selection toolbar -->
        <ModuleBulkToolbar
          v-if="canWrite && selectableFilteredModules.length > 0"
          :selected-count="selected.size"
          :installable-selected-count="selectedInstallCount"
          :uninstallable-selected-count="selectedUninstallCount"
          :all-selected="allSelected"
          @toggle-select-all="toggleSelectAll"
          @bulk-install="openBulkInstallConfirm"
          @bulk-uninstall="openBulkUninstallConfirm"
          @clear-selection="clearSelection"
        />

        <!-- Empty result set -->
        <div
          v-if="filteredModules.length === 0"
          class="rounded-md border border-default p-8 text-center text-sm text-muted"
        >
          {{ t('lists.empty.description') }}
        </div>

        <!-- Paginated cards -->
        <template v-else>
          <ModuleCard
            v-for="module in paginatedModules"
            :key="module.name"
            :module="module"
            :can-write="canWrite"
            :selectable="isModuleInstallEligible(module) || isModuleUninstallEligible(module)"
            :selected="selected.has(module.name)"
            @install="openInstallConfirm"
            @uninstall="openUninstallConfirm"
            @upgrade="openUpgradeConfirm"
            @view-details="viewDetails"
            @update:selected="toggleSelected"
          />

          <PaginationBar
            :page="page"
            :total-pages="totalPages"
            :total="filteredModules.length"
            :page-size="PAGE_SIZE"
            @update:page="(v) => (page = v)"
          />
        </template>
      </div>
    </template>

    <!-- Confirmation modal -->
    <ModuleConfirmModal
      v-model:open="showConfirm"
      :variant="confirmVariant"
      :module-name="confirmTargetName"
      :scheduled="confirmScheduled"
      :loading="confirmLoading"
      :error="confirmError"
      :force-available="confirmForceAvailable"
      @confirm="onConfirm"
    />

    <!-- Detail modal -->
    <ModuleDetailModal
      v-model:open="showDetail"
      :module="detailModule"
    />

    <!-- Restart overlay -->
    <div
      v-if="restarting"
      class="fixed inset-0 z-50 flex items-center justify-center bg-[var(--color-bg-muted)]/80 backdrop-blur-sm"
    >
      <div class="rounded-md border border-default bg-[var(--color-bg-surface)] p-6 flex items-center gap-3">
        <UIcon
          name="i-lucide-loader-2"
          class="w-6 h-6 animate-spin will-change-transform text-primary-accent shrink-0"
        />
        <span class="text-default">
          {{ applyModuleCount > 0
            ? t('settings.modules.restart.inProgressDetail', { count: applyModuleCount, seconds: elapsedSeconds })
            : t('settings.modules.restart.inProgress') }}
        </span>
      </div>
    </div>
  </div>
</template>
