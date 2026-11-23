import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { describe, expect, it } from 'vitest'
import ModuleBulkToolbar from '~/components/settings/modules/ModuleBulkToolbar.vue'

mockNuxtImport('useI18n', () => () => ({ t: (key: string, params?: Record<string, unknown>) => (params ? `${key}:${JSON.stringify(params)}` : key) }))

function findButtonByText(wrapper: { findAll: (s: string) => { text: () => string }[] }, text: string) {
  return wrapper.findAll('button').find(b => b.text().includes(text))
}

describe('ModuleBulkToolbar', () => {
  it('shows only the select-all control when nothing is selected', async () => {
    const wrapper = await mountSuspended(ModuleBulkToolbar, {
      props: {
        selectedCount: 0,
        installableSelectedCount: 0,
        uninstallableSelectedCount: 0,
        allSelected: false
      }
    })
    await flushPromises()

    expect(wrapper.text()).not.toContain('settings.modules.bulk.selectedCount')
    expect(findButtonByText(wrapper, 'settings.modules.bulk.install')).toBeUndefined()
    expect(findButtonByText(wrapper, 'settings.modules.bulk.uninstall')).toBeUndefined()
    expect(findButtonByText(wrapper, 'settings.modules.bulk.clear')).toBeUndefined()
  })

  it('shows install/uninstall/clear actions once something is selected', async () => {
    const wrapper = await mountSuspended(ModuleBulkToolbar, {
      props: {
        selectedCount: 3,
        installableSelectedCount: 2,
        uninstallableSelectedCount: 1,
        allSelected: false
      }
    })
    await flushPromises()

    expect(wrapper.text()).toContain('settings.modules.bulk.selectedCount')
    expect(findButtonByText(wrapper, 'settings.modules.bulk.install')).toBeDefined()
    expect(findButtonByText(wrapper, 'settings.modules.bulk.uninstall')).toBeDefined()
    expect(findButtonByText(wrapper, 'settings.modules.bulk.clear')).toBeDefined()
  })

  it('hides the install button when nothing selected is install-eligible', async () => {
    const wrapper = await mountSuspended(ModuleBulkToolbar, {
      props: {
        selectedCount: 1,
        installableSelectedCount: 0,
        uninstallableSelectedCount: 1,
        allSelected: false
      }
    })
    await flushPromises()

    expect(findButtonByText(wrapper, 'settings.modules.bulk.install:')).toBeUndefined()
    expect(findButtonByText(wrapper, 'settings.modules.bulk.uninstall')).toBeDefined()
  })

  it('emits toggleSelectAll on the select-all checkbox', async () => {
    const wrapper = await mountSuspended(ModuleBulkToolbar, {
      props: {
        selectedCount: 0,
        installableSelectedCount: 0,
        uninstallableSelectedCount: 0,
        allSelected: false
      }
    })
    await flushPromises()

    await wrapper.find('[role="checkbox"]').trigger('click')

    expect(wrapper.emitted('toggleSelectAll')).toHaveLength(1)
  })

  it('emits bulkInstall, bulkUninstall and clearSelection from their buttons', async () => {
    const wrapper = await mountSuspended(ModuleBulkToolbar, {
      props: {
        selectedCount: 2,
        installableSelectedCount: 1,
        uninstallableSelectedCount: 1,
        allSelected: false
      }
    })
    await flushPromises()

    await findButtonByText(wrapper, 'settings.modules.bulk.install')!.trigger('click')
    expect(wrapper.emitted('bulkInstall')).toHaveLength(1)

    await findButtonByText(wrapper, 'settings.modules.bulk.uninstall')!.trigger('click')
    expect(wrapper.emitted('bulkUninstall')).toHaveLength(1)

    await findButtonByText(wrapper, 'settings.modules.bulk.clear')!.trigger('click')
    expect(wrapper.emitted('clearSelection')).toHaveLength(1)
  })
})
