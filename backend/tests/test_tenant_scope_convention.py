"""Every ``select(<clinic-scoped model>)`` must be reachably tenant-scoped.

Repo-wide structural guard, same spirit as ``test_row_lock_populate_existing.py``:
collects every model with a ``clinic_id`` column (159 at the time this was
written), then walks every ``select()`` call against one of them across
``app/``. A call whose enclosing function never mentions ``clinic_id``
anywhere is flagged — unless explicitly allowlisted below, each with the
reason it is legitimately exempt.

This was built during the full 13-subsystem tenant-isolation audit
(``RECONCILIATION_PROGRESS_LEDGER.md`` §6.43): run once over the live
codebase, every one of the 39 candidates it found was individually
traced and confirmed benign (not a single genuine cross-tenant defect).
Those 39 are the allowlist below. A new offender appearing here either:

1. Is a genuine gap — fix the query, don't allowlist it.
2. Is legitimately exempt (same four shapes as below) — add it with a
   one-line reason, don't delete the test.
"""

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"

# (file relative to app/, enclosing function name) -> why this is exempt.
# Grouped by shape, not alphabetically, so the pattern stays legible.
ALLOWLIST: dict[tuple[str, str], str] = {
    # -- module uninstall: deletes/reads across every clinic by design --
    ("modules/nav_online/__init__.py", "uninstall"): "module uninstall is global, not per-clinic",
    (
        "modules/prescriptions/__init__.py",
        "uninstall",
    ): "module uninstall is global, not per-clinic",
    ("modules/sdi_it/__init__.py", "uninstall"): "module uninstall is global, not per-clinic",
    ("modules/sistema_ts/__init__.py", "uninstall"): "module uninstall is global, not per-clinic",
    ("modules/verifactu/__init__.py", "uninstall"): "module uninstall is global, not per-clinic",
    ("modules/treasury/__init__.py", "uninstall"): "module uninstall is global, not per-clinic",
    # -- the token/signature itself is the access factor (ADR 0006) --
    (
        "modules/budget/service.py",
        "get_by_public_token",
    ): "public_token is the access factor (ADR 0006), not clinic_id",
    (
        "modules/integrations/public.py",
        "get_api_token_context",
    ): "bearer-token auth primitive — clinic_id is derived FROM the token row, not an input to it",
    (
        "modules/whatsapp_kapso/service.py",
        "resolve_by_phone_number_id",
    ): "routing lookup before HMAC verification (same pattern as razorpay's clinic_id path segment) — signature gates trust, not this lookup",
    (
        "modules/whatsapp_kapso/service.py",
        "stage_platform_event",
    ): "platform event keyed by Kapso's own event id; WhatsappKapsoPlatformEvent.clinic_id is nullable by design (resolved to a clinic only during later processing, per the model's own docstring) — same shape as the public_token/bearer-token precedents above",
    (
        "core/auth/router.py",
        "get_me",
    ): "scoped by ClinicMembership.user_id == current_user.id — the JWT-authenticated caller's own id is the access factor, same family as the token/signature precedents above. Deliberately returns every clinic the user belongs to (not one clinic_id) since a user can have multiple memberships; this was already true pre-merge (the function previously happened to hold a local variable literally named clinic_id for an unrelated permissions lookup, which coincidentally satisfied this test's textual heuristic until that variable was renamed in the SA-1 date/time-preferences change).",
    # -- internal helper operating on an already clinic-authorized id/object passed by its only caller(s) --
    (
        "modules/whatsapp_kapso/service.py",
        "_reconcile_expire",
    ): "operates on a WhatsappKapsoSettings.id already resolved by reconcile_pending_onboarding's own server-side scan — a global background sweep, not an attacker-controlled or cross-tenant input; sibling _reconcile_completed_without_webhook does the identical lock-and-recheck but already mentions clinic_id in its own logging",
    (
        "modules/agenda/service.py",
        "has_history",
    ): "operates on an appointment_id already resolved by the caller's own clinic-scoped lookup",
    (
        "modules/budget/service.py",
        "_recalculate_totals",
    ): "operates on a Budget object already loaded/authorized by its caller",
    (
        "modules/calendar_sync/service.py",
        "dispatch_pending",
    ): "global FOR UPDATE SKIP LOCKED batch-claim; each claimed row's own clinic_id drives all subsequent per-row work",
    (
        "modules/copilot/service.py",
        "list_messages",
    ): "conversation_id is validated against ctx.clinic_id by every caller (router.py, bridge.py) before this is called",
    (
        "modules/imaging_ai/tasks.py",
        "reap_stuck_running",
    ): "global stuck-job sweep by design (status/timeout only) — same batch-claim shape as dispatch_pending",
    (
        "modules/imaging_viewer/service.py",
        "archive_for_study",
    ): "operates on a study object already loaded/authorized by its caller",
    (
        "modules/integrations/gateway.py",
        "dispatch_outbox",
    ): "global FOR UPDATE SKIP LOCKED batch-claim; per-row clinic_id drives delivery",
    (
        "modules/calendar_sync/service.py",
        "_claim_and_dispatch_one",
    ): "re-claims a single candidate id from dispatch_pending's own global, unscoped batch "
    "(same shape as integrations/notifications' dispatch_outbox) — the mapping's own row, once "
    "loaded, carries its own clinic_id for everything downstream",
    (
        "modules/patient_timeline/service.py",
        "process_outbox",
    ): "global FOR UPDATE SKIP LOCKED batch-claim (B15); each row's own clinic_id (from its payload) drives the PatientTimeline row it applies",
    (
        "modules/migration_import/binaries/ingest.py",
        "_find_staging",
    ): "staging_id is scoped to one already-running, already-authorized import job",
    (
        "modules/migration_import/mappers/applied_treatment.py",
        "_budget_for_applied_treatment",
    ): "operates within one already clinic-scoped import job",
    (
        "modules/migration_import/mappers/applied_treatment_phase.py",
        "apply",
    ): "operates within one already clinic-scoped import job",
    (
        "modules/migration_import/mappers/budget_line.py",
        "_vat_info",
    ): "catalog/vat lookup by id already resolved within one clinic-scoped import job",
    (
        "modules/migration_import/mappers/catalog.py",
        "_load_decision",
    ): "operates within one already clinic-scoped import job",
    (
        "modules/migration_import/mappers/payment.py",
        "_split_amounts",
    ): "operates within one already clinic-scoped import job",
    (
        "modules/migration_import/proposals.py",
        "update_decision",
    ): "operates within one already clinic-scoped import job",
    (
        "modules/migration_import/proposals.py",
        "list_proposals",
    ): "operates within one already clinic-scoped import job",
    (
        "modules/migration_import/service.py",
        "get_job_unscoped",
    ): "internal-only (exception-handling path with a server-known job_id); the real HTTP endpoint uses the clinic-scoped get_job",
    (
        "modules/notifications/gateway.py",
        "dispatch_outbox",
    ): "global FOR UPDATE SKIP LOCKED batch-claim; per-row clinic_id drives delivery",
    (
        "modules/notifications/gateway.py",
        "recover_stuck_sending",
    ): "global stuck-message sweep by design, same batch-claim shape",
    (
        "modules/notifications/service.py",
        "budget_treatments_context",
    ): "budget_id already resolved/authorized by the caller",
    (
        "modules/odontogram/service.py",
        "_select_with_relations",
    ): "private query-builder helper with no WHERE of its own — both call sites append their own clinic-scoped conditions",
    (
        "modules/patients/location_access.py",
        "list_grants",
    ): "only called from the router's home-clinic-gated endpoint, which already restricts who may reach it",
    (
        "modules/sistema_ts/services/documents.py",
        "build_request",
    ): "patient_id already resolved/authorized within one already clinic-scoped document job",
    (
        "modules/sistema_ts/services/documents.py",
        "_latest",
    ): "operates within one already clinic-scoped document job",
    (
        "modules/treatment_plan/events.py",
        "_resolve_treatment_category_key",
    ): "treatment_id from a trusted internal event payload; worst case resolves a catalog key, never patient data",
    (
        "modules/treatment_plan/events.py",
        "_resolve_treatment_name",
    ): "same shape as _resolve_treatment_category_key directly above (GitHub #30, DF-29) — treatment_id from a trusted internal event payload, worst case resolves a catalog display name, never patient data",
    (
        "modules/verifactu/hook.py",
        "_resolve_id_factura_anterior",
    ): "invoice.id already loaded/authorized by its caller",
    (
        "modules/verifactu/hook.py",
        "can_edit_billing_party",
    ): "invoice.id already loaded/authorized by its caller",
    (
        "modules/verifactu/hook.py",
        "regenerate_after_party_change",
    ): "invoice.id already loaded/authorized by its caller",
    # -- organization-scoped by design (ADR 0048, Phase 4 Batch 10): a
    # second, orthogonal role scope alongside clinic. Role.clinic_id is
    # always NULL on these rows (scope='organization', enforced by a DB
    # CHECK) — there is no clinic_id to scope by, the isolation boundary
    # here is organization_id via OrganizationMembership/
    # get_organization_context instead, verified in
    # test_organization_scoped_rbac.py --
    ("core/auth/rbac.py", "_load_org_role"): (
        "org-scoped sibling of _load_role (ADR 0048) — queries scope='organization' "
        "rows, which are never clinic_id-scoped by construction"
    ),
    ("core/auth/router_organizations.py", "_org_role_id"): (
        "resolves one of the two seeded organization-system roles by name; "
        "scope='organization', no clinic_id on these rows"
    ),
    ("core/auth/seed_rbac.py", "_ensure_org_system_roles"): (
        "seeds/reconciles the organization-system roles themselves — "
        "org-scoped sibling of _ensure_system_roles, same reason"
    ),
    # -- platform-scoped by design (platform administration foundation,
    # 2026-12-10, ADR 0051): a third, orthogonal role scope alongside
    # clinic and organization. Role.clinic_id is always NULL on these
    # rows (scope='platform') — there is exactly one platform, so there
    # is no clinic_id to scope by; the isolation boundary is
    # require_platform_permission/PlatformMembership instead --
    ("core/auth/rbac.py", "_load_platform_role"): (
        "platform-scoped sibling of _load_role/_load_org_role (ADR 0051) — "
        "queries scope='platform' rows, which are never clinic_id-scoped"
    ),
    ("core/auth/router_platform.py", "_platform_role_id"): (
        "resolves one of the two seeded platform-system roles by name; "
        "scope='platform', no clinic_id on these rows"
    ),
    ("core/auth/seed_rbac.py", "_ensure_platform_system_roles"): (
        "seeds/reconciles the platform-system roles themselves — "
        "platform-scoped sibling of _ensure_org_system_roles, same reason"
    ),
    ("cli/platform.py", "_cmd_grant_owner"): (
        "break-glass CLI bootstrap (ADR 0051 §7.5) resolving the "
        "platform_owner role by name; scope='platform', no clinic_id — "
        "ops-DB-access tier only, never exposed over HTTP"
    ),
    # -- global one-off maintenance job, by design --
    ("cli/reencrypt_email_credentials.py", "reencrypt_all_credentials"): (
        "one-off re-encryption pass run once across every clinic/org after "
        "an encryption-key rotation — deliberately not scoped to one tenant"
    ),
    # -- EmailSuppression is platform-wide by design: a bounced/complained
    # address must stay suppressed for every clinic, not just the one that
    # triggered the Resend webhook (same spirit as a real mail provider's
    # own global suppression list). Rows are created with clinic_id=None. --
    ("modules/notifications/public_router.py", "_upsert_suppression"): (
        "EmailSuppression is a platform-wide list by design (clinic_id=None) "
        "— a suppressed address stays suppressed for every clinic"
    ),
    ("modules/notifications/public_router.py", "_remove_suppression"): (
        "EmailSuppression is a platform-wide list by design (clinic_id=None) "
        "— lookup/removal mirrors _upsert_suppression's own scope"
    ),
    ("modules/notifications/public_router.py", "_locked_suppression_query"): (
        "GitHub #93 (DF-92): the shared, row-locked lookup both "
        "_upsert_suppression and _remove_suppression now call — same "
        "platform-wide-by-design scope as those two above, just factored "
        "out so the row lock isn't duplicated"
    ),
}


