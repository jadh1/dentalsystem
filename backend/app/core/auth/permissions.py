"""Role-permission mappings for RBAC.

This file is the source of truth ONLY for **core** permissions
(admin.users.*, admin.clinic.*, agents.*). Module-namespaced grants
live in each module's ``manifest.role_permissions`` and are merged in
by :func:`get_role_permissions` at lookup time.

Adding a new module never requires editing this file: declare the
per-role grants in the module's manifest and they flow through
automatically. When a module is uninstalled (and removed from the
in-memory registry), its grants disappear from the merged set.

Future direction: replace the hardcoded core map with a DB-driven
table so clinics can define custom roles per tenant.
"""

from typing import Final

# Valid roles - order matters for UI display
ROLES: Final[list[str]] = [
    "admin",
    "dentist",
    "hygienist",
    "assistant",
    "receptionist",
]

# Roles that imply ``ClinicMembership.is_professional`` at creation.
# The flag — not the role — is what agenda/schedules/treatment_plan
# query, so a solo admin-dentist can be marked professional without
# needing a second account (Telegram report, 2026-07-31).
PROFESSIONAL_ROLES: Final[tuple[str, ...]] = ("dentist", "hygienist")

# Core permissions (not from modules)
CORE_PERMISSIONS: Final[list[str]] = [
    "admin.users.read",
    "admin.users.write",
    "admin.clinic.read",
    "admin.clinic.write",
    # Role / permission management (issue #46)
    "admin.roles.read",
    "admin.roles.write",
    # Department management (Phase 4 Batch 4)
    "admin.departments.read",
    "admin.departments.write",
    # Organization membership management (Phase 4 Batch 10, ADR 0048) —
    # gates router_organizations.py's member-management endpoints.
    # Granted to the organization-system roles below via
    # ORG_ROLE_PERMISSIONS, never via ROLE_PERMISSIONS (a clinic role,
    # even admin's "*", must never satisfy require_org_permission — see
    # ADR 0048 §4's explicit non-goal).
    "admin.organizations.read",
    "admin.organizations.write",
    # Platform membership management (platform administration foundation,
    # 2026-12-10) — gates router_platform.py's admin-provisioning
    # endpoints. Granted to platform_owner only via its "*" wildcard in
    # PLATFORM_ROLE_PERMISSIONS, deliberately absent from
    # platform_admin's own grant list — see that dict's own comment.
    "platform.admins.manage",
    "platform.whatsapp_quota.read",
    "platform.whatsapp_quota.write",
    "platform.whatsapp_usage.read",
    # Shared Dentisflow-owned WhatsApp sender (GitHub #389, 2026-12-23):
    # registering/enabling/disabling the platform number, authorizing a
    # clinic's contractual participation, and the emergency kill switch.
    # Deliberately platform-scoped, not clinic-scoped — a clinic admin
    # must never be able to activate or disable a number shared across
    # other clinics.
    "platform.whatsapp_shared_sender.read",
    "platform.whatsapp_shared_sender.write",
    # Organization-level email configuration hierarchy (SUB-J, 2026-12-11).
    # org_email_settings.* is organization-scoped (ORG_ROLE_PERMISSIONS'
    # org_admin wildcard already covers it — ADR 0048's org resolver does
    # no manifest merging, so this lives here, not in the notifications
    # module's own get_permissions(), which only feeds the clinic-scope
    # resolver). platform.email_quota.* mirrors platform.whatsapp_quota.*
    # exactly — the entitlement table an organization's own role can
    # never write to.
    "org_email_settings.read",
    "org_email_settings.write",
    "platform.email_quota.read",
    "platform.email_quota.write",
    # Resend domain verification lifecycle (SUB-K, 2026-12-11) — same
    # org-scoped/platform-scoped split as above.
    "org_email_domains.read",
    "org_email_domains.write",
    "platform.email_domain_cap.read",
    "platform.email_domain_cap.write",
    # AI agent infrastructure
    "agents.view",
    "agents.supervise",
    # RESERVED (GitHub #147, 2026-12-22) — no route or agent tool gates on
    # this today; `agents.manage` covers the only existing write path
    # (create_agent). Held for a future split between creating/deleting
    # agent definitions (`agents.manage`) and editing an existing agent's
    # own configuration — model, budget, tool allowlist — without
    # create/delete rights, which does not exist as a distinct operation
    # yet. `tests/test_core_permission_catalog_consumption.py`'s
    # `RESERVED_CORE_PERMISSIONS` enforces that this stays true: the
    # moment a real consumer is added, that test starts failing until the
    # entry is removed from the reserved set there.
    "agents.configure",
    "agents.manage",
    # Unified cross-channel integration health view (B24)
    "admin.integrations.read",
]

# Role -> core-permission grants. Module-namespaced perms are NOT here;
# they live in each module's ``manifest.role_permissions`` and are
# merged in by ``get_role_permissions``.
ROLE_PERMISSIONS: Final[dict[str, list[str]]] = {
    "admin": ["*"],  # wildcard — matches every namespace, present and future
    "dentist": ["agents.view", "agents.supervise"],
    "hygienist": [],
    "assistant": [],
    "receptionist": [],
}

