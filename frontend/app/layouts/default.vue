<script setup lang="ts">
import { groupNavigationItems } from '~/utils/navigation'

const { t } = useI18n()
const auth = useAuth()
const clinic = useClinic()
const { navigationItems, ensureLoaded } = useModules()
const { init: initDensity } = useDensity()
// GitHub #153: live clinic accent. Only applied here, never in guest.vue,
// so login/register always render the default theme.
useClinicAccent()
const { isTablet } = useBreakpoint()
const route = useRoute()
const { public: { productName } } = useRuntimeConfig()

// Pull the backend-driven nav on mount + on every route change, so
// sidebar reflects module installs/upgrades without a full reload.
// ensureLoaded enforces a 60s freshness window internally.
// Await on server so modules:active lands in the SSR payload — otherwise
// the client hydrates with active=null, then flips branches once the
// fetch resolves, briefly filtering the sidebar down to just Inicio.
if (import.meta.server) {
  // Resolve the active clinic FIRST: `useClinic()` above also kicks off
  // its own resolution via an `immediate: true` watcher, but that
  // watcher's callback is async and not awaited by calling `useClinic()`
  // — so without this, `ensureLoaded()` below can run while
  // `currentClinic` is still null, and `useApi()`'s clinic_id
  // auto-injection then omits the param entirely. That was invisible
  // with one membership (the backend default was unambiguous); once an
  // account has more than one clinic, `get_clinic_context` correctly
  // 400s ("clinic_id is required: this account has access to multiple
  // clinics") — surfacing as a silent `useModules` fetch failure that
  // degrades the sidebar to host-shell-only on every SSR render. A
  // redundant resolution here (the watcher's own call may already be
  // in flight) is a harmless duplicate GET, not a correctness issue —
  // both resolve to the same clinic.
  await clinic.fetchClinic()
  await ensureLoaded()
} else {
  ensureLoaded()
}

watch(
  () => auth.isAuthenticated.value,
  (authed) => {
    if (authed) ensureLoaded(true)
  }
)

watch(
  () => route.path,
  () => {
    ensureLoaded()
    // Close mobile drawer on any navigation
    if (mobileNavOpen.value) mobileNavOpen.value = false
  }
)

// Sidebar state (desktop/tablet)
const isSidebarCollapsed = useState('sidebar:collapsed', () => false)

// Mobile drawer state (ephemeral — does not persist)
const mobileNavOpen = ref(false)

// Persist sidebar + init density on client
onMounted(() => {
  const savedState = localStorage.getItem('sidebar:collapsed')
  if (savedState !== null) {
    isSidebarCollapsed.value = savedState === 'true'
  } else if (isTablet.value) {
    // Tablet default: collapsed sidebar for more canvas space
    isSidebarCollapsed.value = true
  }
  initDensity()
})

function toggleSidebar() {
  isSidebarCollapsed.value = !isSidebarCollapsed.value
  if (import.meta.client) {
    localStorage.setItem('sidebar:collapsed', String(isSidebarCollapsed.value))
  }
}

async function handleLogout() {
  await auth.logout()
}

const settingsItem = computed(() => navigationItems.value.find(i => i.to === '/settings'))
const mainNavItems = computed(() => navigationItems.value.filter(i => i.to !== '/settings'))

// Collapsible sidebar sections (issue #232): headers are expandable,
// never links. Collapsed map persists in localStorage like the sidebar
// itself (`sidebar:collapsed`); every section starts expanded. When the
// sidebar itself is collapsed, labels are hidden anyway so items render
// flat as before. Loaded in onMounted: the useState initializer runs on
// the server during SSR and hydrates without re-running, so reading
// localStorage there would forget the state on every reload.
const collapsedSections = useState<Record<string, boolean>>('sidebar:nav:collapsed', () => ({}))
onMounted(() => {
  try {
    const saved = JSON.parse(localStorage.getItem('sidebar:nav:collapsed') || '{}')
    if (saved && typeof saved === 'object') collapsedSections.value = saved
  } catch {
    collapsedSections.value = {}
  }
})
const mainNavGroups = computed(() => groupNavigationItems(mainNavItems.value))
// Flat entries (no section) for the drawer and the expanded sidebar;
// the collapsed icon-only sidebar renders everything flat.
const mainNavFlat = computed(() => mainNavGroups.value.flat)
const sidebarItems = computed(
  () => isSidebarCollapsed.value ? mainNavItems.value : mainNavFlat.value
)
function toggleSection(key: string) {
  collapsedSections.value = { ...collapsedSections.value, [key]: !collapsedSections.value[key] }
  if (import.meta.client) {
    localStorage.setItem('sidebar:nav:collapsed', JSON.stringify(collapsedSections.value))
  }
}
function sectionLabel(key: string): string {
  return t(`nav.sections.${key}`, key)
}

