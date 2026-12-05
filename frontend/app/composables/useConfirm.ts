/**
 * App-wide confirmation dialog, replacing ``window.confirm()``.
 *
 * ``await confirm({ title, message })`` resolves ``true``/``false`` —
 * same call shape as ``window.confirm()``, so existing call sites swap
 * in directly, but the dialog itself is ConfirmDialog.vue: localized,
 * themed, RTL-safe, accessible, and height-safe on small viewports.
 *
 * One overlay instance for the whole app (createSharedComposable) —
 * repeated calls across the app don't pile up separate registrations.
 */
import { createSharedComposable } from '@vueuse/core'
import ConfirmDialog from '~/components/shared/ConfirmDialog.vue'

export interface ConfirmOptions {
  title: string
  message: string
  confirmLabel?: string
  cancelLabel?: string
  confirmColor?: 'primary' | 'error' | 'warning' | 'info' | 'success' | 'neutral'
  icon?: string
}

function _useConfirm() {
  const overlay = useOverlay()
  const instance = overlay.create(ConfirmDialog, { destroyOnClose: false })

  async function confirm(options: ConfirmOptions): Promise<boolean> {
    const result = await instance.open(options).result
    return result === true
  }

  return { confirm }
}

export const useConfirm = createSharedComposable(_useConfirm)
