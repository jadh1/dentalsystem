/**
 * GitHub #208: modules excluded or deferred from the product by an
 * explicit, final product decision — hidden from Settings → Modules
 * (search, category filters, bulk actions, navigation) everywhere this
 * list is consulted. Mirrors
 * `backend/app/core/plugins/restricted.py`'s `RESTRICTED_MODULES`
 * exactly — the backend is the enforcement half (every activation path
 * rejects these regardless of `force`); this is the UI-hiding half.
 * Reactivation requires removing the entry from BOTH files as an
 * explicit, reviewed engineering change — never a runtime flag.
 */

export const RESTRICTED_MODULE_IDS = new Set([
  'india_gst',
  'nav_online',
  'sdi_it',
  'sistema_ts',
  'verifactu',
  'razorpay',
  'sms_gateway',
  'telephony'
])

export function isRestrictedModule(name: string): boolean {
  return RESTRICTED_MODULE_IDS.has(name)
}
