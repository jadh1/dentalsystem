# Expenses module

Fixed/recurring office expense tracking (rent, utilities, salaries, supplies,
equipment, insurance, maintenance, other). Custom clinic module — depends only
on `media` (F6 Task 24, for receipt-upload storage; see "Dependencies" below).

## Public API

Routes mounted at `/api/v1/expenses/`.

- `GET    /expenses`                  — list, filterable by category/date range; `expenses.read`
- `GET    /expenses/monthly-totals`   — totals per category for a given year+month; `expenses.read`
- `POST   /expenses`                  — create; `expenses.write`
- `POST   /expenses/import.csv`        — CSV import (dry-run default,
  `dry_run=false` commits); `expenses.write`
- `PATCH  /expenses/{id}`             — plain edit, never touches `payment_status`/`source_ref`; `expenses.write`
- `POST   /expenses/{id}/corrections` — audited correction (F6 Task 22, see "Data model" below); `expenses.write`
- `POST   /expenses/{id}/mark-paid`   — `unpaid`→`paid` (F6 Task 22, idempotent); `expenses.write`
- `POST   /expenses/{id}/mark-unpaid` — `paid`→`unpaid` (F6 Task 22, idempotent, reuses the reversal event); `expenses.write`
- `DELETE /expenses/{id}`             — soft delete; `expenses.write`
- `POST   /expenses/{id}/receipts`                      — upload (F6 Task 26, see "Data model" below); `expenses.write`
- `GET    /expenses/{id}/receipts`                      — list, newest first, no pagination; `expenses.read`
- `GET    /expenses/{id}/receipts/{receipt_id}/download` — stream the stored file; `expenses.read`

## Dependencies

`manifest.depends = ["media"]` (F6 Task 24) — the one exception. Reuses only `media`'s
pluggable storage backend (`media.storage.get_storage_backend`) for receipt uploads
(`ExpenseReceiptService.upload`, F6 Task 25) — **never** `media.Document`/`MediaAttachment`/
`AttachmentService`, which are patient-centric (`Document.patient_id` is a mandatory FK) and
don't fit a receipt that has no patient at all. `ExpenseReceipt` is this module's own table, no
FK into any `media` table.

## Permissions

`expenses.read`, `expenses.write`. Default role grants: **admin only** —
rent and salaries are sensitive, so no other role sees the module out of
the box. Clinics can widen `role_permissions` in `__init__.py` (or from
the module admin UI) if e.g. reception should record supplies.

## Tools exposed

| Tool | Category | Wraps | Permission |
|---|---|---|---|
| `list_expenses` | READ | `ExpenseService.list_expenses` | `expenses.read` |
| `create_expense` | WRITE | `ExpenseService.create_expense` | `expenses.write` |
| `expense_monthly_totals` | READ | `ExpenseService.monthly_totals_by_category` | `expenses.read` |

CSV import is HTTP-only (no agent tool — same PII-volume reason as
patients).

`list_expenses` and `create_expense` return the user-entered `description`
(free prose, may name employees) and are marked `exposes_free_text=True`,
so they are excluded from the cloud LLM path under redaction.
`expense_monthly_totals` returns only categories and totals and stays
cloud-eligible.

## Events emitted (F6 Task 22, widened F6 Task 23, 2026-12-24)

All payload-only, transactional (`db=db`, ADR 0019):

