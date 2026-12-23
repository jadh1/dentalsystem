"""Every read of ``.currency``/``.base_currency`` on a Clinic/Organization-
shaped object must go through the one authoritative resolver in
``core/utils/currency.py``.

Repo-wide structural guard, same spirit and shape as
``test_timezone_resolver_convention.py`` (the precedent this file mirrors
line for line): before the financial architecture program's F2 phase
(2026-12-16), roughly 20 call sites each read ``Clinic.currency`` directly
— several with their own ad-hoc ``or "EUR"`` fallback — because nothing
stopped a new consumer from reading the column directly instead of
resolving it. Promoting currency to the organization level
(``Organization.base_currency``, ``Clinic.currency`` becoming an optional
override) would have silently changed what every one of them resolved to
without first finding and fixing every one. That root cause (no single
place forced the choice) is exactly what this test exists to close: a
plain ``.currency``/``.base_currency`` attribute read on anything beside
the resolver itself is now a structural offender unless explicitly
allowlisted below with the reason it is genuinely exempt.

This was built the same way the timezone one was: walking every
``ast.Attribute`` node in ``app/`` named ``currency`` or ``base_currency``
and tracing each hit individually. Most turned out to be unrelated fields
that merely share the name — ``Payment.currency`` (a frozen snapshot),
``PayrollEntry.currency``, a gateway's own request/confirmation payload —
never a ``Clinic``/``Organization`` read at all; the AST check can't tell
the difference by name alone, so those are allowlisted too, same as the
timezone test's own non-offending hits.

A new offender appearing here either:

1. Is a genuine new bypass of a real ``Clinic.currency``/
   ``Organization.base_currency`` read — call ``effective_currency(clinic)``
   / ``effective_clinic_currency(db, clinic_id)`` instead (see
   ``core/utils/currency.py``), don't allowlist it.
2. Is legitimately exempt (an unrelated field sharing the name, or one of
   the same shapes as below) — add it with a one-line reason, don't delete
   the test.
"""

import ast
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"

# Files allowed to contain a raw-SQL reference to the clinics/organizations
# currency column outside the resolver — see
# `test_no_raw_sql_bypasses_the_resolver` below. Empty: every raw-SQL hit
# found during this program's own audit was fixed to COALESCE against
# Organization.base_currency inline (budget/public_router.py), not
# allowlisted.
RAW_SQL_ALLOWLIST: set[str] = set()

_RAW_SQL_CURRENCY_RE = re.compile(
    r"select\b[^;'\"]*\bcurrency\b[^;'\"]*\bfrom\s+(clinics|organizations)\b", re.IGNORECASE
)

