# Budget module

Dental treatment quotes, versioning, signatures, PDF.

## Public API

Routes mounted at `/api/v1/budget/`. Authenticated subset:

- CRUD + version + signature workflow (legacy).
- `POST /budgets/{id}/bundle-items` — add every member of a
  `catalog.TreatmentBundle` as grouped line items (GitHub #50, DF-49).
- `POST /budgets/{id}/{renegotiate,accept-in-clinic,resend,
  send-reminder,set-public-code,unlock-public}` (workflow rework).
  `/resend` only accepts terminal budgets (rejected/expired/cancelled)
  and republishes the plan link via `budget.superseded`.
- `GET  /budgets/{id}/pdf` — unsigned PDF.
- `GET  /budgets/{id}/pdf/signed` — signed PDF (404 if not signed).
- `GET  /budgets/{id}/signature` — signature metadata (no raw PNG).

Public subset (no staff auth, 2-factor verification — ADR 0006) under
`/api/v1/budget/public/budgets/{token}/`:

- `GET    /meta`
- `POST   /verify`           (rate-limited; sets HttpOnly cookie)
- `GET    /`                 (cookie-protected; idempotent viewed_at)
- `POST   /accept`           (cookie-protected)
- `POST   /reject`           (cookie-protected)
- `GET    /pdf/signed`       (cookie-protected; 404 until accepted;
                              10/min per token; audit via
                              `BudgetAccessLog`)

## Dependencies

`manifest.depends = ["patients", "catalog", "odontogram"]`.

## Permissions

`budget.read`, `budget.write`, `budget.admin`,
`budget.renegotiate`, `budget.accept_in_clinic`.

## Tools exposed

Agent tools in `tools.py` (wrap `BudgetService` / `BudgetWorkflowService`).

| Tool | Category | Wraps | Permission |
|---|---|---|---|
| `list_budgets` | READ | `BudgetService.list_budgets` | `budget.read` |
| `get_budget` | READ | `BudgetService.get_budget` | `budget.read` |
| `send_budget` | DESTRUCTIVE | `BudgetWorkflowService.send_budget` | `budget.write` |

`send_budget` is DESTRUCTIVE because emailing the patient is an
irreversible external side effect. Amounts here are the budget axis
only — never combined with payments data.

## Events emitted

- `budget.sent`
- `budget.accepted` (snapshot payload includes `accepted_via`,
  `plan_id`, and `items[]` with per-line `net_amount` — ex-tax, after
  line + prorated global discount — so `treatment_plan` can reprice
  sessions without reading budget rows; issue #167).
- `budget.rejected` (snapshot payload with `rejection_reason`,
  `plan_id`).
- `budget.expired` (snapshot payload with `days_overdue`, `plan_id`).
- `budget.renegotiated` (snapshot payload with `plan_id`).
- `budget.cancelled` (direct staff cancel; payload with `plan_id`,
  `reason`. Suppressed with `publish_event=False` when the cancel is
  initiated by `treatment_plan.reopen()` — see gotchas).
- `budget.superseded` (resend cloned a terminal budget to a new draft
  version; payload with old `budget_id`, `new_budget_id`, `plan_id`.
  Published **after** commit — see gotchas).
- `budget.viewed` (idempotent first-open, snapshot payload).
- `budget.reminder_sent` (snapshot payload with `milestone_days`).

## Events consumed

- `treatment_plan.treatment_added` / `treatment_plan.treatment_removed`
  / `treatment_plan.budget_sync_requested` — sync with treatment_plan
  via **snapshot payloads only** (no cross-module ORM imports).
- `treatment_plan.bundle_added` (GitHub #50, DF-49 · B10) —
  `_on_bundle_added_to_plan` distributes the bundle's implied discount
  across the sibling `BudgetItem` rows the per-item
  `treatment_added` handler already mirrored in, and tags them with the
  bundle's provenance. Matches sibling lines by `treatment_id` (a real
  column, already written by the per-item handler) rather than having
  the per-item event thread bundle tags through its own generic
  payload — keeps `treatment_added`/its handler completely
  bundle-unaware. No-ops under the exact same guard as
  `_on_treatment_added_to_plan` (no `budget_id`/no members mirrored →
  nothing to discount).
- `odontogram.treatment.performed` — mark line items done when the
  underlying tooth treatment is performed.

## Frontend slots exposed

| Slot | Ctx | Consumer |
|---|---|---|
| `budget.new.form` | `{ patient }` | `treatment_plan` registers `NewBudgetPlanHint` (patient has a draft/pending plan without a quote → go generate it from the plan, issue #177). |
| `budget.detail.sidebar` | `{ budget }` | `payments` registers `BudgetPaymentsCard` (cobrado vs pendiente, "Cobrar" action). Other modules may add follow-up reminders, signature blocks, etc. |

Budget never imports its slot consumers — the registry is the only
contract.

## Lifecycle

- `removable=False`. Billing depends on accepted budgets.

## Gotchas

- **A budget line has no `description` of its own.** The human-readable
  name comes from `BudgetItem.catalog_item.names` (JSONB), resolved with
  `app.core.i18n_names.catalog_name()` — the shared priority order, not a
  locale picked at the call site. `get_budget(include_items=True)`
  joinedloads `catalog_item`, so reading it does not lazy-load inside the
  async session. The `budget.get_budget` tool read a non-existent
  `item.description` for months because its test used an empty budget.

- **One version allocator: `BudgetService.next_version`.**
  `uq_budget_clinic_number_version` covers
  `(clinic_id, budget_number, version)`, so a new version must come from
  `max(version)` over the budget number — never from the version of the
  row being cloned. `clone_to_new_draft` (resend) used
  `budget.version + 1` while `duplicate_budget` used `max + 1`, so
  resending a terminal version twice, or resending an old terminal
  version after a newer one existed, hit the constraint and 500'd with
  the INSERT in the response body. Both paths go through `next_version`
  now; the resend route also maps a losing concurrent insert to 409.
  Resending the same terminal version more than once is allowed by
  product decision (2026-10-16): each resend becomes a new draft version,
  and the plan link follows the last `budget.superseded`. Don't add a
  "newer version exists" 409.

- **GDPR erasure retains the signer's email.**
  `erasure.BudgetErasureContributor` owns the `budget` coverage scope
  (ADR 0038, #657) and writes nothing: blanking
  `BudgetSignature.signed_by_email` would cut the signature loose from its
  `document_hash`, which is what makes the acceptance provable
  (Art. 17(3)(e)). It declares only the `email` category — there is no
  phone or national-id column here — so a phone- or identity-only run
  reports `not_applicable`. Adding a patient contact column to this module
  means updating that declaration.

- **Budget → treatment_plan is event-driven, never direct.** Don't
  import treatment_plan services or models from here. The reverse
  direction (treatment_plan → budget) is allowed because budget is in
  treatment_plan's depends. See ADR 0003.
- **Snapshot-only event handlers.** `_on_treatment_added_to_plan` and
  friends consume the data carried in the payload (catalog_item_id,
  tooth, surfaces, unit_price, budget_id) — no fetches against the
  publisher's tables. They are transactional (ADR 0019, issue #183): the
  quote mirrors the plan inside the publisher's transaction, so a failed
  mirror fails the request instead of silently dropping a line.
- **Plan reverse-lookup uses raw SQL** — `service.lookup_linked_plan`
  is the single implementation (workflow's `_lookup_plan*`, the detail
  endpoint and billing's invoice detail all go through it) instead of
  importing the `TreatmentPlan` model, so event payloads can carry
  `plan_id` without violating ADR 0003. It deliberately does NOT walk
  the `parent_budget_id` chain — a stale old version must resolve to no
  plan once the link moved on.
- **A plan-linked quote's lines belong to the plan (issue #176).**
  `add_item` / `remove_item` raise `PlanOwnsLinesError` (→ 409) when a
  plan references the budget; staff add/remove treatments on the plan
  and the `treatment_plan.treatment_{added,removed}` handlers mirror
  them. The handlers call `BudgetItemService` directly, so they are not
  gated. `update_item` (price, discount, VAT) stays open — negotiating a
  line is reception's job and the plan reprices at acceptance.
- **`budget.superseded` publishes before commit**, like every other
  event. It used to be the sole deviation: the treatment_plan handler
  points `treatment_plans.budget_id` (an FK) at the new budget row, which
  from its own session was invisible → FK violation the bus swallowed →
  relink silently lost. The handler is transactional now (ADR 0019,
  issue #183), so the row is visible and the workaround is gone.
- **`cancel_budget(publish_event=False)` is for plan-initiated
  cancels.** `treatment_plan.reopen()` cancels the budget inside its own
  transaction; an echoed `budget.cancelled` would send the plan through a
  reopen it is already performing. Direct staff cancels keep the default
  and publish. (Pre-#183 this was also a deadlock guard — the handler ran
  on its own session; it shares the publisher's now.)
- **`pricing.allocate_global_discount` is the only proration formula.**
  `_recalculate_totals` itself goes through it (issue #181): the global
  discount is prorated per line ex-tax and VAT is charged on the
  discounted base, so `total_discount`/`total_tax` on the quote equal
  the invoice's. Every per-line consumer (the `budget.accepted`
  payload, `BudgetDetailResponse.items[].{global_discount_share,
  net_line_total}`, `billing.create_from_budget`, the PDF) uses the same
  helper. Don't re-derive it — the invoice wizard and the plan sessions
  must land on the same cents. `net_line_total` (VAT-inclusive, after
  both discounts) is the figure every price surface shows; `line_total`
  is the pre-global gross, shown struck through. **Every call into
  `allocate_global_discount`/`net_line_total` from anything *other than*
  `BudgetItemService`'s own first-time pricing must wrap each item in
  `pricing.EffectiveRateView` first (GitHub #20, DF-19, closed
  2026-12-18)** — passing raw `BudgetItem` rows plus a freshly-resolved
  `taxation_enabled` flag applies *today's* org-wide setting uniformly
  to every line, even ones correctly priced under a *different* flag
  state earlier. `_recalculate_totals` was the one call site that still
  did this — silently dropped an already-taxed line's tax from the
  budget's own header total the moment any OTHER line changed after the
  flag flipped, while that line's own `line_tax` stayed correctly
  frozen. `schemas.py`/`pdf.py`/`workflow.py` already wrap with
  `EffectiveRateView`; any new consumer must too.
- **Treatment bundles** (GitHub #50, DF-49 · B10): `POST /budgets/{id}/bundle-items`
  (`BudgetService.add_bundle`) expands a `catalog.TreatmentBundle` into one ordinary
  `BudgetItem` per member — never a new line-item shape. `bundle_instance_id` (fresh `uuid4`
  per call, not a FK) tags the sibling lines one such call produced; `bundle_id`
  (`ON DELETE SET NULL`) and `bundle_name_snapshot` are informational provenance only. **None
  of the three columns are ever read by discount/invoicing/partial-invoicing logic** — a
  bundle member is indistinguishable from an ordinary item to every other code path in this
  module and in `billing`. The bundle's implied discount
  (`max(0, members_subtotal_now - bundle_price)`, computed from each member's *current*
  catalog price, never a stored field) is distributed via
  `pricing.allocate_bundle_discount` — **net/ex-tax-based, a deliberately different formula
  from `allocate_global_discount`'s gross/VAT-inclusive absolute branch**, since a bundle's
  implied discount is already net (catalog `default_price` has no VAT baked in) and dividing
  it back out of VAT would be spurious. `BudgetService._distribute_bundle_discount` is the one
  place this math runs, called both from `add_bundle` directly and from the
  `treatment_plan.bundle_added` event handler (`__init__.py`) — same "one shared formula"
  discipline as `allocate_global_discount` itself. If live member prices have dropped below
  what was valid when the bundle was created, the implied discount clamps to 0 — members bill
  at their now-lower full price, not at a `bundle_price` floor; this is documented behavior
  (see `catalog.TreatmentBundle`'s own docstring), not a silent gap.
- **Reminder eligibility is per-milestone, not a rolling cooldown
  (GitHub #26, DF-25/AUD-090, closed 2026-12-19).**
  `Budget.reminder_7d_sent_at` / `reminder_14d_sent_at` are set exactly
  once, the moment that milestone is delivered, and never cleared —
  `tasks._send_reminders_for_clinic` checks the specific column before
  sending (`days_since_send >= N and reminder_Nd_sent_at is None`), and
  the row-selection filter is simply `reminder_14d_sent_at.is_(None)`
  (once the terminal milestone fires there is nothing left to deliver
  for that budget cycle). The old design used a single rolling 5-day
  cooldown against `last_reminder_sent_at` with no memory of *which*
  milestone had fired — a budget reminded on day 7 became eligible
  again on day 13 and got a duplicate 7-day reminder instead of the
  real 14-day one. `last_reminder_sent_at` is still stamped on every
  send and stays display-only (read by `treatment_plan`'s UI) — don't
  derive eligibility from it again. If a third milestone is ever added,
  add a third dedicated column rather than generalizing to a JSON
  array; two is still a small, explicit, correctly-ordered set.
- **Budget versioning** keeps every prior version — never overwrite.
- **Public-link sessions are per-token** (cookie path scoped to
  `/api/v1/budget/public/budgets/{token}`) so a stolen cookie from one
  budget cannot unlock another.
- **`BUDGET_PUBLIC_SECRET_KEY`** signs the public session cookies and
  is independent from the global `SECRET_KEY`. Falls back in dev only.
- **Signed PDF tamper-evidence.** On accept, the workflow renders
  the signed PDF and stores its SHA-256 on
  ``BudgetSignature.document_hash``. The same hash is shown to
  staff and is what binds the signature to that exact PDF. Don't
  bypass this on new acceptance paths.
- **Public signed-PDF download** uses the same per-token cookie as
  the rest of the public flow — never expose the signed PDF on a
  cookie-less route. Audit rows go to ``BudgetAccessLog`` with
  ``success=True`` so they don't contribute to the lockout
  counter.
- ``budget.completed`` no longer exists. The transition
  ``accepted → completed`` and the manual "Mark completed" button
  were removed in 2026-04: ``completed`` was a bookkeeping flag
  with no auto-trigger and no real consumer. Use invoice paid /
  fully invoiced as the financial-closure signal instead.

## Related ADRs

- `docs/adr/0001-modular-plugin-architecture.md`
- `docs/adr/0003-event-bus-over-direct-imports.md`
- `docs/adr/0006-budget-public-link-2-factor-auth.md`

## CHANGELOG

See `./CHANGELOG.md`.
