# Changelog — treasury

## Unreleased

- fix(GitHub #175): `AccountUpdate` conflated "field omitted" with "field explicitly set to
  null" for `name`/`is_active` (both `NOT NULL` columns) — an explicit null reached
  `update_account`'s `setattr`, hit a NOT NULL violation at flush, and the service's own
  `except IntegrityError` block unconditionally reported it as "An account with this name
  already exists" (409), which was simply wrong for the `is_active` case and misleading even
  for `name`. Fixed two ways: a `model_validator(mode="before")` rejects the explicit null with
  a clear, field-naming 422 before mutation; and `_is_duplicate_name_violation` narrows the 409
  translation (both `create_account` and `update_account`) to the actual unique constraint
  (`uq_treasury_accounts_clinic_name`, sqlstate 23505) — any other `IntegrityError` now
  propagates instead of being mislabeled. Tests: `tests/modules/treasury/test_treasury.py`.
- fix(GitHub #196): `pages/treasury/index.vue`'s `refresh()` and a `watch(selectedId, ...)`
  independently wrote the same shared `entries` ref after their own `await statement()`, with no
  clearing beforehand and no check that an in-flight response still belonged to the
  currently-selected account — switching accounts quickly (or a slow/failed response) could show
  a mismatched statement under the new account's heading, including to the manual-correction
  flow which posts against `selectedId`. Replaced both call sites with a single `loadEntries`
  function guarded by a monotonic request-generation counter plus an account-id check, removed
  the separate watcher (account switching now goes through one explicit `selectAccount` instead),
  and split the statement panel's loading/error/empty states from the accounts list's own
  (previously shared `isLoading`). New `entriesError` state shows a request failure distinctly
  from "no entries". Test: `frontend/tests/treasury/treasuryAccountSwitch.test.ts` (3 cases,
  deferred promises resolving out of order, a rejected request, initial load) — first frontend
  test this module has ever had.

- fix(CUR-02, financial architecture program F1): `pages/treasury/index.vue`
  built its own `Intl.NumberFormat` (reading `currentClinic.value?.currency`
  correctly, but reimplementing the shared composable's logic — and
  defaulting to `'EUR'` if that lookup ever came back empty) instead of
  calling `useCurrency().format()`, which the page already imported for
  `symbol()`. Removed the local `formatMoney`; call sites unchanged (same
  single-argument shape).
- feat(i18n): Hindi (`hi`) locale for the module's frontend layer.

- feat(i18n): Telugu (`te`) locale for the module's frontend layer.
- Follow-up: fold `tre_0002_created_by` + `tre_0003_entry_guards`
  back into `tre_0001` (single-release module, agreed on #463);
  dev DBs that applied them must re-stamp the branch.
- Follow-up round 2: Correct modal labels the memo as required
  (`correctMemo`, per locale); new accounts accept an opening
  balance; accounts deactivate/reactivate from the statement header
  (PATCH `is_active`, reversible).
- Follow-up: Correct button stays disabled until the memo is filled
  (memo is required there); header buttons wrap on narrow screens;
  transfer selects show placeholders; `normAmount` parses full
  Spanish amounts (`1.234,50` → `1234.50`).
- Maintainer round 4: `fail()` reads the API `message` envelope via
  `errorDetail()`; nav self-places under `financials`; events.md +
  CLAUDE.md document `treasury.transferred` / `treasury.corrected`
  (DELETE is 409, not cascade); POST /transfers answers 201;
  future-dated movements are 422; transfer selects list active
  accounts only; amounts accept `25,50`; statement rows show date +
  signed out-legs; negative balances render red (warning, never block).
- `created_by` on every entry (nullable column, folded into
  `tre_0001`) + `treasury.transferred` / `treasury.corrected` events;
  accounts with ledger entries refuse DELETE with 409 (deactivate
  instead); table-level kind/amount guards (folded into `tre_0001`);
  decimal edges are 422.
- Round 2: single-query balances (no N+1), single error toast
  (`errorToast: false`), transfers/corrections refuse deactivated
  accounts (422), naive datetimes are clinic-local wall clock.

- Initial module: cash/bank accounts, paired transfers, manual
  corrections with required memos, derived balances, treasury page.
  Later (own design): payment/expense auto-posting, overdraft guards.
- Fix composable import depth in `pages/treasury/index.vue` (`../` →
  `../../`, TS2307 in CI frontend-typecheck) and stamp real
  `last_verified_commit` in the en/es screen docs.