# (file relative to app/, enclosing function name) -> why this is exempt.
ALLOWLIST: dict[tuple[str, str], str] = {
    # -- the resolver itself --
    ("core/utils/currency.py", "effective_currency"): "this is the authoritative resolver",
    (
        "core/utils/currency.py",
        "effective_clinic_currency",
    ): "this is the authoritative resolver",
    # -- the sanctioned write/read paths for the two raw columns --
    (
        "core/auth/router.py",
        "setup",
    ): "country-preset default for a brand-new clinic being created, not a read of an existing Clinic/Organization's effective currency",
    (
        "core/auth/router.py",
        "update_clinic_metadata",
    ): "the sanctioned write path for Clinic.currency's optional override itself (set/clear)",
    (
        "core/auth/schemas.py",
        "_resolve_effective_timezone_and_currency",
    ): "computes currency_override/currency_inherited from the raw column — needs both the raw and resolved value by design (same validator also resolves timezone, see test_timezone_resolver_convention.py)",
    (
        "core/auth/router_organizations.py",
        "get_organization_financial_settings",
    ): "reads Organization.base_currency/secondary_currency directly — this endpoint IS the authoritative source being exposed, not a consumer (same shape as get_organization_regional_settings)",
    (
        "core/auth/router_organizations.py",
        "update_organization_financial_settings",
    ): "the sanctioned write path for Organization.base_currency/secondary_currency themselves, plus the §7 base-currency-change protection check — not a consumer",
    (
        "core/auth/router_organizations.py",
        "create_organization_exchange_rate",
    ): "OrganizationExchangeRateHistory.base_currency/secondary_currency — a historical rate-pair record, not a Clinic/Organization read (name collision only)",
    # -- bulk/inline COALESCE mirroring the resolver for one query, not a
    #    bypass (same shape as budget/tasks.py's timezone precedent) --
    (
        "core/email/service.py",
        "render_templated",
    ): "inline COALESCE(Clinic.currency, Organization.base_currency, 'USD') alongside the other branding fields in one query, mirroring effective_clinic_currency() — a second round trip here would cost every templated email render",
    (
        "modules/nav_online/hook.py",
        "_supplier",
    ): "inline COALESCE(Clinic.currency, Organization.base_currency, 'USD') alongside the other supplier fields in one query, mirroring effective_clinic_currency()",
    (
        "modules/budget/public_router.py",
        "get_public_budget_meta",
    ): "reads clinic_row.currency, the already-resolved result of this function's own raw-SQL COALESCE query (see test_no_raw_sql_bypasses_the_resolver) — not a second, separate read",
    # -- unrelated fields that merely share the attribute name: never a
    #    Clinic/Organization read --
    (
        "modules/payment_gateways/schemas.py",
        "from_model",
    ): "PaymentGatewayRequest.currency — a stored snapshot field, not a Clinic/Organization read",
    (
        "modules/payment_gateways/seed.py",
        "seed_payment_gateways_demo",
    ): "Payment.currency / PaymentGatewayRequest.currency — stored snapshot fields",
    (
        "modules/payment_gateways/service.py",
        "confirm",
    ): "GatewayConfirmation.currency / PaymentGatewayRequest.currency — provider payload and stored snapshot, never a Clinic/Organization read",
    (
        "modules/payments/schemas.py",
        "from_model",
    ): "Payment.currency — a frozen snapshot captured at write time (see payments/CLAUDE.md), not a Clinic/Organization read",
    (
        "modules/payments/receipt.py",
        "_generate_html",
    ): "payment.currency — the receipt renders the currency this specific payment was actually "
    "collected in (a frozen snapshot), never the clinic's current effective currency, which can "
    "differ post-CUR-04",
    (
        "modules/payments/tools.py",
        "_payments_summary",
    ): "forwards an already-resolved service-layer value, not a raw Clinic read",
    (
        "modules/payments/tools.py",
        "_record_payment",
    ): "forwards an already-resolved service-layer value, not a raw Clinic read",
    (
        "modules/payments/tools.py",
        "_patient_payment_history",
    ): "forwards an already-resolved service-layer value (ledger.currency), not a raw Clinic read",
    (
        "modules/payments/workflow.py",
        "record_mixed_currency_checkout",
    ): "existing.currency — GitHub #171's idempotency-replay fingerprint check against an "
    "already-persisted Payment row, the same frozen-snapshot shape as payments/schemas.py's "
    "from_model above, not a Clinic/Organization read",
    (
        "modules/treasury/posting.py",
        "_validated_explicit_funding",
    ): "TreasuryAccount.currency — the denomination of the specific bank/cash account an "
    "authorized caller named as a refund's funding source, checked against that refund's own "
    "payload currency (F6 Task 13). A treasury account's denomination is a different concept "
    "from a clinic's effective currency and effective_currency() has nothing to say about it — "
    "same shape as routing.resolve_account's own kind/currency override validation",
    (
        "modules/payroll/service.py",
        "mask_profile",
    ): "PayrollProfile.currency — the staff member's own payroll currency field, not a Clinic/Organization read",
    (
        "modules/payroll/service.py",
        "create_profile",
    ): "PayrollProfileCreate.currency — a request payload field, not a Clinic/Organization read",
    (
        "modules/razorpay/adapter.py",
        "initiate_payment",
    ): "PaymentGatewayRequest.currency — a stored snapshot field, not a Clinic/Organization read",
    (
        "modules/razorpay/adapter.py",
        "verify_payment_status",
    ): "GatewayConfirmation.currency / PaymentGatewayRequest.currency — provider payload and stored snapshot",
    # -- CUR-08 (financial architecture program F4/F7 foundation): Invoice.currency, the
    #    legal-denomination snapshot added by bil_0010 -- never the live Clinic/Organization
    #    value once an invoice has its own snapshot. Found missing from this allowlist during
    #    CUR-04's own pass (the convention test was not re-run after CUR-08 shipped earlier
    #    this session) -- a real gap in this test's own coverage, not in CUR-08's code.
    (
        "modules/billing/pdf.py",
        "_generate_html",
    ): "invoice.currency — CUR-08's own snapshot field, falls back to effective_currency() only for a still-unissued draft with no snapshot yet",
    (
        "modules/billing/workflow.py",
        "issue_invoice",
    ): "invoice.currency — checks CUR-08's own snapshot before setting it via effective_currency(), not a second independent Clinic read",
    (
        "modules/billing/workflow.py",
        "create_credit_note",
    ): "original_invoice.currency — inherits CUR-08's snapshot from the invoice being corrected, not a Clinic/Organization read",
    (
        "modules/notifications/handlers.py",
        "on_credit_note_issued",
    ): "select(Invoice.currency) — GitHub #380's fallback read of CUR-08's own snapshot for a "
    "legacy event payload that predates the field, not a Clinic/Organization read",
    # -- CUR-04 (financial architecture program F4): the resolver's own new entry point for
    #    "which two currencies can this organization collect in" -- same exemption shape as
    #    effective_currency/effective_clinic_currency above, just not hardcoded into the
    #    checker since it isn't named identically.
    (
        "core/utils/currency.py",
        "organization_currency_pair",
    ): "this is the authoritative resolver for CUR-04's base/secondary pair",
    (
        "modules/payments/router.py",
        "create_payment",
    ): "payload.currency — PaymentCreate's own CUR-04 request field (explicit currency selection), not a Clinic/Organization read",
    # -- reports module billing summary (8 confirmed reporting/analytics
    #    defects, #158-#164/#174): Invoice.currency, CUR-08's own
    #    snapshot field, coalesced with the resolver's own
    #    effective_clinic_currency() output as the fallback for any row
    #    with no snapshot yet (same inline-COALESCE-mirrors-the-resolver
    #    shape as core/email/service.py's render_templated above) --
    #    never a second, independent Clinic/Organization read.
    (
        "modules/reports/services/billing.py",
        "get_summary",
    ): "currency_col = func.coalesce(Invoice.currency, default_currency) and the row.currency "
    "that consumes it — default_currency is itself effective_clinic_currency()'s output, so "
    "this mirrors the resolver for one query rather than bypassing it",
    # -- F6 (financial architecture program, treasury): StagedCollection.currency /
    #    Payment.currency frozen snapshots, and TreasuryAccount.currency / CardSettlement
    #    .currency denomination fields -- the same two unrelated-field-name categories
    #    already allowlisted above (payments/schemas.py's from_model, treasury/posting.py's
    #    _validated_explicit_funding), just missing from this allowlist until now. Found
    #    while repairing the CI baseline, 2026-12-24 — not a new bypass, a pre-existing gap
    #    in this allowlist's own coverage.
    (
        "modules/payments/router.py",
        "create_staged_collection",
    ): "payload.currency — StagedCollectionCreate's own request field (same shape as create_payment's payload.currency above), not a Clinic/Organization read",
    (
        "modules/payments/staged_collection.py",
        "claim",
    ): "existing.currency / currency — StagedCollection.currency, the caller-supplied collection currency compared for idempotency-replay matching (same shape as workflow.record_mixed_currency_checkout's existing.currency above), not a Clinic/Organization read",
    (
        "modules/payments/workflow.py",
        "record_payment",
    ): "staged.currency — StagedCollection.currency, the same frozen snapshot field as above, compared against the confirming payment's own currency; not a Clinic/Organization read",
    (
        "modules/payments/workflow.py",
        "refund_payment",
    ): "payment.currency — the refunded Payment's own frozen snapshot currency (see payments/schemas.py's from_model above), not a Clinic/Organization read",
    (
        "modules/treasury/router.py",
        "_with_balance",
    ): "row.currency — TreasuryAccount.currency, the account's own denomination (same concept as posting.py's _validated_explicit_funding above), not a Clinic/Organization read",
    (
        "modules/treasury/routing.py",
        "list_eligible_accounts",
    ): "TreasuryAccount.currency — the account's own denomination, matched against the caller's requested kind/currency, not a Clinic/Organization read",
    (
        "modules/treasury/routing.py",
        "resolve_account",
    ): "account.currency — TreasuryAccount.currency, validated against an explicit override's kind/currency match, same concept as posting.py's _validated_explicit_funding above",
    (
        "modules/treasury/service.py",
        "create_account",
    ): "row.currency — the new TreasuryAccount's own denomination, used only to quantize opening_balance to its minor unit, not a Clinic/Organization read",
    (
        "modules/treasury/service.py",
        "set_default_account",
    ): "account.currency — TreasuryAccount.currency, scoping the routing-default uniqueness lock/update to accounts sharing this account's own denomination",
    (
        "modules/treasury/service.py",
        "_transfer_quantized_amount",
    ): "from_account.currency / to_account.currency — both transfer legs' own denominations, quantized to their shared minor unit",
    (
        "modules/treasury/service.py",
        "_correction_quantized_amount",
    ): "account.currency — the account's own denomination, same quantization use as _transfer_quantized_amount above",
    (
        "modules/treasury/settlement.py",
        "_settlement_matches",
    ): "existing.currency — CardSettlement.currency, a frozen idempotency-replay comparison field (same shape as workflow.record_mixed_currency_checkout's existing.currency above)",
    (
        "modules/treasury/settlement.py",
        "confirm_settlement",
    ): "clearing_account.currency / bank_account.currency — both TreasuryAccount legs' own denominations, validated to agree before posting the settlement",
}


