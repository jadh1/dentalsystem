import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

describe('RolesPage rejected-save editor behavior', () => {
  const source = readFileSync(
    `${process.cwd()}/app/components/settings/pages/RolesPage.vue`,
    'utf-8'
  )
  const saveRoleBlock = source.slice(
    source.indexOf('async function saveRole'),
    source.indexOf('async function saveRole') + 1200
  )

  it('GitHub #143: only closes the editor when createRole/updateRole actually returns a role', () => {
    // useRoles.ts's createRole/updateRole both resolve to `Role | null` —
    // null on any rejected save (duplicate name, 409, validation, ...),
    // after already toasting the error themselves. Closing the editor
    // unconditionally discards the admin's draft on every rejection
    // instead of letting them fix it in place.
    expect(saveRoleBlock).toMatch(/const saved = editingRole\.value\s*\n?\s*\?\s*await updateRole/)
    expect(saveRoleBlock).toMatch(/if \(saved\) showEditor\.value = false/)
  })

  it('never closes the editor unconditionally inside saveRole', () => {
    // A bare `showEditor.value = false` (not gated by `if (saved)`)
    // anywhere in this function would reintroduce the bug regardless of
    // what the gated line above says.
    const ungatedClose = saveRoleBlock
      .split('\n')
      .some(line => /showEditor\.value = false/.test(line) && !/if \(saved\)/.test(line))
    expect(ungatedClose).toBe(false)
  })
})