def _clinic_scoped_models() -> set[str]:
    models: set[str] = set()
    for path in sorted(APP.rglob("models.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if (
                        isinstance(item, ast.AnnAssign)
                        and isinstance(item.target, ast.Name)
                        and item.target.id == "clinic_id"
                    ):
                        models.add(node.name)
    return models


def _select_targets(call: ast.Call, models: set[str]) -> list[str]:
    names = []
    for arg in call.args:
        if isinstance(arg, ast.Name) and arg.id in models:
            names.append(arg.id)
        elif (
            isinstance(arg, ast.Attribute)
            and isinstance(arg.value, ast.Name)
            and arg.value.id in models
        ):
            names.append(arg.value.id)
    return names


def _mentions_clinic_id(node: ast.AST) -> bool:
    for n in ast.walk(node):
        if isinstance(n, ast.Attribute) and n.attr == "clinic_id":
            return True
        if isinstance(n, ast.Name) and n.id == "clinic_id":
            return True
    return False


def _enclosing_func(
    tree: ast.AST, target: ast.AST
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    best = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.lineno <= target.lineno <= (node.end_lineno or target.lineno):
                if best is None or node.lineno > best.lineno:
                    best = node
    return best


def _offenders() -> list[str]:
    models = _clinic_scoped_models()
    skip_dirs = {"migrations", "alembic"}
    found = []
    for path in sorted(APP.rglob("*.py")):
        if any(part in skip_dirs for part in path.parts):
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        rel = str(path.relative_to(APP))
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "select"
            ):
                continue
            targets = _select_targets(node, models)
            if not targets:
                continue
            func = _enclosing_func(tree, node)
            scope_node = func if func is not None else tree
            if _mentions_clinic_id(scope_node):
                continue
            func_name = func.name if func is not None else "<module>"
            if (rel, func_name) in ALLOWLIST:
                continue
            found.append(f"{rel}:{node.lineno} ({func_name}) selects {targets}")
    return found


def test_every_clinic_scoped_select_is_reachably_tenant_scoped():
    offenders = _offenders()
    assert offenders == [], (
        "select() against a clinic_id-bearing model with no clinic_id "
        "mention anywhere in its enclosing function, and not in the "
        "explicit ALLOWLIST (add it there with a reason if it's "
        "genuinely exempt — e.g. an already-authorized caller, a public "
        "token/signature primitive, or module uninstall):\n" + "\n".join(offenders)
    )
