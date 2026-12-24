---
module: treasury
screen: treasury
route: /treasury
last_verified_commit: 263b34e6
related_endpoints:
  - GET /api/v1/treasury/accounts
  - POST /api/v1/treasury/accounts
  - PATCH /api/v1/treasury/accounts/{account_id}
  - PATCH /api/v1/treasury/accounts/{account_id}/set-default
  - DELETE /api/v1/treasury/accounts/{account_id}
  - GET /api/v1/treasury/accounts/{account_id}/entries
  - POST /api/v1/treasury/transfers
  - POST /api/v1/treasury/accounts/{account_id}/corrections
  - GET /api/v1/treasury/settlements
  - POST /api/v1/treasury/settlements
  - POST /api/v1/treasury/settlements/{settlement_id}/reverse
related_permissions:
  - treasury.read
  - treasury.write
  - treasury.confirm
  - treasury.reverse
related_paths:
  - backend/app/modules/treasury/frontend/pages/treasury/index.vue
  - backend/app/modules/treasury/frontend/components/ConfirmSettlementModal.vue
  - backend/app/modules/treasury/frontend/components/ReverseSettlementModal.vue
---

# Treasury

Found under the **Treasury** sidebar entry (admin only). Each account
shows its derived balance (opening + signed movements, never stored),
formatted in the clinic's currency. Failed operations surface their
error instead of closing the modal silently.

## What you can do

- **Create** cash or bank accounts (names unique per clinic), with
  an optional opening balance.
- **Set as default** — mark one active, currencied account as the
  routing default for its own currency and kind (e.g. "the" default
  USD cash account); a **Default** badge replaces the currency label
  once set, and the action disappears for that account.
- **Transfer** between accounts — both legs share one operation and
  appear in both statements. When the two accounts use different
  currencies, an **Exchange rate** field appears and is required; the
  destination leg is posted at `amount × rate` in its own currency.
  Same-currency transfers never show or accept a rate.
- **Correct** an account with a mandatory memo (audit trail, never
  silent edits).
- **Deactivate** accounts you no longer use (reversible, from the
  statement header); deactivated accounts leave the transfer pickers.
- **Confirm a card settlement** (the **Settlements** card) — pick the
  card-clearing account being settled and the receiving bank account,
  select the specific pending entries the payout actually funds (never
  an implicit "settle everything"), enter the processor's fee, and
  confirm. Gross/net update live as entries are checked.
- **Reverse a settlement** — from any settlement that isn't already
  fully reversed. You must pick a reversal type — **Correction** (it
  was recorded wrong) or **Processor reversal** (the processor clawed
  it back) — the button stays disabled until one is chosen. Choosing
  Correction additionally requires an explicit Yes/No answer to
  "was the fee actually charged?" before you can submit; Processor
  reversal instead offers an optional fee-waived amount. A reason is
  always required.
- The statement shows dates and signed amounts on outgoing legs;
  negative balances render red (warning, never a block). Amounts
  accept a decimal comma (`25,50`, also `1.234,50`), and the transfer
  pickers list active accounts only. Correcting requires a memo (the
  button enables once you type it).