def _currency_attribute_reads() -> dict[tuple[str, str], list[int]]:
    """Every (file-relative-to-app, enclosing function) that contains a
    ``.currency`` or ``.base_currency`` attribute read, mapped to its line
    numbers."""
    hits: dict[tuple[str, str], list[int]] = {}
    for path in sorted(APP.rglob("*.py")):
        rel = path.relative_to(APP).as_posix()
        if rel.startswith("migrations/") or "/migrations/" in rel:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError:
            continue

        func_stack: list[str] = []

        class Visitor(ast.NodeVisitor):
            def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
                func_stack.append(node.name)
                self.generic_visit(node)
                func_stack.pop()

            visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]  # noqa: N815

            def visit_Attribute(self, node: ast.Attribute) -> None:
                if node.attr in ("currency", "base_currency"):
                    fn = func_stack[-1] if func_stack else "<module>"
                    hits.setdefault((rel, fn), []).append(node.lineno)
                self.generic_visit(node)

        Visitor().visit(tree)
    return hits


def test_every_currency_attribute_read_is_allowlisted_or_routes_through_the_resolver() -> None:
    hits = _currency_attribute_reads()
    offenders = [
        f"{rel}:{lineno} ({fn})"
        for (rel, fn), linenos in hits.items()
        if (rel, fn) not in ALLOWLIST
        for lineno in linenos
    ]
    assert offenders == [], (
        "Direct `.currency`/`.base_currency` attribute read outside the "
        "authoritative resolver (`app/core/utils/currency.py`) and not in "
        "the explicit ALLOWLIST — call `effective_currency()` / "
        "`effective_clinic_currency()` instead, or add it to ALLOWLIST "
        "with a reason if it's genuinely exempt:\n" + "\n".join(offenders)
    )


