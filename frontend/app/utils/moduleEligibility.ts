import type { ModuleInfo } from '~/types'

export function isModuleInstallEligible(module: ModuleInfo): boolean {
  return module.state === 'uninstalled' && module.in_disk && module.installable
}

export function isModuleUninstallEligible(module: ModuleInfo): boolean {
  return module.state === 'installed' && module.removable
}
