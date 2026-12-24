---
module: payments
screen: staged-collections
route: /payments/staged-collections
related_endpoints:
  - GET /api/v1/payments/staged-collections
  - POST /api/v1/payments/staged-collections
  - POST /api/v1/payments/staged-collections/{id}/cancel
  - POST /api/v1/payments
related_permissions:
  - payments.record.read
  - payments.record.write
related_paths:
  - backend/app/modules/payments/frontend/pages/payments/staged-collections/index.vue
  - backend/app/modules/payments/frontend/components/ConfirmStagedCollectionModal.vue
  - backend/app/modules/payments/router.py
last_verified_commit: 10b5cd72
---

# Staged collections

A bank transfer or direct debit is never recorded the instant it's
entered — unlike cash or card, the money isn't in hand yet, only
initiated. This screen lists every collection staged this way and
lets you confirm it (once the transfer is actually verified received
on your bank statement) or cancel it (the transfer never arrived, or
it was entered by mistake).

## Where collections come from

Staging happens from the normal collect flow — the "Collect" modal
on a budget or an invoice. Picking **Transfer** or **Direct debit**
there never records a payment directly; it creates a pending entry
here instead, and the collect modal tells you so ("Stage transfer").

## Confirming a collection

1. Open **Payments → Staged collections**.
2. Find the row (filter by status, method, or patient if the list is
   long — it defaults to showing only **Pending** rows).
3. Click **Confirm**. The amount, method and currency are fixed from
   the original staging and shown read-only. Choose where the money
   applies (on-account credit, or a specific quote), confirm the
   payment date, and add a reference or notes if useful.
4. Click **Confirm collection**. This creates the real payment —
   exactly the same way any other collection does — and the row
   here flips to **Confirmed**.

## Cancelling a collection

Click the ✕ action on a pending row (confirmation dialog). Use this
when the transfer never arrived or was staged by mistake. No payment
is ever created for a cancelled row, and a cancelled row can't be
confirmed later — stage it again if the money does show up.

## Permissions

| What you see / can do | Permission |
|-----------------------|------------|
| View the list | `payments.record.read` |
| Confirm or cancel a staged collection | `payments.record.write` |

## Troubleshooting

- **A row has sat in Pending for a long time.** That's expected — a
  bank transfer can take days to clear. Nothing here times out
  automatically; confirm it once the statement shows it, or cancel
  it if it never arrives.
- **Confirm fails with an amount/currency error.** The original
  staged amount and currency are fixed and can't be changed here —
  if the real transfer came in different, cancel this row and stage
  a fresh one with the correct figures.
- **A patient isn't showing their own staged collections anywhere
  else.** This screen is the only place staged collections are
  listed today — a patient's ledger only shows a collection once
  it's confirmed into a real payment.