def test_allowlist_entries_are_still_real_matches() -> None:
    """Guards against the allowlist going stale (a line gets edited/removed
    and the entry silently stops matching anything, masking a future real
    offender with the same function name elsewhere)."""
    stale = sorted(set(ALLOWLIST) - set(_currency_attribute_reads()))
    assert stale == [], f"ALLOWLIST entries no longer match any `.currency` read: {stale}"


def test_no_raw_sql_bypasses_the_resolver() -> None:
    """The AST check above only sees Python ``.currency`` attribute reads —
    a raw SQL string naming the column (``text("SELECT currency FROM
    clinics ...")``) is invisible to it. This scans raw file text instead
    of the AST, so it catches that shape too — exactly how
    ``budget/public_router.py``'s public-meta query was found and fixed
    during this program's own audit."""
    offenders = []
    for path in sorted(APP.rglob("*.py")):
        rel = path.relative_to(APP).as_posix()
        if rel.startswith("migrations/") or "/migrations/" in rel:
            continue
        if rel == "core/utils/currency.py" or rel in RAW_SQL_ALLOWLIST:
            continue
        text = path.read_text(encoding="utf-8")
        for match in _RAW_SQL_CURRENCY_RE.finditer(text):
            lineno = text.count("\n", 0, match.start()) + 1
            offenders.append(f"{rel}:{lineno}")
    assert offenders == [], (
        "Raw SQL selecting the clinics/organizations currency column "
        "outside the resolver — use `effective_clinic_currency(db, "
        "clinic_id)` instead, or add the file to RAW_SQL_ALLOWLIST with a "
        "reason if it's genuinely exempt:\n" + "\n".join(offenders)
    )