// Check if nav item is active
function isActive(to: string): boolean {
  if (to === '/') {
    return route.path === '/'
  }
  if (route.path === to) {
    return true
  }
  if (route.path.startsWith(to + '/')) {
    const moreSpecificNavItem = navigationItems.value.find(item =>
      item.to !== to
      && item.to.length > to.length
      && route.path.startsWith(item.to)
    )
    return !moreSpecificNavItem
  }
  return false
}
</script>

<template>
  <div class="min-h-screen flex bg-canvas">
    <!-- Desktop/tablet sidebar (hidden on mobile) -->
    <aside
      class="hidden md:flex fixed inset-y-0 start-0 z-50 flex-col bg-surface-muted transition-[width] duration-150 ease-out"
      :class="isSidebarCollapsed ? 'w-16' : 'w-60'"
    >
      <!-- Logo -->
      <div class="flex items-center h-14 px-4">
        <NuxtLink
          to="/"
          class="flex items-center gap-2 overflow-hidden"
          :aria-label="productName"
        >
          <img
            :src="'/branding/logo-icon.svg'"
            alt=""
            width="32"
            height="32"
            class="shrink-0"
          >
          <span
            v-if="!isSidebarCollapsed"
            class="text-h2 text-default truncate"
          >
            {{ productName }}
          </span>
        </NuxtLink>
      </div>

      <!-- Navigation -->
      <nav class="flex-1 px-2 py-2 space-y-1 overflow-y-auto">
        <NavRow
          v-for="item in sidebarItems"
          :key="item.to"
          :to="item.to"
          :label="item.label"
          :icon="item.icon"
          :active="isActive(item.to)"
          :hide-label="isSidebarCollapsed"
        />
        <div
          v-for="group in mainNavGroups.groups"
          v-show="!isSidebarCollapsed"
          :key="group.key"
          class="contents"
        >
          <button
            type="button"
            :aria-expanded="!collapsedSections[group.key]"
            :aria-controls="`nav-section-${group.key}`"
            class="w-full flex items-center gap-2 px-3 py-3 text-caption text-subtle uppercase tracking-wide hover:text-default"
            @click="toggleSection(group.key)"
          >
            <span
              :id="`nav-section-${group.key}-label`"
              class="truncate"
            >{{ sectionLabel(group.key) }}</span>
            <UIcon
              name="i-lucide-chevron-down"
              class="w-4 h-4 shrink-0 transition-transform"
              :class="{ 'rotate-180': !collapsedSections[group.key] }"
            />
          </button>
          <div
            v-show="!collapsedSections[group.key]"
            :id="`nav-section-${group.key}`"
            role="region"
            :aria-labelledby="`nav-section-${group.key}-label`"
            class="space-y-1"
          >
            <NavRow
              v-for="item in group.items"
              :key="item.to"
              :to="item.to"
              :label="item.label"
              :icon="item.icon"
              :active="isActive(item.to)"
            />
          </div>
        </div>
      </nav>

      <!-- User section -->
      <div class="px-3 py-3 border-t border-subtle">
        <div
          v-if="auth.user.value"
          class="flex items-center gap-3"
          :class="isSidebarCollapsed ? 'flex-col' : ''"
        >
          <UAvatar
            :alt="auth.user.value.first_name"
            size="sm"
            class="shrink-0"
          />
          <div
            v-if="!isSidebarCollapsed"
            class="flex-1 min-w-0"
          >
            <p class="text-ui text-default truncate">
              {{ auth.user.value.first_name }} {{ auth.user.value.last_name }}
            </p>
            <p class="text-caption text-subtle truncate">
              {{ auth.user.value.email }}
            </p>
          </div>
          <NuxtLink
            v-if="settingsItem"
            :to="settingsItem.to"
            :title="settingsItem.label"
            :aria-label="settingsItem.label"
            class="shrink-0 p-1.5 rounded-token-md transition-colors"
            :class="[
              isActive(settingsItem.to)
                ? 'bg-[var(--color-primary-soft)] text-[var(--color-primary-soft-text)]'
                : 'text-muted hover:bg-surface hover:text-default'
            ]"
          >
            <UIcon
              :name="settingsItem.icon"
              class="w-[18px] h-[18px]"
            />
          </NuxtLink>
        </div>
      </div>
    </aside>

    <!-- Mobile drawer nav -->
    <USlideover
      v-model:open="mobileNavOpen"
      side="left"
      :title="t('nav.menu', 'Menú')"
      :ui="{ content: 'w-72 max-w-[80vw] bg-surface-muted' }"
    >
      <template #content>
        <div class="flex flex-col h-full">
          <!-- Logo -->
          <div class="flex items-center justify-between h-14 px-4">
            <NuxtLink
              to="/"
              class="flex items-center gap-2 overflow-hidden"
              :aria-label="productName"
              @click="mobileNavOpen = false"
            >
              <img
                :src="'/branding/logo-icon.svg'"
                alt=""
                width="32"
                height="32"
                class="shrink-0"
              >
              <span class="text-h2 text-default truncate">{{ productName }}</span>
            </NuxtLink>
            <UButton
              variant="ghost"
              color="neutral"
              size="sm"
              icon="i-lucide-x"
              :aria-label="t('nav.close', 'Cerrar')"
              @click="mobileNavOpen = false"
            />
          </div>

          <!-- Navigation -->
          <nav class="flex-1 px-2 py-2 space-y-1 overflow-y-auto">
            <NavRow
              v-for="item in mainNavFlat"
              :key="item.to"
              :to="item.to"
              :label="item.label"
              :icon="item.icon"
              :active="isActive(item.to)"
              padded="roomy"
            />
            <div
              v-for="group in mainNavGroups.groups"
              :key="group.key"
              class="contents"
            >
              <button
                type="button"
                :aria-expanded="!collapsedSections[group.key]"
                :aria-controls="`nav-section-m-${group.key}`"
                class="w-full flex items-center gap-2 px-3 py-3 text-caption text-subtle uppercase tracking-wide"
                @click="toggleSection(group.key)"
              >
                <span
                  :id="`nav-section-m-${group.key}-label`"
                  class="truncate"
                >{{ sectionLabel(group.key) }}</span>
                <UIcon
                  name="i-lucide-chevron-down"
                  class="w-4 h-4 shrink-0 transition-transform"
                  :class="{ 'rotate-180': !collapsedSections[group.key] }"
                />
              </button>
              <div
                v-show="!collapsedSections[group.key]"
                :id="`nav-section-m-${group.key}`"
                role="region"
                :aria-labelledby="`nav-section-m-${group.key}-label`"
                class="space-y-1"
              >
                <NavRow
                  v-for="item in group.items"
                  :key="item.to"
                  :to="item.to"
                  :label="item.label"
                  :icon="item.icon"
                  :active="isActive(item.to)"
                  padded="roomy"
                />
              </div>
            </div>
          </nav>

          <!-- User section -->
          <div class="px-3 py-3 border-t border-subtle">
            <div
              v-if="auth.user.value"
              class="flex items-center gap-3"
            >
              <UAvatar
                :alt="auth.user.value.first_name"
                size="sm"
                class="shrink-0"
              />
              <div class="flex-1 min-w-0">
                <p class="text-ui text-default truncate">
                  {{ auth.user.value.first_name }} {{ auth.user.value.last_name }}
                </p>
                <p class="text-caption text-subtle truncate">
                  {{ auth.user.value.email }}
                </p>
              </div>
              <NuxtLink
                v-if="settingsItem"
                :to="settingsItem.to"
                :title="settingsItem.label"
                :aria-label="settingsItem.label"
                class="shrink-0 p-2 rounded-token-md transition-colors"
                :class="[
                  isActive(settingsItem.to)
                    ? 'bg-[var(--color-primary-soft)] text-[var(--color-primary-soft-text)]'
                    : 'text-muted hover:bg-surface hover:text-default'
                ]"
              >
                <UIcon
                  :name="settingsItem.icon"
                  class="w-5 h-5"
                />
              </NuxtLink>
            </div>
          </div>
        </div>
      </template>
    </USlideover>

    <!-- Main column -->
    <div
      class="flex-1 flex flex-col min-w-0 transition-[margin] duration-150 ease-out"
      :class="isSidebarCollapsed ? 'md:ms-16' : 'md:ms-60'"
    >
      <DemoBanner />

      <!-- Header -->
      <header class="sticky top-0 z-40 flex items-center h-14 px-3 sm:px-4 bg-surface border-b border-subtle">
        <!-- Mobile hamburger -->
        <UButton
          class="md:hidden"
          variant="ghost"
          color="neutral"
          size="sm"
          icon="i-lucide-menu"
          :aria-label="t('nav.openMenu', 'Abrir menú')"
          @click="mobileNavOpen = true"
        />

        <!-- Desktop sidebar toggle -->
        <UButton
          class="hidden md:inline-flex"
          variant="ghost"
          color="neutral"
          size="sm"
          :icon="isSidebarCollapsed ? 'i-lucide-panel-left-open' : 'i-lucide-panel-left-close'"
          :aria-label="t('nav.toggleSidebar', 'Alternar barra lateral')"
          @click="toggleSidebar"
        />

        <!-- Clinic name / switcher — client-only to avoid SSR/CSR hydration
             text mismatch ("Clínica" placeholder vs loaded clinic name).
             Phase 4 Batch 5: a plain label when the user belongs to one
             clinic (unchanged from before), a real switcher when they
             belong to more than one — there was previously no way to
             operate on any clinic but the first membership at all. -->
        <ClientOnly>
          <div class="ms-3 sm:ms-4 flex items-center gap-2 min-w-0">
            <UIcon
              name="i-lucide-building-2"
              class="w-4 h-4 text-subtle shrink-0"
            />
            <!-- `USelect`, not `USelectMenu`: reka-ui's underlying
                 `ComboboxTrigger` (which `USelectMenu` wraps) sets its own
                 `aria-label` to the selected item's display label, which
                 wins over this component's consumer-supplied `aria-label`
                 prop regardless of what's passed — confirmed live (the
                 rendered button's `aria-label` was literally the clinic's
                 own name, e.g. "Clínica Dental Demo", never "Switch
                 clinic"), the root cause of the e2e clinic-switching
                 suite's `getByRole('button', { name: /switch clinic/i })`
                 never matching. `USelect`'s simpler `SelectTrigger`
                 primitive binds `$attrs` directly on the trigger with no
                 such override — confirmed working via the existing
                 `catalog.selectCategory` consumer
                 (`catalog/settings/catalog/index.vue`). No search needed
                 here (a handful of clinics), so the plainer component is
                 also the right fit, not just the accessible one. -->
            <USelect
              v-if="clinic.hasMultipleClinics.value"
              :model-value="clinic.currentClinic.value?.id"
              :items="clinic.clinics.value"
              value-key="id"
              label-key="name"
              variant="none"
              class="text-ui text-muted truncate max-w-48"
              :aria-label="t('nav.switchClinic', 'Cambiar de clínica')"
              @update:model-value="(id: string) => id !== clinic.currentClinic.value?.id && clinic.switchClinic(id)"
            />
            <span
              v-else
              class="text-ui text-muted truncate"
            >
              {{ clinic.clinicName.value || t('nav.defaultClinicName') }}
            </span>
          </div>
        </ClientOnly>

        <div class="flex-1" />

        <!-- Right actions -->
        <div class="flex items-center gap-1">
          <NotificationBell />
          <HelpButton />
          <DensityToggle />
          <UColorModeButton />
          <UButton
            variant="ghost"
            color="neutral"
            size="sm"
            icon="i-lucide-log-out"
            :aria-label="t('auth.logout')"
            @click="handleLogout"
          >
            <span class="hidden sm:inline">{{ t('auth.logout') }}</span>
          </UButton>
        </div>
      </header>

      <!-- Page content -->
      <main class="flex-1 p-3 sm:p-4 md:p-6 min-w-0 overflow-x-hidden">
        <!--
          Global banner slot for compliance modules (Verifactu rejected
          alerts, certificate expiry warnings, etc.). Modules register
          their banners via `useModuleSlots`; the layout knows nothing
          about them.
        -->
        <OnboardingGuideBar />
        <EmailVerificationBanner />
        <!--
          ClientOnly is load-bearing: slot registrations happen in
          `plugins/slots.client.ts` files, so during SSR this slot is
          empty while the client renders one wrapper per registered
          banner — a layout-level hydration mismatch that blows away
          the page content in <main> (surfaced by india_gst, #210).
          Banners self-reveal after an onMounted fetch anyway, so
          client-only rendering loses nothing.
        -->
        <ClientOnly>
          <ModuleSlot
            name="app.banners"
            :ctx="{}"
          />
        </ClientOnly>
        <slot />
      </main>

      <!--
        Global overlay slot for agent surfaces (the copilot drawer, and
        future voice). Registered components teleport to <body>; nothing
        renders inline here. The layout knows nothing about them.
        ClientOnly for the same reason as app.banners above: overlay
        registrations happen in `plugins/*.client.ts`, so the slot is
        empty during SSR while the client renders the registered
        components — a per-page hydration mismatch otherwise (#258).
      -->
      <ClientOnly>
        <ModuleSlot
          name="app.overlays"
          :ctx="{}"
        />
      </ClientOnly>
    </div>
  </div>
</template>