#: Organization-scoped role -> core-permission grants (Phase 4 Batch 10,
#: ADR 0048). A disjoint map from :data:`ROLE_PERMISSIONS` — resolved only
#: by the organization-scoped resolver functions in ``rbac.py``
#: (``scope='organization'`` roles), never merged into a clinic role's
#: grant set. Only two organization-system roles ship this increment, per
#: the ADR's own scoping note (custom organization roles are a later
#: increment, not a blocker here).
ORG_ROLE_PERMISSIONS: Final[dict[str, list[str]]] = {
    "org_admin": ["*"],
    "org_reporting_viewer": ["reports.organization.read"],
}

#: Platform-scoped role -> core-permission grants (platform administration
#: foundation, 2026-12-10, extending ADR 0048's pattern a third time). A
#: disjoint map from both :data:`ROLE_PERMISSIONS` and
#: :data:`ORG_ROLE_PERMISSIONS` — resolved only by the platform-scoped
#: resolver functions in ``rbac.py`` (``scope='platform'`` roles), never
#: merged into a clinic or organization role's grant set. Exactly two
#: platform-system roles ship this increment, per the explicit scoping
#: note (no organization-custom platform roles — there is exactly one
#: platform).
#:
#: ``platform_admin`` deliberately does NOT list ``platform.admins.manage``
#: — the concrete mechanism behind "a delegated admin cannot provision or
#: revoke other platform admins, or touch platform RBAC itself": the
#: permission that would let them do so simply isn't in their grant set,
#: checked by the same ``permission_matches`` wildcard logic every other
#: role already uses.
PLATFORM_ROLE_PERMISSIONS: Final[dict[str, list[str]]] = {
    "platform_owner": ["*"],
    "platform_admin": [
        "platform.whatsapp_quota.read",
        "platform.whatsapp_quota.write",
        "platform.whatsapp_usage.read",
        "platform.whatsapp_shared_sender.read",
        "platform.whatsapp_shared_sender.write",
        "platform.email_quota.read",
        "platform.email_quota.write",
        "platform.email_domain_cap.read",
        "platform.email_domain_cap.write",
    ],
}


def invalidate_role_permissions_cache() -> None:
    """No-op (cross-replica RBAC-cache remediation, Q.25.4/Q.27).

    ``get_role_permissions`` no longer memoizes — see its docstring.
    Kept as a callable so the registry's existing call site doesn't need
    to change.
    """


def get_role_permissions(role: str) -> list[str]:
    """Return the full list of granted permissions for ``role``.

    Merges:

    1. The core grants in :data:`ROLE_PERMISSIONS` (admin wildcard,
       core-perm assignments).
    2. ``manifest.role_permissions`` from every *active* module (installed
       and mounted at boot — an uninstalled module grants nothing, issue
       #91). Entries are prefixed with ``{module_name}.``
       — so a manifest declaring ``{"dentist": ["clinic_hours.read"]}``
       contributes ``"<module>.clinic_hours.read"`` to the dentist role.

    Not memoized (cross-replica RBAC-cache remediation, Q.25.4/Q.27,
    Option C): a prior per-role cache here could keep serving a stale
    permission list on a replica other than the one that handled a
    module install/uninstall, for strictly longer than that replica's
    own next restart would anyway. ``module_registry.list_active()`` is
    an in-memory list scan, not a query — recomputing this on every call
    costs nothing worth caching.
    """
    base = list(ROLE_PERMISSIONS.get(role, []))
    seen = set(base)

    # Local import to avoid a circular dependency at module-load time:
    # the plugins registry imports auth models transitively.
    from app.core.plugins.manifest import ManifestError
    from app.core.plugins.registry import module_registry

    for module in module_registry.list_active():
        try:
            manifest = module.get_manifest()
        except ManifestError:
            continue
        module_perms = manifest.role_permissions.get(role, ())
        for perm in module_perms:
            qualified = f"{module.name}.*" if perm == "*" else f"{module.name}.{perm}"
            if qualified not in seen:
                seen.add(qualified)
                base.append(qualified)

    return base


def permission_matches(required: str, granted: str) -> bool:
    """Check if a granted permission satisfies a required permission.

    Supports wildcards:
    - "*" matches everything
    - "module.*" matches "module.resource.action"
    - "module.resource.*" matches "module.resource.action"
    """
    if granted == "*":
        return True

    if granted.endswith(".*"):
        prefix = granted[:-1]  # "clinical.*" -> "clinical."
        return required.startswith(prefix)

    return required == granted


def has_permission(role: str, required_permission: str) -> bool:
    """Check if a role has a specific permission."""
    role_perms = get_role_permissions(role)
    return any(permission_matches(required_permission, perm) for perm in role_perms)


def expand_permissions(role_perms: list[str], all_permissions: list[str]) -> list[str]:
    """Expand wildcards to actual permission list for frontend.

    Frontend needs concrete permissions, not wildcards.
    """
    if "*" in role_perms:
        return all_permissions

    expanded: list[str] = []
    for perm in role_perms:
        if perm.endswith(".*"):
            prefix = perm[:-1]
            expanded.extend(p for p in all_permissions if p.startswith(prefix))
        else:
            expanded.append(perm)

    return list(set(expanded))  # Dedupe
