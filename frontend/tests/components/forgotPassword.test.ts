import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ForgotPassword from '../../app/pages/forgot-password.vue'

const api = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  patch: vi.fn(),
  del: vi.fn(),
  raw: vi.fn()
}))

mockNuxtImport('useApi', () => () => api)
mockNuxtImport('useI18n', () => () => ({ t: (key: string) => key, locale: { value: 'en' } }))

describe('forgot-password.vue', () => {
  beforeEach(() => {
    api.post.mockReset()
  })

  it('blocks submission and shows a field error for an empty email', async () => {
    const wrapper = await mountSuspended(ForgotPassword)
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(api.post).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('auth.emailRequired')
  })

  it('blocks submission and shows a field error for a malformed email', async () => {
    const wrapper = await mountSuspended(ForgotPassword)
    await wrapper.find('input[type="email"]').setValue('not-an-email')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(api.post).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('auth.emailInvalid')
  })

  it('shows the generic confirmation when the request succeeds', async () => {
    api.post.mockResolvedValue({ data: null })
    const wrapper = await mountSuspended(ForgotPassword)
    await wrapper.find('input[type="email"]').setValue('someone@example.com')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(api.post).toHaveBeenCalledWith(
      '/api/v1/auth/forgot-password',
      { email: 'someone@example.com', locale: 'en' },
      { skipAuth: true, errorToast: false }
    )
    expect(wrapper.text()).toContain('auth.genericRecoveryMessage')
  })

  it('shows the exact same generic confirmation when the request fails (no enumeration signal)', async () => {
    api.post.mockRejectedValue(new Error('network error'))
    const wrapper = await mountSuspended(ForgotPassword)
    await wrapper.find('input[type="email"]').setValue('someone@example.com')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.text()).toContain('auth.genericRecoveryMessage')
  })
})
