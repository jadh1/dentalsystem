import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { describe, expect, it } from 'vitest'
import ModuleConfirmModal from '~/components/settings/modules/ModuleConfirmModal.vue'

mockNuxtImport('useI18n', () => () => ({
  t: (key: string, params?: Record<string, unknown>) => (params ? `${key}:${JSON.stringify(params)}` : key)
}))

// UModal teleports its content behind a Dialog/Presence transition that
// isn't worth fighting in a unit test — Nuxt UI's own suite covers that
// mechanism. Stubbing it to render the `#content` slot inline lets this
// test focus on what's actually ours: which copy and controls
// ModuleConfirmModal renders per `variant`.
const stubs = {
  UModal: {
    template: '<div><slot name="content" /></div>'
  }
}

describe('ModuleConfirmModal — bulk variants', () => {
  it('bulk-install shows the count-based title, message and target list', async () => {
    const wrapper = await mountSuspended(ModuleConfirmModal, {
      global: { stubs },
      props: {
        open: true,
        variant: 'bulk-install',
        scheduled: ['patients', 'budget'],
        loading: false
      }
    })
    await flushPromises()

    expect(wrapper.text()).toContain('settings.modules.confirmBulkInstall.title')
    expect(wrapper.text()).toContain('settings.modules.confirmBulkInstall.message')
    expect(wrapper.text()).toContain('patients')
    expect(wrapper.text()).toContain('budget')
    // The uninstall force checkbox never appears on install flows.
    expect(wrapper.find('[role="checkbox"]').exists()).toBe(false)
  })

  it('bulk-uninstall offers the force checkbox when forceAvailable, narrowed to the failed subset', async () => {
    const wrapper = await mountSuspended(ModuleConfirmModal, {
      global: { stubs },
      props: {
        open: true,
        variant: 'bulk-uninstall',
        scheduled: ['billing'],
        loading: false,
        error: 'billing: required by invoices',
        forceAvailable: true
      }
    })
    await flushPromises()

    expect(wrapper.text()).toContain('settings.modules.confirmBulkUninstall.title')
    expect(wrapper.text()).toContain('billing: required by invoices')
    expect(wrapper.find('[role="checkbox"]').exists()).toBe(true)
  })

  it('emits confirm with the force flag from the checkbox', async () => {
    const wrapper = await mountSuspended(ModuleConfirmModal, {
      global: { stubs },
      props: {
        open: true,
        variant: 'bulk-uninstall',
        scheduled: ['billing'],
        loading: false,
        forceAvailable: true
      }
    })
    await flushPromises()

    await wrapper.find('[role="checkbox"]').trigger('click')
    const confirmButton = wrapper.findAll('button').find(b => b.text().includes('settings.modules.actions.uninstall'))
    await confirmButton!.trigger('click')

    expect(wrapper.emitted('confirm')).toEqual([[true]])
  })
})
