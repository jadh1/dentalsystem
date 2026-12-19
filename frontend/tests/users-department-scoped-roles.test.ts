import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

describe('GitHub #144: department-scoped roles in user create/edit', () => {
  const useUsersSource = readFileSync(`${process.cwd()}/app/composables/useUsers.ts`, 'utf-8')
  const createModalSource = readFileSync(
    `${process.cwd()}/app/components/settings/users/UserCreateModal.vue`,
    'utf-8'
  )
  const usersPageSource = readFileSync(
    `${process.cwd()}/app/components/settings/pages/UsersPage.vue`,
    'utf-8'
  )

  it('useUsers.ts carries department_id through to availableRoles and surfaces a fetch error', () => {
    expect(useUsersSource).toContain('department_id: r.department_id')
    expect(useUsersSource).toContain('rolesFetchError')
  })

  it('UserCreateModal.vue disables department-scoped roles instead of letting the form submit one', () => {
    expect(createModalSource).toMatch(/disabled:\s*role\.department_id\s*!==\s*null/)
    expect(createModalSource).toContain('departmentScopedRoleDisabledHelp')
  })

  it('UsersPage.vue flags a role/department mismatch and blocks save', () => {
    expect(usersPageSource).toContain('editRoleDepartmentMismatch')
    expect(usersPageSource).toMatch(/if \(!editing\.value \|\| editRoleDepartmentMismatch\.value\) return/)
    expect(usersPageSource).toMatch(/:disabled="editRoleDepartmentMismatch"/)
  })
})
