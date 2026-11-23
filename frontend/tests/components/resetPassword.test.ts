import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'
import { flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ResetPassword from '../../app/pages/reset-password.vue'

const api = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  patch: vi.fn(),
  del: vi.fn(),
  raw: vi.fn()
}))

let routeQuery: Record<string, string> = {}

mockNuxtImport('useApi', () => () => api)
mockNuxtImport('useI18n', () => () => ({ t: (key: string) => key }))
mockNuxtImport('useRoute', () => () => ({ query: routeQuery }))

describe('reset-password.vue', () => {
  beforeEach(() => {
    api.post.mockReset()
    routeQuery = { token: 'a-valid-looking-token' }
  })

  it('shows an invalid-link message and no form when the token is missing', async () => {
    routeQuery = {}
    const wrapper = await mountSuspended(ResetPassword)

    expect(wrapper.find('form').exists()).toBe(false)
    expect(wrapper.text()).toContain('auth.resetPasswordInvalidToken')
  })

  it('blocks submission on a too-short password', async () => {
    const wrapper = await mountSuspended(ResetPassword)
    await wrapper.find('input[autocomplete="new-password"]').setValue('short1')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(api.post).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('setup.passwordTooShort')
  })

  it('blocks submission when the confirmation does not match', async () => {
    const wrapper = await mountSuspended(ResetPassword)
    const inputs = wrapper.findAll('input[autocomplete="new-password"]')
    await inputs[0].setValue('ValidPass1234')
    await inputs[1].setValue('SomethingElse1234')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(api.post).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('setup.passwordMismatch')
  })

  it('submits the token and new password, shows success, and never auto-logs in', async () => {
    api.post.mockResolvedValue({ data: null })
    const wrapper = await mountSuspended(ResetPassword)
    const inputs = wrapper.findAll('input[autocomplete="new-password"]')
    await inputs[0].setValue('ValidPass1234')
    await inputs[1].setValue('ValidPass1234')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(api.post).toHaveBeenCalledWith(
      '/api/v1/auth/reset-password',
      { token: 'a-valid-looking-token', password: 'ValidPass1234' },
      { skipAuth: true, errorToast: false }
    )
    expect(wrapper.text()).toContain('auth.resetPasswordSuccess')
    // No session/auto-login side effect of any kind — just the generic
    // success copy and a link back to /login (design: "no auto-login").
    expect(wrapper.text()).not.toContain('access_token')
  })

  it('shows the invalid/expired-token message on a 400', async () => {
    api.post.mockRejectedValue({ statusCode: 400 })
    const wrapper = await mountSuspended(ResetPassword)
    const inputs = wrapper.findAll('input[autocomplete="new-password"]')
    await inputs[0].setValue('ValidPass1234')
    await inputs[1].setValue('ValidPass1234')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.text()).toContain('auth.resetPasswordInvalidToken')
  })

  it('shows the weak-password message on a 422', async () => {
    api.post.mockRejectedValue({ statusCode: 422 })
    const wrapper = await mountSuspended(ResetPassword)
    const inputs = wrapper.findAll('input[autocomplete="new-password"]')
    await inputs[0].setValue('ValidPass1234')
    await inputs[1].setValue('ValidPass1234')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.text()).toContain('setup.passwordWeak')
  })

  it('toggles password visibility independently for each field', async () => {
    const wrapper = await mountSuspended(ResetPassword)
    const toggles = wrapper.findAll('button[aria-label="auth.showPassword"]')
    expect(toggles).toHaveLength(2)

    await toggles[0].trigger('click')
    const inputs = wrapper.findAll('input[autocomplete="new-password"]')
    expect(inputs[0].attributes('type')).toBe('text')
    expect(inputs[1].attributes('type')).toBe('password')
  })
})
