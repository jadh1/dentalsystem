"""GitHub #208: modules excluded or deferred from the product by an
explicit, final product decision.

Reuses the existing module architecture (install/uninstall/mount
machinery) rather than a new entitlement system or per-plan exceptions —
one shared policy, checked at every activation path
(``ModuleService.install``/``.upgrade``, which individual, bulk and CLI
activation all funnel through; ``core.plugins.loader.mount_modules`` for
startup/runtime). ``force=True`` never bypasses this — unlike the
``installable=False`` check these modules also carry, which ``force``
*is* allowed to override for other, unrelated reasons.

Reactivation requires removing the entry here (an explicit, reviewed
engineering change) — never a runtime flag, subscription change, or
admin action alone.

Deliberately NOT altering any of the eight modules' own code, models,
migrations, tests, or ``installable``/``auto_install``/``removable``
manifest values — this file is the single, additional gate in front of
them, not a replacement for their own configuration. No module anywhere
in this codebase depends on any of the eight (checked directly, GitHub
#208 investigation) — the generic ``payment_gateways`` infrastructure,
other payment providers, billing, general taxation, payments, invoicing,
accounting exports, email notifications and shared messaging are all
structurally independent of them already.
"""

from typing import Final

#: name -> human-readable decision + reason, exactly mirroring this
#: issue's own table. ``frontend/app/config/restrictedModules.ts``
#: mirrors this same set for the UI-hiding half of the policy.
RESTRICTED_MODULES: Final[dict[str, str]] = {
    "india_gst": "Excluded — India-specific GST compliance is outside product scope.",
    "nav_online": "Excluded — Hungarian invoice reporting is outside product scope.",
    "sdi_it": "Excluded — Italian SDI electronic invoicing is outside product scope.",
    "sistema_ts": "Excluded — Italian healthcare expense reporting is outside product scope.",
    "verifactu": "Excluded — Spanish fiscal invoice verification is outside product scope.",
    "razorpay": "Excluded — this payment provider is outside product scope.",
    "sms_gateway": "Deferred — SMS gateway support is reserved for a future release.",
    "telephony": "Deferred — telephony support is reserved for a future release.",
}


def is_restricted(name: str) -> bool:
    return name in RESTRICTED_MODULES


def restriction_reason(name: str) -> str | None:
    return RESTRICTED_MODULES.get(name)
