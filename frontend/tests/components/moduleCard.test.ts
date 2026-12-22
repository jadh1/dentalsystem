import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { describe, expect, it } from 'vitest'
import ModuleCard from '~/components/settings/modules/ModuleCard.vue'
import type { ModuleInfo } from '~/types'

mockNuxtImport('useI18n', () => () => ({ t: (key: string) => key }))

function makeModule(overrides: Partial<ModuleInfo> = {}): ModuleInfo {
  return {
    name: 'patients',
    version: '1.0.0',
    installed_version: null,
    state: 'uninstalled',
    category: 'official',
    removable: true,
    auto_install: false,
    installed_at: null,
    last_state_change: '2026-01-01T00:00:00Z',
    base_revision: null,
    applied_revision: null,
    error_message: null,
    error_at: null,
    summary: 'Patient records',
    depends: [],
    in_disk: true,
    installable: true,
    upgrade_available: false,
    ...overrides
  }
}

describe('ModuleCard — selection checkbox', () => {
  it('shows no checkbox when not selectable', async () => {
    const wrapper = await mountSuspended(ModuleCard, {
      props: { module: makeModule(), canWrite: true, selectable: false }
    })
    await flushPromises()

    expect(wrapper.find('[role="checkbox"]').exists()).toBe(false)
  })

  it('shows no checkbox when the user cannot write, even if selectable', async () => {
    const wrapper = await mountSuspended(ModuleCard, {
      props: { module: makeModule(), canWrite: false, selectable: true }
    })
    await flushPromises()

    expect(wrapper.find('[role="checkbox"]').exists()).toBe(false)
  })

  it('reflects the `selected` prop via aria-checked when selectable and writable', async () => {
    const wrapper = await mountSuspended(ModuleCard, {
      props: { module: makeModule(), canWrite: true, selectable: true, selected: true }
    })
    await flushPromises()

    const checkbox = wrapper.find('[role="checkbox"]')
    expect(checkbox.exists()).toBe(true)
    expect(checkbox.attributes('aria-checked')).toBe('true')
  })

  it('emits update:selected with the module name on toggle', async () => {
    const wrapper = await mountSuspended(ModuleCard, {
      props: { module: makeModule({ name: 'budget' }), canWrite: true, selectable: true, selected: false }
    })
    await flushPromises()

    await wrapper.find('[role="checkbox"]').trigger('click')

    expect(wrapper.emitted('update:selected')).toEqual([['budget', true]])
  })
})

describe('ModuleCard — business-category badges (GitHub #207)', () => {
  it('shows only the primary badge for a single-category module', async () => {
    const wrapper = await mountSuspended(ModuleCard, {
      props: { module: makeModule({ name: 'patients' }), canWrite: true }
    })
    await flushPromises()

    expect(wrapper.text()).toContain('settings.modules.businessCategory.patients')
    expect(wrapper.text()).not.toMatch(/\+\d/)
  })

  it('shows the primary badge plus a "+N" disclosure for a multi-category module', async () => {
    // imaging_ai: clinical (primary) + ai + imaging = 3 categories, "+2".
    const wrapper = await mountSuspended(ModuleCard, {
      props: { module: makeModule({ name: 'imaging_ai' }), canWrite: true }
    })
    await flushPromises()

    expect(wrapper.text()).toContain('settings.modules.businessCategory.clinical')
    expect(wrapper.text()).toContain('+2')
    expect(wrapper.text()).not.toContain('settings.modules.businessCategory.ai')
  })

  it('renders nothing business-category related for an unmapped module', async () => {
    const wrapper = await mountSuspended(ModuleCard, {
      props: { module: makeModule({ name: 'zz_totally_unmapped_module' }), canWrite: true }
    })
    await flushPromises()

    expect(wrapper.text()).not.toMatch(/\+\d/)
  })
})
