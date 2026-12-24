# Changelog — expenses module

## Unreleased

- feat(financial architecture program, F6, Task 34): expenses UI — mark-paid/correct/receipts
  screens, all backed by already-existing endpoints (Tasks 21/22/24/25/26). The list page's
  `useExpenses.ts` composable, stale since before F6 (missing `currency`/`method`/
  `payment_status`/`source_ref` entirely), gained the widened `Expense`/`ExpenseCreatePayload`
  shapes plus `markPaid`/`markUnpaid`/`correct`/`listReceipts`/`uploadReceipt`/`downloadReceipt`.
  New `CorrectExpenseModal.vue` (audited correction — category/amount/date/method, reason
  always required, via `POST /{id}/corrections`, never a plain PATCH) and
  `ExpenseReceiptsModal.vue` (list/upload/download, append-only — no replace/delete, matching
  the backend). **System-generated rows (`source_ref` set — a treasury settlement-fee expense,
  never user-created) now render fully read-only**: no mark-paid/unpaid, correct, receipts, or
  delete control at all, not merely a disabled one, matching `ExpenseService`'s own
  `SystemGeneratedExpenseError` guard — shown instead with a single explanatory badge. Also
  fixed, in the same file already being rewritten, a real pre-existing drift from root
  CLAUDE.md's currency-decimal-precision convention: the "Add expense" modal's amount input had
  `step="0.01"` hardcoded since before this column's own `Numeric(13,3)` widening (F6 Task 21) —
  now `useCurrency().step()`, matching the convention's own regression-guard pattern. 8 new
  frontend tests across 3 files (`correctExpenseModal.test.ts`, `expenseReceiptsModal.test.ts`,
  `expensesPageSystemGenerated.test.ts` — the expenses module had zero frontend tests before
  this task). i18n: new `expenses.{method,methods,paymentStatus,markPaid,correct,
  systemGenerated,receipts,...}` keys, en/fr/ar only. Screen docs updated in all three required
  locales (`docs/user-manual/{en,fr,ar}/expenses/{index,screens/index}.md`) — fr/ar created from
  scratch, a pre-existing legacy gap (this module previously had only en/es). Full regression:
  backend `tests/modules/expenses` 72 passed/1 deselected/0 failed (unaffected — this was a
  frontend-only task); frontend expenses suite 8/8 passed; locale-parity 4/4; lint clean;
  `npx vue-tsc --noEmit` clean. See `docs/superpowers/plans/f6-execution-ledger.md`'s own Task 34
  row for the full evidence block.

- feat(financial architecture program, F6, Task 26): Receipt API — `POST /expenses/{id}/receipts`
  (multipart, bounded read before calling `ExpenseReceiptService.upload`), `GET
  /expenses/{id}/receipts` (list, no pagination — low-volume, same judgment call Task 19's
  `list_settlements` made), `GET /expenses/{id}/receipts/{receipt_id}/download` (plain
  `Response`, same shape as `media.router.download_document`). `ReceiptTooLargeError`/
  `UnrecognizedReceiptContentError` map to 422, matching this module's own established
  oversize-upload convention (`import.csv`), not `media`'s separate 400. New
  `ExpenseReceiptResponse` schema; `_safe_receipt_filename` is a deliberate small duplicate of
  `media.router`'s own private `_safe_filename` (issue #560's header-injection guard), not a
  cross-module import of a leading-underscore name. **Found and fixed while writing the HTTP
  tests**: `from app.modules.expenses import router as x` (and the dotted `import ... as x`
  form) both resolve `x` to the `APIRouter` instance, not the `router.py` module, because this
  module's own `__init__.py` rebinds the package's `router` attribute — fixed by fetching the
  real module via `importlib.import_module`. Tests: 4 new HTTP-level tests in `test_receipts.py`
  (upload→list→download round trip, 422 on unrecognized content, 404 on a nonexistent expense
  without touching storage, 404 when a receipt's real `expense_id` doesn't match the URL's).
  Full module regression: 72 passed, zero regressions.

- feat(financial architecture program, F6, Task 25): new `ExpenseReceiptService.upload` (new
  file `receipts.py`) — the write side of Task 24's `ExpenseReceipt` schema. Real magic-byte
  content sniffing on the file's own bytes (PDF/JPEG/PNG), deliberately not
  `media.validation.validate_mime_type` (header-trust only). 404s via `ExpenseService
  .get_expense` before any storage write. Smallest-correct-fix compensating cleanup: if the DB
  insert fails after a successful `storage.store()`, a best-effort `storage.delete()` runs
  inline; a failed compensating delete logs at `ERROR` with the storage path rather than being
  silently swallowed. **Real bug found and fixed while writing the required tests**: the
  compensating-cleanup `except` block didn't `db.expunge()` the never-flushed `ExpenseReceipt`
  object before re-raising — SQLAlchemy's autoflush-before-query mechanism (which bypasses
  `AsyncSession.flush()` entirely, operating on the underlying sync session directly) could
  silently persist it on a later, unrelated query, despite the upload having been reported as
  failed. Confirmed via a genuine test failure (not hypothesized): the exact required test for
  this scenario initially failed with the "failed" row present in the DB. Tests: 7 new in
  `test_receipts.py`, including both plan-named required tests
  (`test_db_insert_failure_after_successful_upload_triggers_a_compensating_storage_delete`,
  `test_compensating_delete_failure_is_logged_with_the_storage_path_not_silently_swallowed`).
  Storage faked in-memory (same convention `imaging_viewer`'s own tests already established for
  this exact seam), not the real filesystem backend. Full module regression: zero regressions.

