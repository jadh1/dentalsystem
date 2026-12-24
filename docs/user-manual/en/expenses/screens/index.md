---
module: expenses
screen: index
route: /expenses
related_endpoints:
  - GET /api/v1/expenses
  - GET /api/v1/expenses/monthly-totals
  - POST /api/v1/expenses
  - PATCH /api/v1/expenses/{expense_id}
  - POST /api/v1/expenses/{expense_id}/corrections
  - POST /api/v1/expenses/{expense_id}/mark-paid
  - POST /api/v1/expenses/{expense_id}/mark-unpaid
  - DELETE /api/v1/expenses/{expense_id}
  - POST /api/v1/expenses/{expense_id}/receipts
  - GET /api/v1/expenses/{expense_id}/receipts
  - GET /api/v1/expenses/{expense_id}/receipts/{receipt_id}/download
related_permissions:
  - expenses.read
  - expenses.write
related_paths:
  - backend/app/modules/expenses/frontend/pages/expenses/index.vue
  - backend/app/modules/expenses/frontend/components/CorrectExpenseModal.vue
  - backend/app/modules/expenses/frontend/components/ExpenseReceiptsModal.vue
last_verified_commit: 54c6eff1
---

# Expense list

Fixed and recurring office cost tracking — rent, utilities, salaries,
supplies, equipment, insurance, maintenance, and other.

## Permissions

- The module is **admin-only out of the box**; clinics can grant
  `expenses.read` / `expenses.write` to other roles from the module
  admin UI.
- `expenses.read` — view the list and monthly totals.
- `expenses.write` — add, correct, mark paid/unpaid, and delete
  expenses.

## What this screen does

- **Filter** the list by category.
- **Add expense** — opens a modal for category, amount, date, and an
  optional description.
- **Monthly totals** — one badge per category for the current month.
- Each row shows its **method** (cash, bank transfer, card, check,
  other) and **status** (Paid/Unpaid badge).
- **Mark as paid / Mark as unpaid** — toggles an expense's status.
- **Correct** — opens an audited correction (category, amount, date,
  method; a reason is required). Every correction is permanently
  recorded, never a silent overwrite.
- **Receipts** — upload a PDF/JPEG/PNG receipt and download any
  previously uploaded one. Receipts are append-only — there is no
  replace or delete.
- **System-generated rows** (created automatically from a treasury
  settlement's processor fee) show a **System-generated** badge
  instead of any action button — they cannot be corrected, marked
  paid/unpaid, or deleted from this screen at all.
- **Delete** per row behind `expenses.write`, with a confirmation
  dialog before anything is removed. Unavailable for system-generated
  rows.
- **Pagination** — server-side, 20 rows per page.

