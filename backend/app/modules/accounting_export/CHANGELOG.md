# Changelog — accounting_export module

## Unreleased

- fix(CI repair, #203/#204/#384): the period-basis feature's own test
  (`accountingExportPreview.test.ts`, "all time" case) was never updated when the real
  `preview()` call started sending `period_basis` alongside `date_from`/`date_to` — stale
  since that field was added. Updated the expected call args to include
  `period_basis: 'invoice'` (the component's real default). No behavior change.

- feat(GitHub #199): export is invoice-issuance-cohort only — a January invoice paid in
  February and refunded in March only ever appeared when January was queried, and querying
  February or March omitted those cash events entirely, which could silently reopen a
  previously-closed accounting period for the accountant. New `period_basis` param (`"invoice"`
  default, unchanged; `"transaction"`) on `/preview` and `/run` — both endpoints share the exact
  same `AccountingExportService.fetch`/`payment_rows` code path, so they can never disagree.
  `InvoiceService.list_for_export(period_basis="transaction")` widens the candidate invoice set
  to "has a payment or refund whose own date falls in the window" (a coarse UTC prefilter, one
  day wider on each side); `payment_rows` then filters each *row* (the allocation row by
  `payment_date`, a refund correction row by clinic-local `refunded_at`) to the exact window —
  the underlying cumulative refund allocation (#198) still runs over every link regardless of
  mode, so a transaction-period export agrees cent-for-cent with an invoice-cohort one on how
  much any single link was ever allocated. Frontend gained a "Period basis" selector. Tests:
  `tests/modules/accounting_export/test_export.py` (found by payment_date not issue_date,
  payment/refund rows split by their own date across three period queries, and an explicit
  regression guard that invoice-cohort mode is completely unchanged).
- fix(GitHub #198): repeated partial refunds on the same payment could drift a cent onto the
  wrong link — `_allocate_minor_units` allocated each refund's own amount *independently*, so a
  string of small refunds on equal-weight links kept handing the single residual cent to the
  same link every time (same weight ratios → same largest-remainder ranking), while its sibling
  link never got its cent back. The ticket's own worked example (a 0.02 payment split 0.01/0.01,
  refunded in two 0.01 steps) left net receipts of −0.01 and +0.01 instead of exactly zero on
  each link. New `_allocate_cumulative_refund_shares` processes a payment's refunds in
  `(refunded_at, id)` order, allocating the *running cumulative* refunded total each time and
  taking the new refund's share as the delta against the previous cumulative allocation — this
  telescopes to the exact original weights once every cent is refunded (a full reversal always
  zeros every link exactly), and an already-exported refund's own row never changes
  retroactively when a later refund arrives, since it's the earlier delta that was written, not
  the running total. Tests: `tests/modules/accounting_export/test_export.py` (the exact 0.02
  worked example, row stability across a later refund, and a property sweep across several
  link-count/refund-schedule combinations proving full reversal always zeros every link).
- **Merge note (2026-12-23):** the independently-filed `main`-branch ticket GitHub #19/DF-18 ·
  FIN-04 turned out to be the exact same defect as #198 above, found and fixed by a concurrent
  session with a nearly identical algorithm (`_allocate_refund_series`, a cumulative-allocation
  walk) — reconciled during this merge in favor of #198's `_allocate_cumulative_refund_shares`
  (the superset: it also threads through `period_basis`, #199). `_allocate_refund_series` /
  `allocations_by_payment` no longer exist; `accounting_export/CLAUDE.md`'s "closed 2026-12-18"
  gotcha entry for #19/FIN-04 now points at `_allocate_cumulative_refund_shares` instead. One of
  main's two regression tests duplicated #198's own worked example exactly and was dropped;
  `test_repeated_small_refunds_on_a_half_linked_payment_never_exceed_the_linked_ceiling` covered
  a genuinely distinct half-linked-payment scenario and was kept.

- fix(GitHub #200): `pages/accounting-export.vue` stored a preview response with no record of the
  filters that produced it, rebuilt filters fresh at download time instead of submitting the
  previewed snapshot, and enabled download whenever any preview existed — previewing one period
  then switching to another without re-previewing could download the new period's data while the
  UI still showed the old period's totals, and a cleared custom date silently produced an
  unbounded export. Added `previewFilters` (the exact snapshot a shown preview was run with) and
  a `canDownload` computed requiring it to still match the live selection; any filter change (or
  one still in flight when the selection changes) invalidates the preview outright via a
  monotonic request-generation counter, and `download()` now submits the preview's own snapshot,
  never freshly-rebuilt filters. Added an explicit `allTime` preset so an unbounded export is a
  deliberate choice, not a side effect of clearing a custom date; a `custom` range with either
  bound still empty now disables Preview instead of silently exporting unbounded. New
  `frontend/tests/accounting_export/accountingExportPreview.test.ts` (6 cases) — no frontend test
  existed for this page before.

- fix(GitHub #164): `payment_rows`' refund correction row dated itself from
  `refund.refunded_at.date()` — the raw UTC calendar date — instead of the clinic's own local
  day, so a refund made near local midnight could post to the wrong accounting day for any
  clinic not at UTC+00:00. Now converts via `core.utils.dates.clinic_zone_for` before taking the
  date, same fix applied to the payments module's own refund-date handling for this issue.

- fix(GitHub #19, DF-18 · FIN-04): `cobros.csv` built one row per `InvoicePayment` link and
  never changed it when the underlying payment was later refunded — a bookkeeper importing the
  file as net cash collected overstated receipts by the refund amount. `payment_rows` now emits
  a separate, signed correction row per refund (the original allocation row is never mutated —
  preserves the audit trail), attributed proportionally across every invoice the refunded
  payment funded (`refund.amount * imputed / payment.amount`, the same share
  `billing.service.compute_paid_summary` already uses to net refunds into an invoice's own live
  balance — this export just needed the identical math applied to its own rows). Required
  eager-loading `Payment.refunds` in `InvoiceService.list_for_export` (billing's own service,
  not a new model import here — the off-books boundary is unchanged). 3 new tests (full refund,
  partial refund, a refund on a payment split across two invoices attributed by each invoice's
  own share) — all confirmed to fail against the reverted correction logic.

- fix(GitHub #103, DF-102 · logic-defect resolution program, Phase P2): that same #19 refund
  attribution rounded each link's share to the cent *independently* — two equal 1.00/1.00 links
  on a 0.01 refund both rounded their 0.005 share *up*, doubling the exported correction to
  0.02; three equal 1.00 links on a 0.01 refund all rounded *down* to zero, erasing it from the
  export entirely. `payment_rows` now allocates each refund's attributable total once, together,
  in whole cents (`_allocate_minor_units`, largest-remainder with a UUID tie-break), so a
  refund's shares always sum to exactly its own amount — never doubled, never erased. The
  "attributable total" is still only the share of the payment actually linked to an invoice
  (`total_weight`, same idea as the original #19 ratio) — money that sat on-account and was
  never invoiced stays a genuinely unallocated share, never force-distributed onto whatever
  links happen to exist. That allocation runs across *every* `InvoicePayment` link the payment
  has (a new `InvoiceService.list_all_invoice_payment_links_for_payments`, fetched fresh —
  not limited to the invoices a particular export's date/status filter happens to include), so
  one invoice's own allocated share never shifts depending on which *other* invoices the same
  export run included or excluded — filtering only decides which rows get printed. `payment_rows`
  and `build_zip` are now async (need `db`/`clinic_id` for that fetch); both router call sites
  updated. 5 new tests (equal halves, equal thirds, reversed iteration order, a partial
  allocation with a genuinely unlinked share, and a filtered-export stability check) — all
  confirmed to fail against the reverted per-link-independent rounding where applicable.

- feat(i18n): Hindi (`hi`) locale for the module's frontend layer.
- test(#552): branch-scoped uninstall round-trip test (heads, branch downgrade, reinstall).

- fix(#611): party names and descriptions in `facturas.csv` / `cobros.csv`
  are neutralised against spreadsheet formula injection before the file
  reaches the accountant. Decimal amounts keep their own formatting path,
  so a credit note stays a negative number rather than becoming text.

- feat(i18n): Telugu (`te`) locale for the module's frontend layer.
- fix(#522): every date preset (`currentMonth`, `previousMonth`,
  `currentQuarter`, `previousQuarter`, `yearToDate`) built its bounds from a
  local midnight and rendered them with `toISOString()`, i.e. in UTC — so a
  clinic anywhere east of UTC exported a window starting and ending one day
  early. `previousMonth` is the default preset, so the wrong range was the
  one selected on arrival. Now uses `toISODate`.

- feat(#232): sidebar entry grouped under the Financials header (`nav.section` "financials").
- feat(#334): Hungarian (hu) locale for the module's frontend layer.

- feat(i18n): Arabic (ar) locale for the module's frontend layer.
- feat(i18n): the frontend layer's directional spacing, borders, text alignment and inset positioning now resolve against the document direction (physical→logical CSS utilities, Arabic RTL support).

- feat(#131): German (de) locale for the module's frontend layer.
- feat(#144, #132): Polish (pl) and Italian (it) locales for the module's frontend layer.

- i18n: add Tamil locale (`ta.json`) with full UI coverage.

- style(lint): first ESLint pass over this module's frontend layer —
  module layers were outside the linter's base path until now, so
  CI had never checked them. Mostly auto-fixed formatting; see the
  PR for the handful of manual fixes.

- i18n: add Portuguese locale (`pt.json`) with full UI coverage.

- i18n: add French locale (`fr.json`) with full UI coverage.

- Initial release. Optional, removable, model-free module that exports
  billing data for the accountant (*gestoría*) — issue #73.
- Endpoints `GET /preview` (counts + totals + sample) and `GET /run`
  (ZIP with `facturas.csv` + `cobros.csv`). Admin-only.
- Invoice-centric: only issued invoices and their allocated payments are
  exported; the raw payment ledger and the paid-vs-invoiced diff are
  never surfaced (off-books boundary, ADR 0010).
- CSV via stdlib `csv` (configurable `,`/`;` separator, comma decimals +
  UTF-8 BOM for Excel-ES), bundle via stdlib `zipfile`. No new deps.
- Reads data via `InvoiceService.list_for_export` only; no model imports.
