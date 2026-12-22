import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

describe('GitHub #153: clinic accent scoping', () => {
  it('default.vue (the authenticated layout) applies the clinic accent', () => {
    const source = readFileSync(`${process.cwd()}/app/layouts/default.vue`, 'utf-8')
    expect(source).toMatch(/useClinicAccent\(\)/)
  })

  it('guest.vue never applies a clinic accent, so login/register always render the default theme', () => {
    const source = readFileSync(`${process.cwd()}/app/layouts/guest.vue`, 'utf-8')
    expect(source).not.toMatch(/useClinicAccent/)
  })
})
