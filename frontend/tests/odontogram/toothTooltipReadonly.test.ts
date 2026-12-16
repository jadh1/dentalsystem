import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { describe, expect, it } from 'vitest'
// Module-layer Vue SFCs are imported through the `module_layers/<name>`
// symlink, matching the convention in tests/payments/refundConfirmModal.test.ts.
import ToothTooltip from '../../module_layers/odontogram/frontend/components/odontogram/ToothTooltip.vue'

mockNuxtImport('useI18n', () => () => ({
  t: (key: string) => key,
  locale: { value: 'en' }
}))

const treatments = [
  {
    id: 't1',
    status: 'existing',
    treatment_type: 'filling_composite',
    notes: null,
    surfaces: [],
    performed_at: null
  }
]

describe('ToothTooltip readonly gating', () => {
  it('emits editTreatment on click when not readonly', async () => {
    const wrapper = await mountSuspended(ToothTooltip, {
      props: { toothNumber: 14, treatments }
    })
    await wrapper.find('.treatment-item').trigger('click')
    expect(wrapper.emitted('editTreatment')).toBeTruthy()
  })

  it('does not emit editTreatment on click when readonly', async () => {
    const wrapper = await mountSuspended(ToothTooltip, {
      props: { toothNumber: 14, treatments, readonly: true }
    })
    await wrapper.find('.treatment-item').trigger('click')
    expect(wrapper.emitted('editTreatment')).toBeFalsy()
  })
})