- feat(financial architecture program, F6, Task 24): new `ExpenseReceipt` table (migration
  `exp_0007`) — one row per uploaded receipt/invoice file for an `Expense`. `manifest.depends`
  gains `media` — the one exception to this module's otherwise-standalone design, reusing only
  `media`'s pluggable storage backend (`media.storage.get_storage_backend`, the write side is
  Task 25) — never `media.Document`/`MediaAttachment`/`AttachmentService`, which are
  patient-centric (`Document.patient_id` is a mandatory FK) and don't fit a receipt that has no
  patient at all. No FK into any `media` table. Schema-only — nothing writes it yet. Tests: 3 new
  in `test_expenses.py` (model round-trip, `storage_path` uniqueness, FK-to-`expenses` enforced).
  `test_uninstall_roundtrip.py` updated for the branch's new seven-revision length and third
  table; `ExpenseReceipt` added to `get_models()` in the same pass.

- feat(financial architecture program, F6, Task 23): bidirectional event wiring between
  `treasury` and `expenses`. `treasury` subscribes to `EXPENSE_RECORDED`/`_CORRECTED`/`_REVERSED`
  (new `post_expense_recorded`/`_corrected`/`_reversed`, new `expense_out`/`expense_in`
  `TreasuryEntry` kinds) — a correction changing currency/method reverses the original account
  and reposts into the new one. `expenses` subscribes to `TREASURY_FEE_RECORDED`/`_ADJUSTED`/
  `_REVERSED` (new internal, non-public `record_fee_expense`/`reduce_fee_expense` in
  `service.py`) to create/shrink/soft-delete a reportable, `source_ref`-tagged `Expense` row for
  a settlement's processing fee — deliberately bypassing `SystemGeneratedExpenseError` and never
  re-publishing `EXPENSE_RECORDED` (the fee is already in `treasury`'s own ledger via
  `confirm_settlement`'s `clearing_fee` leg; re-posting would double-count it). Required widening
  `EXPENSE_CORRECTED`'s payload (previously too thin for treasury's reversal) and
  `EXPENSE_REVERSED` with `method`. **Found and fixed during testing**: `correct_expense`'s own
  `EXPENSE_CORRECTED` publish had the identical amount-precision-formatting gap Task 22 already
  fixed in `create_expense` — fixed with the same `db.refresh()`-before-publish pattern. Tests:
  new `test_fee_events.py` (9 tests, including a structural AST guard proving this module never
  imports `app.modules.treasury`, mirroring treasury's own Task 20 guard, and a real end-to-end
  `confirm_settlement` call proving no double-post with both modules installed simultaneously).
  Full module regression after both tasks: 61 passed, zero regressions.