- `EXPENSE_RECORDED` — `create_expense` when `payment_status='paid'` (the default), or
  `mark_paid` flipping `'unpaid'`→`'paid'`. Not two mechanisms: `mark_paid` is the same
  creation-time publish applied later. Payload: `clinic_id`, `expense_id`, `amount` (string,
  `Numeric(13,3)`'s real DB scale — see the Gotchas entry below), `currency`, `category`,
  `method`, `expense_date`, `occurred_at`. Consumed by `treasury.on_expense_recorded` (Task 23).
- `EXPENSE_REVERSED` — `delete_expense` when the row being deleted is currently
  `payment_status='paid'`, or `paid_to_unpaid` flipping `'paid'`→`'unpaid'`. Same event, reused —
  not a third mechanism. Payload: `clinic_id`, `expense_id`, `amount`, `currency`, `method`,
  `occurred_at` (`method` added F6 Task 23 — `treasury`'s own subscriber needs it to resolve the
  exact account to credit back, without looking anything up in its own ledger). Consumed by
  `treasury.on_expense_reversed`.
- `EXPENSE_CORRECTED` — `correct_expense`. Payload: `clinic_id`, `expense_id`, `correction_id`,
  `reason`, `occurred_at`, `payment_status`, `previous_amount`, `previous_currency`,
  `previous_method`, `amount`, `currency`, `method` (the last 6 fields added F6 Task 23 — widened
  from the original `clinic_id`/`expense_id`/`correction_id`/`reason`/`occurred_at`-only payload
  specifically because `treasury.on_expense_corrected` needs both the before and after state to
  reverse the original posting and repost the corrected one, possibly against a different
  account — `payment_status` gates whether anything was posted at all, since `correct_expense`
  forbids changing it). Consumed by `treasury.on_expense_corrected`.

This module's own `TREASURY_FEE_RECORDED`/`_ADJUSTED`/`_REVERSED` subscriber is `events.py`
(F6 Task 23, below) — it uses `source_ref`, the field this section's "Data model" documents.

## Events consumed (F6 Task 23, 2026-12-24)

`events.py` subscribes to `treasury`'s own settlement-fee events — the other direction of
`treasury`'s subscription to this module's events above:

- `TREASURY_FEE_RECORDED` → `record_fee_expense` (internal, `service.py`) creates a reportable,
  `source_ref=f"settlement_fee:{settlement_id}"`-tagged `Expense` row (`category="other"`,
  `method="other"`, `payment_status="paid"`, idempotent via the real
  `uq_expenses_clinic_source_ref` partial unique index). A zero-fee settlement creates no row.
- `TREASURY_FEE_ADJUSTED`/`TREASURY_FEE_REVERSED` → `reduce_fee_expense` reduces that row's
  `amount` by the reversed/adjusted `fee_amount`; a reduction reaching zero or below
  soft-deletes it (`Expense.amount` has no DB-level `CHECK > 0`, but a lingering non-positive row
  would be a landmine for any future public read path).

**Deliberately never re-publishes `EXPENSE_RECORDED`**: the fee-expense row is a pure *reporting*
artifact — the fee itself is already reflected in `treasury`'s own ledger via
`confirm_settlement`'s `clearing_fee` leg (Task 15). Going through `create_expense`/
`_publish_recorded` instead of these internal functions would double-post the fee in treasury.
This is the one legal path `ExpenseService._reject_system_generated` (Task 22) exists to carve
out — `record_fee_expense`/`reduce_fee_expense` bypass it entirely, by design, and are never
reachable from any HTTP endpoint.

## Data model (F6 Task 21, 2026-12-24)

`Expense` gained four columns (`exp_0005`), on top of the pre-existing `category`/`amount`/
`expense_date`/`description`/`created_by`/`deleted_at`/`idempotency_key`:

- `amount` widened `Numeric(10, 2)` → `Numeric(13, 3)` — same precedent as every other money
  column this program has touched, so a 3-decimal currency (KWD/BHD/OMR) isn't silently rounded.
  `ExpenseCreate`/`ExpenseUpdate`'s own `amount` field was widened in the same pass (`schemas.py`)
  — leaving it at the old `(10, 2)` bound would have made the DB widening unreachable from real
  HTTP traffic, the exact gap this program already hit twice before on `treasury`'s
  `AccountCreate`/`TransferRequest`/`CorrectionRequest`.
- `currency` — NOT NULL, `server_default='USD'` (root CLAUDE.md's "Default currency is USD, never
  EUR"). Every pre-existing row backfills to a real value in the same `ALTER`.
- `method` (`EXPENSE_METHODS` — `cash | bank_transfer | card | check | other`, deliberately **not**
  `payments.PAYMENT_METHODS`: insurance/upi/netbanking describe how a *patient* pays the clinic,
  meaningless for how a clinic pays a vendor/rent/payroll) — NOT NULL, `server_default='other'`.
  `'other'` is the honest backfill for a row recorded before this column existed; this module has
  no way to know how a historical payment was actually made, and guessing `'cash'` would be
  fabricating data.
- `payment_status` (`EXPENSE_PAYMENT_STATUSES` — `paid | unpaid`) — NOT NULL,
  `server_default='paid'`. Every pre-existing row was, implicitly, already paid.
- `source_ref` — nullable `String(100)`, partial-unique per clinic (`uq_expenses_clinic_
  source_ref`, same shape as the existing `uq_expenses_clinic_idempotency`). Tags a row created by
  Task 23's own event subscriber. **Never accepted on any public-facing schema** — not a field on
  `ExpenseCreate`/`ExpenseUpdate` at all (`test_source_ref_is_not_a_field_on_any_public_schema`),
  the only legal way to set it is that one internal code path. `correct_expense`/`delete_expense`/
  `mark_paid` (Task 22) all reject acting on a row where this is set, through the ordinary
  user-facing endpoints.

`ExpenseCorrection` (new table, `exp_0006`) — one row per correction, snapshotting the
*pre-correction* state of every field `correct_expense` (Task 22) may change:
`previous_amount`/`previous_expense_date`/`previous_category`/`previous_currency`/
`previous_method`/`previous_payment_status`, plus `reason` (NOT NULL, non-empty — `CHECK
reason != ''`), `corrected_by`/`corrected_at`, and `idempotency_key` (UNIQUE — not per-clinic
partial, since a correction always targets one already-clinic-scoped `expense_id`). Never
mutated/deleted — same convention as `TreasuryEntry`/`FundConsumption`/`CardSettlement`'s own
reversal columns.

`previous_posting_reference` (nullable `String(100)`) resolves the one real tension this plan's
own review raised: "preserve the actual resolved posting reference" vs. "an override hint alone
isn't authoritative." It stores the **key `expenses` itself generated and published** for the
original posting (e.g. `f"expense:{expense_id}"`, the same convention `treasury.posting`'s own
`f"payment:{payment_id}"` idempotency keys use) — a traceable reference this module legitimately
knows, since it's the key *it* generated — **never** "the actual account the money posted to,"
which only `treasury`'s own ledger knows and which this module structurally cannot store without
creating a cross-module dependency (`expenses.manifest.depends` stays `[]` except `media`).
Nullable because an `Expense` created `payment_status='unpaid'` never published
`EXPENSE_RECORDED` in the first place, so it has no posting reference to snapshot.

Written by `ExpenseService.correct_expense` (F6 Task 22) — see "Events emitted" above and
`tests/modules/expenses/test_expense_corrections.py`.

`ExpenseReceipt` (new table, `exp_0007`, F6 Task 24) — one row per uploaded receipt/invoice file.
`id`, `clinic_id`, `expense_id` (FK `expenses.id`, `ondelete="CASCADE"`), `original_filename`,
`storage_path` (globally unique, same convention as `media.Document.storage_path`), `mime_type`,
`file_size`, `uploaded_by` (FK `users.id`, NOT NULL — always uploaded through an authenticated
HTTP call, unlike `Expense.created_by` which can be NULL for a system-generated row). Append-only
— no "replace the receipt" operation, same "never silently rewrite financial history" convention
as `ExpenseCorrection`. No FK into any `media` table — see "Dependencies" above for why.
**Written by `ExpenseReceiptService.upload` (`receipts.py`, F6 Task 25).** `upload(db, clinic_id,
expense_id, user_id, file_data, original_filename) -> ExpenseReceipt`: validates size
(`settings.STORAGE_MAX_FILE_SIZE`), sniffs the real content type via magic bytes on `file_data`
itself (`sniff_receipt_mime_type` — PDF/JPEG/PNG only; deliberately **not**
`media.validation.validate_mime_type`, which only trusts the client-supplied `Content-Type`
header), 404s via `ExpenseService.get_expense` if the expense doesn't resolve for this clinic
(**before** any storage write — an invalid `expense_id` must never cost a real upload), then
`storage.store()`s the file via `media.storage.get_storage_backend()` and inserts the row. If the
insert fails after a successful store, the same function makes a best-effort compensating
`storage.delete()` call inline (not a new background job — the smallest correct fix for this
one two-step operation); a failed compensating delete is logged at `ERROR` with the storage path
rather than silently swallowed. HTTP surface (F6 Task 26, `router.py`): `POST
/expenses/{id}/receipts` (multipart, bounded read at `settings.STORAGE_MAX_FILE_SIZE + 1` bytes
before calling `upload` — the same cap-then-check idiom `csv_import.read_upload_limited` uses for
CSV, inlined here rather than reused since that helper is CSV-specific), `GET
/expenses/{id}/receipts` (list), `GET /expenses/{id}/receipts/{receipt_id}/download` (plain
`Response`, same shape as `media.router.download_document` — `Content-Length` + a sanitized
`Content-Disposition` filename; a receipt whose `expense_id` doesn't match the URL's own `{id}`
404s, since the two are independently addressable). `ReceiptTooLargeError`/
`UnrecognizedReceiptContentError` both map to 422 — the established convention for an
oversize/malformed upload in *this* module (`import.csv`'s own
`test_oversize_upload_422s_not_500s`), not `media`'s separate 400 convention for the same class
of error on its own, unrelated endpoints. `_safe_receipt_filename` is a deliberate small
duplicate of `media.router`'s own private `_safe_filename` (issue #560's header-injection guard)
— reused by value, not by importing a leading-underscore name across a module boundary.

## Lifecycle

- `installable=True`, `auto_install=False` (ships inactive, activated
  from the module admin UI), `removable=True`.
- Migrations on the `expenses` Alembic branch, chained directly off the
  core `0001` migration (no cross-module foreign keys — `media` is a
  manifest dependency only, for the Task 25 storage-seam import, never
  a schema-level FK).
- `tests/modules/expenses/test_uninstall_roundtrip.py` covers the
  branch-scoped downgrade/upgrade round trip required for
  `removable=True` modules. The branch now has seven revisions
  (`exp_0001`..`exp_0007` — F6 Task 21 added `expense_corrections`
  (`exp_0006`), F6 Task 24 added `expense_receipts` (`exp_0007`)), so
  the test walks `expenses@-1` in a loop until **all three** tables
  (`expenses`, `expense_corrections`, `expense_receipts`) are actually
  gone rather than assuming one step — same pattern as
  `documents`/`inventory`. `ExpenseCorrection`/`ExpenseReceipt` were
  both added to `get_models()` (the same class of gap F6 Task 16's
  review found for `treasury`'s `StagedCollection`: low severity in
  practice since the model self-registers via transitive import, but
  load-bearing for this module specifically since `removable=True`
  makes `get_models()` the real uninstall-table-backup list).

## Gotchas

- **Delete is soft, not hard (FIN-09, closed 2026-12-16).**
  `ExpenseService.delete_expense` sets `deleted_at` instead of issuing a
  DELETE — rent/salaries/other fixed-cost rows are exactly the data a
  clinic most needs for audit/accounting, so a mis-click must stay
  recoverable. Every read path (`list_expenses`, `get_expense`,
  `monthly_totals_by_category`) filters `deleted_at IS NULL`. There is
  no self-service restore endpoint yet (out of this fix's scope) —
  recovery today is a direct DB operation; add a restore endpoint only
  if a real need for one shows up.
- **`create_expense` must refresh before publishing `EXPENSE_RECORDED` (F6 Task 22).** A
  just-constructed `Expense.amount` is the raw Python `Decimal` passed in (e.g. `1200.00`), not
  yet reflecting `Numeric(13, 3)`'s real DB scale — every other lifecycle method
  (`mark_paid`/`paid_to_unpaid`/`delete_expense`) reads the row post-lock (`_lock_expense`,
  `SELECT ... FOR UPDATE`), so without an explicit `await db.refresh(expense)` right after the
  insert flush, `EXPENSE_RECORDED` would serialize `"1200.00"` while a later `EXPENSE_REVERSED`
  for the exact same row serializes `"1200.000"` — a real cross-event inconsistency, found while
  writing this task's own tests, not a hypothetical. If you add another code path that publishes
  straight off a freshly-constructed (never-refreshed) ORM object, check this first.
- **A failed `db.flush()` must `db.expunge()` the pending object before re-raising, or autoflush
  can silently resurrect it later (F6 Task 25).** `ExpenseReceiptService.upload`'s own
  compensating-cleanup `except` block does this. Found via a genuine test failure, not
  hypothesized: monkeypatching `AsyncSession.flush` to simulate a DB failure made the surrounding
  test's own later `select(ExpenseReceipt)` query return the "failed" row anyway — because
  SQLAlchemy's autoflush-before-query mechanism operates on the underlying *sync* session
  directly and does **not** go through `AsyncSession.flush()` at all, so the still-pending,
  never-expunged object got flushed for real on the next unrelated query. In production this
  would mean a caller that catches `upload`'s exception and keeps using the same session could
  end up with a receipt row silently persisted despite the upload having been reported as
  failed. Any new code in this module that adds an object to the session and then may raise
  before committing must expunge it in the failure path, not just rely on the exception
  propagating.
- **`from app.modules.expenses import router as x` (or `import app.modules.expenses.router as
  x`) binds `x` to the `APIRouter` *instance*, not the submodule, and `monkeypatch.setattr(x,
  ...)` fails with a confusing `AttributeError` (F6 Task 26).** This module's own `__init__.py`
  does `from .router import router`, rebinding the attribute `router` on the package to the
  `APIRouter()` instance — both of the import forms above resolve through that same
  attribute-shadowing path, dotted `as`-import included (confirmed live: both failed identically
  before the fix). A test (or any code) needing the real `router.py` *module* — e.g. to
  monkeypatch something it imported, like `get_storage_backend` for the receipt-download
  endpoint — must fetch it via `importlib.import_module("app.modules.expenses.router")`, which
  goes through `sys.modules` directly and is immune to the shadowing. See
  `tests/modules/expenses/test_receipts.py`'s own `router_module` assignment for the live
  example and the comment explaining it.

## CHANGELOG

See `./CHANGELOG.md`.