- feat(financial architecture program, F6, Task 22): `ExpenseService` gains the real lifecycle
  built on Task 21's schema. `create_expense`/`ExpenseCreate.payment_status` ('paid', the
  default, publishes `EXPENSE_RECORDED` immediately; 'unpaid' defers it) and two new state
  transitions, `mark_paid` ('unpaid'→'paid', publishes `EXPENSE_RECORDED` — the same
  creation-time publish, applied later, not a second mechanism) and `paid_to_unpaid`
  ('paid'→'unpaid', publishes `EXPENSE_REVERSED` — reusing `delete_expense`'s own reversal path
  rather than a third one). Both transitions lock the row first (`_lock_expense`, FOR UPDATE)
  and are naturally idempotent: a repeat call on a row already in the target state no-ops and
  publishes nothing.

  New `correct_expense` (`POST /expenses/{id}/corrections`) — the audited counterpart to the
  plain `PATCH`, reusing `treasury`'s own established "plain update vs. separate `/corrections`
  endpoint" split. Idempotent via a caller-supplied `idempotency_key` (real DB UNIQUE constraint
  on `ExpenseCorrection`, checked via `begin_nested()`/`IntegrityError` recovery — mutations
  happen *inside* the nested block, no extra `rollback()`, the two-rule pattern this program's
  own root CLAUDE.md documents); a replay returns the original result unchanged, a same-key
  different-content request is rejected (409, `ExpenseCorrectionConflictError`). Rejects
  `payment_status`/`source_ref` in `changes` (`ValueError`→422) — the former has its own
  dedicated event-publishing transition, the latter is never user-settable. Publishes
  `EXPENSE_CORRECTED` (payload-only: `clinic_id`/`expense_id`/`correction_id`/`reason`/
  `occurred_at` — no nested object).

  `SystemGeneratedExpenseError` (409): `update_expense`/`correct_expense`/`delete_expense`/
  `mark_paid`/`paid_to_unpaid` all now lock the row and reject acting on one tagged
  `source_ref` (the marker Task 23's event subscriber will set) — a system-generated row is not
  editable through any ordinary user-facing endpoint, full stop.

  `delete_expense` now publishes `EXPENSE_REVERSED` only when the row is currently
  `payment_status == 'paid'` — derived entirely from that column, no new tracking state needed:
  a row left `'unpaid'` was never posted, and one already flipped to `'unpaid'` via
  `paid_to_unpaid` was already reversed then, so deleting it fires no second reversal.

  **Found and fixed during testing, not in the task's own file list**: `create_expense`
  published `EXPENSE_RECORDED` with `amount=str(expense.amount)` read from the just-constructed
  Python `Decimal` *before* any DB round-trip, while every other lifecycle method (`mark_paid`/
  `paid_to_unpaid`/`delete_expense`) reads it post-lock, already reflecting `Numeric(13, 3)`'s
  real DB scale — so the exact same logical amount serialized as `"1200.00"` in
  `EXPENSE_RECORDED` but `"1200.000"` in a later `EXPENSE_REVERSED` for the same row, a real
  cross-event inconsistency a Task 23 reconciliation subscriber could trip on. Fixed by adding
  `await db.refresh(expense)` immediately after the insert flush, before the publish.

  Tests: 20 new (`test_expenses.py`'s lifecycle block: create-as-paid/unpaid, mark_paid
  idempotent/non-idempotent, paid_to_unpaid idempotent/non-idempotent and its reuse of the
  reversal event, delete's paid/unpaid/already-reversed cases, both system-generated-row
  rejections, an HTTP-level mark-paid/mark-unpaid round trip; new `test_expense_corrections.py`:
  audit-row content, system-generated rejection, idempotent replay, conflicting-key rejection,
  forbidden-field rejection, empty-reason rejection, exact payload-key-set assertion, two
  HTTP-level tests). Full module regression: 50 passed, zero regressions.

- feat(financial architecture program, F6, Task 21): `Expense` gains `currency` (NOT NULL,
  `server_default='USD'`), `method` (`EXPENSE_METHODS` — `cash|bank_transfer|card|check|other`,
  deliberately not `payments.PAYMENT_METHODS`, `server_default='other'` — an honest "unknown
  historical" backfill, not a guess), `payment_status` (`EXPENSE_PAYMENT_STATUSES` —
  `paid|unpaid`, `server_default='paid'`), `source_ref` (nullable, partial-unique per clinic,
  never accepted on any public schema — tags a system-generated row from F6 Task 23's own event
  subscriber). `amount` widened `Numeric(10,2)` → `Numeric(13,3)` (migration `exp_0005`) — and,
  found and fixed in the same pass rather than deferred, `ExpenseCreate`/`ExpenseUpdate`'s own
  `amount` field widened too (`schemas.py`), closing the exact "DB widened, schema still rejects
  the value" gap this program already hit twice before on `treasury`.

  New `ExpenseCorrection` table (migration `exp_0006`) — audit trail for `ExpenseService
  .correct_expense` (F6 Task 22, not built yet), snapshotting the pre-correction state of every
  correctable field. `previous_posting_reference` stores the key `expenses` itself generated for
  the original posting (`f"expense:{expense_id}"`), never "the actual account," resolving the
  review's own "preserve the reference vs. an override hint isn't authoritative" tension. Schema
  only — tested via direct ORM construction (`test_expenses.py`), same pattern `treasury`'s own
  schema-only tasks used.

  Found and fixed in the same pass: `ExpensesModule.get_models()` omitted `ExpenseCorrection` —
  load-bearing here (unlike the same gap found on `treasury` in F6 Task 16, this module is
  `removable=True`, so `get_models()` is the real uninstall-table-backup list, not just a
  relationship-resolution import trigger). `test_uninstall_roundtrip.py`'s table set and step-count
  docstring updated for the branch's new six-revision length and the second table.

  Tests: 8 new in `test_expenses.py` (precision round-trip worked example through the real
  `ExpenseCreate` → `create_expense` → fresh-read path, the 4-decimal-rejection boundary, default
  values for an ordinary create, `source_ref`'s absence from both public schemas, both new CHECK
  constraints, and three `ExpenseCorrection` model-shape tests). Full module regression: 29 passed
  (fast) + 1 passed (`alembic_roundtrip`, confirming both migrations apply/downgrade cleanly
  against a real Postgres instance), zero regressions.

- fix(GitHub #192): `ExpenseService.bulk_create` had no idempotency at all — a lost-response
  retry of a CSV commit (`POST /import.csv?dry_run=false`) could create a second, independent
  batch of `Expense` rows. New optional `idempotency_key` query param on the commit call; each
  row gets a derived key (`f"{key}:{i}"`, same shape as payments' mixed-currency checkout fix,
  #171), migration `exp_0004` adds the column + per-clinic partial unique index. A full match on
  every derived key replays the original rows after verifying the content still matches
  (category/amount/date/description); a partial match — e.g. a corrected resubmission reusing
  the same key — is rejected (409) rather than guessed at. A genuine concurrent duplicate commit
  resolves via the same `begin_nested()`-savepoint-then-reread pattern `record_payment` already
  uses. Tests: `tests/modules/expenses/test_expenses_csv.py` (sequential retry, rejected
  mismatch, distinct keys both creating). **Correction, same day**: the matching treasury fix
  (#193) found a real bug this mechanism alone doesn't guard against — the unique index existed
  only in the migration, never on the SQLAlchemy model's own `__table_args__`, so a
  `create_all()`-built test schema never actually enforced it; a real concurrency test against
  treasury silently returned 4 rows instead of 2 until this was caught. Added the matching
  `Index(...)` to `Expense.__table_args__` here too — this module's own concurrent-duplicate
  path was never independently race-tested, but shares the identical fix now.
- fix(GitHub #175): `ExpenseUpdate` conflated "field omitted" with "field explicitly set to
  null" — an explicit `null` for `category`/`amount`/`expense_date` (all `NOT NULL` columns)
  reached `update_expense`'s `setattr` and hit a NOT NULL violation at commit, which fell
  through `main.py`'s 22001/22003 handling to the generic 500. A new `model_validator(mode=
  "before")` now rejects an explicit null on those three fields with a clear, field-naming 422
  before the update ever runs; `description` (genuinely nullable) is unaffected and can still be
  explicitly cleared. Tests: `tests/modules/expenses/test_expenses.py`.
- fix(GitHub #191): three CSV import defects. A repeated header name (e.g.
  `category,amount,amount,expense_date`) silently kept only the last column's value —
  `csv.DictReader` collapses identical header strings into one dict key — with no validation
  error at all; now rejected outright as a whole-file error listing the duplicate name(s). A
  header with leading/trailing whitespace (`" amount"`) passed the required-column check
  (stripped for that comparison) but then failed the per-row value lookup (done against the
  *unstripped* key), silently reading as missing; row values are now looked up via a raw→stripped
  pairing built once from the real header row, so padding no longer matters. A row with more
  values than the header has columns landed in `DictReader`'s overflow list under a `None`
  restkey — the blank-row check iterated `raw_row.values()` directly, including that list, and
  called `.strip()` on it, raising an uncaught `AttributeError` (`expenses/router.py` only catches
  `CsvImportError`) that 500'd instead of reporting a row error; now detected and reported as a
  normal per-row validation error. Tests: `tests/modules/expenses/test_expenses_csv.py` (4 new
  cases: duplicate header, padded-header duplicate, padded-header value readable, overflow row).

- fix(FIN-09, financial architecture program F1): `delete_expense` hard-deleted
  the row — rent, salaries and other fixed-cost history, exactly the data a
  clinic most needs for audit/accounting, was unrecoverable after one
  mis-click. Added nullable `expenses.deleted_at` (`exp_0002`); delete now
  sets it instead of issuing a DELETE, and every read path
  (`list_expenses`, `get_expense`, `monthly_totals_by_category`) filters
  `deleted_at IS NULL`. No self-service restore endpoint yet — out of
  scope for this fix (currency/treasury-account linkage for this item is
  deferred to a later phase; see the financial architecture program's
  FIN-09 entry). `test_uninstall_roundtrip.py` updated to walk
  `expenses@-1` in a loop (the branch now has 2 revisions, so a single
  step no longer reaches the empty state).
- fix(ui): the expense date field now uses the shared `DatePicker` calendar component instead of the native browser date input, matching the rest of the picker-audit migration.

- fix(#723): the paginated list query now ends its `order_by` on the primary key. Rows that tied on the sort column (same date, name or timestamp) were cut from different orderings on each page, so some appeared twice and others on no page.

- feat(i18n): Hindi (`hi`) locale for the module's frontend layer.

- feat(i18n): Telugu (`te`) locale for the module's frontend layer.
- fix(#522): the `expense_date` default read the UTC day, so a clinic east of
  UTC filing an expense before its offset had elapsed got yesterday's date
  pre-filled. Now uses `toISODate`.

- feat(#232): sidebar entry grouped under the Financials header (`nav.section` "financials").
- fix(#431 review): CSV `amount` accepts the decimal comma (`1200,50`),
  matching the `;` sniffing for Spanish Excel exports.
- fix(#431 review round 3): oversize-upload 422 test mirrored from
  patients (expenses `read_upload_limited` path now covered).
- fix(#431 review): all-or-nothing bulk commit for CSV import;
  `,`/`;` sniffing + DD/MM/YYYY dates; bounded upload reads; CSV
  agent tool dropped (HTTP-only).
- feat: CSV expense import — `POST /expenses/import.csv` (dry-run default,
  commit with `dry_run=false`). Validation
  reuses `ExpenseCreate`; unknown columns ignored, 1000 rows / 1 MiB caps.

- feat(#334): Hungarian (hu) locale for the module's frontend layer.

- feat(i18n): Arabic (ar) locale for the module's frontend layer.

- feat(#131): German (de) locale for the module's frontend layer.
- feat(#144, #132): Polish (pl) and Italian (it) locales for the module's frontend layer.

- Mark `list_expenses` / `create_expense` tools `exposes_free_text=True`:
  the user-entered `description` is free prose and must stay off the
  cloud LLM path under redaction.

## 0.1.0 — initial release

- Fixed/recurring office expense CRUD with clinic scoping, category
  filter, date-range filters, pagination, and a monthly
  totals-by-category summary.
- Searchable sidebar entry (`nav.expenses`) gated on `expenses.read`.
- Agent tools: `list_expenses`, `create_expense`,
  `expense_monthly_totals`.
- `auto_install=False`, `removable=True`, own Alembic branch, uninstall
  round-trip + tenant-isolation + HTTP date-filter tests.
- Admin-only role permissions by default (sensitive data); clinics can
  widen from the module admin UI.
- Docs: technical overview/permissions/events pages, user manual en+es.

