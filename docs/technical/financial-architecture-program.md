# Dentisflow Financial Architecture Program

> **Provenance note (added 2026-12-17, this reconciliation pass).** This document was
> recovered from an external ChatGPT conversation (the previously-authoritative copy lived
> only as a published Claude artifact, `https://claude.ai/code/artifact/ceaa22ce-3fea-4306-870e-cb26bbbff92e`,
> which is no longer reachable from this repo's working sessions) and is now saved here as
> the repository-local canonical copy, per explicit product-owner instruction. Before saving,
> it was reconciled against the actual current repository rather than trusted verbatim:
>
> - **One corruption found and fixed**: every occurrence of the exchange-rate-history table
>   name had been garbled to a random-looking token (`OrahJ91ZuNL8Y2px8iYciYeHN8sfSh5eXH8`) in
>   the recovered text. The real table, confirmed directly against migration
>   `backend/alembic/versions/0022_organization_financial_settings.py`, is
>   `organization_exchange_rate_history`. Corrected in §7 and in CUR-06's row of §13.
> - **Status lines reconciled, not re-asserted stale**: the recovered text's own cutoff
>   predates several items this same program has since completed in the live repository.
>   Specifically verified against real migrations/models/commits before updating:
>   FIN-13 (§4/§13, cases 1–2), CUR-08 (§13), FIN-01, FIN-03, FIN-05, FIN-15, and CUR-07 are
>   now marked done where the recovered text still showed them pending — each annotated with
>   the real evidence (migration file, model field, or commit hash) found in the repo, not
>   simply copied from a newer claim. See the new **§16 Reconciliation addendum** at the end
>   for the consolidated record of what changed between the recovered text and this saved
>   copy, and root `CLAUDE.md`'s own Financial Architecture Program section for the
>   session-by-session log this document doesn't carry on its own.
> - Everything else below — architecture, worked examples, the acceptance matrix, the 20
>   invariants, the correction ledger — is preserved as recovered. Nothing in it was
>   invented or re-derived from scratch for this pass.

Status as of 2026-12-17 — F0 CLOSED, F1 CLOSED (2026-12-16), F2 CLOSED in full including the settings-page frontend (2026-12-17). Implementation authorized, proceeding phase by phase through F1–F9; F3 is next. No product decision is reopened in this revision — only the ten named technical corrections. No finding has been dropped, deferred, or renumbered.

Tracking register, final: FIN-01 through FIN-16, SIM-01 through SIM-09, GAP-01 through GAP-04, DIR-01/02, CUR-01 through CUR-08, SET-01/02, STG-01. (CUR-08 added 2026-12-17, found during F2's correction pass — see §13/§14.)

This document is now the canonical, standing reference for the program — updated in place as each phase lands, not superseded by a new document.

## 0. Correction ledger — every issue raised, and its resolution

Prior-revision corrections (all resolved, unchanged this pass):

| # | Issue raised | Resolution |
|---|---|---|
| 1 | §3's receivable formula was internally contradictory | One formula (§2), with six worked numeric examples |
| 2 | Scheduled sweep was framed as the primary billing mechanism | Corrected: billing visibility is a live, always-current read of already-committed transactional state — no sweep needed for the primary path (§3) |
| 3 | FIN-13's negative-entry-only reversal was insufficient | Full reversal workflow across clinical, invoice, credit-note, and payment consequences (§4) |
| 4 | Credit-note settlement was wrongly restricted to exactly one method | Multiple, summed settlement portions, including "pending," with a collection-cap rule (§5) |
| 5 | Payment confirmation and treasury/bank settlement were conflated | Two independent state machines, explicitly separated (§6) |
| 6 | Exchange-rate-history table had a malformed description and an incomplete schema | Fixed name, complete schema, validation rules (§7) |
| 7 | Base-currency protection only considered issued invoices | Broadened to every financial-activity table (§7) |
| 8 | Staged-billing cap depended on a BudgetItem that doesn't exist for a budget-independent plan | Replaced with per-session self-capping, which works identically with or without a budget — simpler than the prior design, not just budget-independent (§8) |
| 9 | Unique constraints were assumed sufficient for cross-path duplicate-recognition safety | Not sufficient — a real defect found: FIN-16 (§9) |
| 10 | Optional taxation only defaulted new records to null, not enforced at calculation time | Corrected: an org-level flag overrides the effective calculation unconditionally, without mutating any item's stored classification (§10) |
| 11 | Currency scope (base + one secondary only) | Confirmed, unchanged |
| 12 | No design existed for one checkout split across multiple currencies/methods | Full design, with the exact worked example given (§11) |
| 13 | Roadmap sequencing contradicted its own dependencies (expenses before currency/treasury; FIN-12 before its replacement existed) | Both corrected in the final F0–F9 sequence (§12) |
| 14 | Acceptance matrix referenced earlier revisions instead of standing alone; CUR-06 was cited but undefined | One complete, self-contained matrix (§13); CUR-06 and a newly-found CUR-07 are both now defined |

F0 technical closure (this pass, all resolved):

| # | Issue raised | Resolution |
|---|---|---|
| 1 | Invoice issuance must not remove/duplicate/recreate existing debt or allocations | Stated as an explicit linking-only rule in §2 |
| 2 | FIN-16's row-lock-only fix was insufficient against concurrent inserts | Advisory transaction lock (same idiom as patient_create), §1 — superseded during implementation, 2026-12-16: the advisory lock was itself found insufficient (payments-only, didn't cover treatment_plan's own race) before shipping; the fix that actually landed shares the existing PlannedTreatmentItem/Treatment row locks instead. See §1's current text and §14. |
| 3 | Credit-note settlement needed an explicit "reduction" type and cumulative caps | Fifth settlement type + two independent caps, §5 |
| 4 | Cross-currency refunds needed structured fields, not a note | disbursement_currency/amount/fx_rate_applied, distinct from the authoritative amount, §11 |
| 5 | Reversal needed to cover multiple entries/sessions/invoices/credit notes | Generalized to operate over a treatment or a staged item's complete entry set, one shared credit note, §4 |
| 6 | Base-currency protection needed to cover treasury history and concurrent writes | Broadened to full movement history + an organization-scoped advisory lock, §7 |
| 7 | FIN-13's full reversal can't be complete before credit-note settlement exists | Split across F3 (2 cases) and F5 (2 cases, after settlement lands), §12/§13 |
| 8 | Acceptance matrix needed to stand alone, with CUR-06 defined | SIM-01..09 inlined, GAP-02 corrected, all 20 invariants listed, §13 |
| 9 | Card clearing, pending transfers, fees, and confirmed balances needed to provably reconcile | One explicit reconciliation equation, tested in F9, §6 |
| 10 | Reports/exports needed to cover advances, credits, expenses — not refunds alone | FIN-04/GAP-03 broadened, §13 |

## 1. Updated reconciliation — the complete register

FIN-01 through FIN-15 — unchanged in substance from the prior revision, restated compactly in §13's matrix. One addition:

**FIN-16 (new) — Direct completion after partial session completion can over-book revenue; existing unique constraints do not prevent it**

This is the concrete defect instruction §9 of the request asked to go find, not assume away.

`treatment_plan/service.py:1060` — a `PlannedTreatmentItem` only reaches `status="completed"` once every session is terminal (`all_terminal and any_completed`). Until then it stays `pending`, even after some sessions have already been completed and booked (each via `payments/events.py`'s `on_session_completed`, keyed `source_session_id=<session>`).

`treatment_plan/events.py:93-96` — the direct-completion handler checks only `item.status == "completed"` before acting. If 2 of 3 sessions are already completed (item still `pending`), and the treatment is then marked `performed` directly via the odontogram (not through the plan's own session UI), this check passes, the item is force-completed, remaining sessions are cancelled — and `payments/events.py`'s direct-path handler (`on_treatment_performed`, keyed `source_session_id=NULL`) books the full `price_snapshot` again. The existing `uq_earned_treatment_null_session` constraint only prevents a second null-session entry for the same treatment — it has no awareness of session-keyed entries that already exist for that same treatment. Two of three sessions' revenue is recognized twice.

**Fix**, corrected for concurrency per F0 closure, and further corrected during implementation (2026-12-16). The first-draft fix — `SELECT ... FOR UPDATE` on existing earned entries, then insert — is insufficient on its own: a row lock can only serialize against rows that already exist. If the direct-completion path and the final-session-completion path for the same treatment commit their respective "what already exists" reads at genuinely the same instant, each can see the same (incomplete) existing set and both proceed to insert, because neither has anything yet to lock against the other.

A second draft tried a Postgres advisory transaction lock keyed on the treatment id (`pg_advisory_xact_lock(hashtextextended('treatment_earned:{treatment_id}', 0))`, the same idiom as `PatientService.create_patient`), held independently by `payments/events.py`. Manual race-ordering analysis caught this as still insufficient before it shipped: a payments-only lock cannot stop `treatment_plan`'s own session-status check-then-update (a different table, a different module) from racing a direct completion — the earned-ledger write is downstream of a decision already made unsafely one layer up.

The implemented fix uses row locks already native to each path, re-ordered to share one authoritative serialization point — no new lock primitive, no advisory lock. `treatment_plan/events.py`'s direct-completion handler already row-locked `PlannedTreatmentItem` (`.with_for_update()`, pre-existing code). `treatment_plan/service.py`'s `complete_session` now row-locks the same `PlannedTreatmentItem` row (`_load_item_with_sessions(..., lock=True)`) before its own session-status check-then-update — one row, one lock, contended by both paths, so whichever transaction gets there first runs to completion before the other proceeds. `payments/events.py` itself declares no lock at all now; it relies entirely on the publisher (`treatment_plan`) having already serialized, and just sums existing `PatientEarnedEntry` rows and books the remainder.

A second, independent defect surfaced only by a genuine two-connection test: locking `PlannedTreatmentItem` first and `Treatment` second in `complete_session` deadlocked Postgres, because the direct path locks `Treatment` first (via `TreatmentService.perform`'s own UPDATE) and `PlannedTreatmentItem` second (via the subscriber) — the opposite order. `complete_session` now locks `Treatment` first too, matching the direct path's order. This was caught and fixed in the same implementation pass; see `treatment_plan/CLAUDE.md`'s FIN-16 gotcha for the mechanical detail, since any future third code path touching both rows must adopt the same order.

The authoritative invariant: a treatment's total recognized revenue, summed across every earned entry that references it by any key, never exceeds its `price_snapshot` — enforced by one shared row-lock chokepoint (`PlannedTreatmentItem`/`Treatment`, consistently ordered) that both completion paths pass through, not by a unique constraint or an independent lock per module.

Other interleavings checked and confirmed already safe: identical-event retries and same-scenario concurrent requests (existing `ON CONFLICT DO NOTHING`, confirmed by constraint definition — and additionally serialized by the same row locks, so there is no remaining path where two truly concurrent writers for one treatment interleave). Session completion after an already-direct-completed item (`events.py`'s `item.status == "completed"` short-circuit plus the session's own terminal `cancelled` state) is now covered by an explicit regression test, not left as "very likely already safe": `tests/test_treatment_plan.py::test_fin16_direct_perform_after_partial_session_books_remaining_only` (sequential) and `::test_fin16_concurrent_direct_perform_and_session_completion_never_overbook` (genuine two-connection concurrency, mirroring `test_concurrent_identical_creates_yield_exactly_one_success`'s pattern — independent `async_session_maker()` connections via `asyncio.gather()`, not sequential calls on one shared session). Both confirmed via git stash-style reversion to fail against the pre-fix code (the concurrency test reproduces the real `DeadlockDetectedError` against the lock-order-inverted intermediate state, and over-booking against the no-lock-at-all original) and pass against the fix.

## 2. The authoritative patient-obligation and settlement model

Four numbers, each with exactly one definition, never overlapping:

**Patient Receivable** (what the patient owes right now) = Σ(open balance of every issued, not-fully-settled invoice) + Σ(gross charge of every uninvoiced chargeable item — earned entries and manual invoice-eligible charges alike, closing FIN-15)

Where open invoice balance = `invoice.gross_total` − Σ(payments and credit-note settlement portions of type "reduction"/"reapplication" already applied to it), always computed live from the source payment/settlement rows, never a separately-trusted cache.

**Available Unrestricted Credit** = unreserved on-account balance, refund-aware (FIN-03). Never subtracted from Receivable — money either sits here (unapplied) or has already reduced an invoice's open balance (and is therefore already reflected there). It cannot be both, so there is nothing to double-subtract.

**Reserved Advance** (SET-01) = on-account balance earmarked for one specific future budget/treatment. Shown separately; excluded from Available Unrestricted Credit and from the general FIFO sweep; applies only when its named target is actually billed.

**Pending Refund Obligation** (new, from §5) = money the clinic owes the patient via a credit-note settlement not yet executed. Opposite sign from Receivable; never merged into either Receivable or Credit.

Invoice issuance is a pure **linking** operation, stated explicitly per F0 closure: creating an invoice line from an existing earned entry or manual charge only ever sets that entry's/charge's `invoice_item_id` — it never creates a second obligation, never deletes or mutates the entry/charge itself, and never touches any payment or `PaymentAllocation` row already associated with it. This is exactly how the formula above stays non-contradictory: an entry is counted once, either in Bucket B (uninvoiced) or via its invoice's open balance in Bucket A (invoiced), determined solely by whether `invoice_item_id` is set — never by a second, independent calculation that could disagree with the first.

**The amount to actually collect right now**, made explicit (2026-12-17): Receivable and Available Unrestricted Credit are deliberately never merged into one stored figure (above), but any screen asking "how much should this patient pay today" must display their net — `max(0, Receivable − Available Unrestricted Credit)` for what's still owed, or the surplus if Credit exceeds Receivable — not the two raw numbers side by side with staff left to subtract mentally. This is what makes the A0 prepayment case (below) behave correctly end to end: Receivable alone doesn't drop when a deposit is taken, but the net owed does, immediately. SIM-03's one-screen patient financial summary (F7) is where this net figure is surfaced in the final UI; F4, which implements this formula for the first time, must expose the net as a field on whatever endpoint F7 ends up consuming — not defer "net" to F7 as a presentation-only afterthought.

**Known live instance of FIN-01, not a new finding** — named explicitly so F4 replaces the right code: `payments/service.py`'s `LedgerService.get_patient_ledger` (currently deployed) computes `clinic_receivable = max(0, total_earned − net_paid)` — summing every `PatientEarnedEntry` and every `Payment` for the patient globally, with no invoice-linkage awareness, no manual-charge inclusion (FIN-15), and no tax-inclusive/exclusive distinction (the defect FIN-01 is literally about). It happens to look like it handles the A0 prepayment case (because any payment immediately lowers the naive subtraction), but it does so by the wrong mechanism and is wrong in the ways FIN-01/FIN-03/FIN-15 already document. F4 must replace this function's formula with §2's exact one (invoice-open-balance + uninvoiced-gross, net-of-credit as above) — this is confirmation that FIN-01's existing F4 scope already covers this function; no new ticket is needed, but F4's acceptance test must include the A0 sequence explicitly, not just the post-invoice sequence already in FIN-01's row.

> **Reconciliation note, 2026-12-17 (this pass):** this item is done, not merely scoped.
> `LedgerService.get_patient_ledger` (`backend/app/modules/payments/service.py`) now computes
> `total_earned_gross` (tax-inclusive, zeroed when `taxation_enabled_for_clinic` is false) and
> uses it for `patient_credit`/`clinic_receivable`, closing the tax-exclusive/tax-inclusive gap
> directly. `billing/service.py`'s new `PatientReceivableService.get_patient_receivable`
> implements the full invoice-open-balance + uninvoiced-gross formula from this section,
> including the on-account double-booking fix (FIN-05) netting out payments already linked via
> `InvoicePayment` from `available_credit`. See §16.

### Worked examples, one continuous patient, base currency EUR

Corrected/added, 2026-12-17 — a prepayment-before-invoicing scenario was missing from this table, flagged directly: "a patient who pays before invoice issuance must immediately have the correct outstanding balance." Reasoning through it against the formula above (it was never previously worked through in writing, which is itself the gap being closed here — the formula already supported it correctly once actually read closely, but no one had verified that in writing): a pre-invoice payment has nothing to allocate against yet (no invoice line, and `PaymentAllocation.target_type` has no "against this specific uninvoiced earned entry" option — only budget/on_account exist today), so it lands as on-account credit. Receivable itself does not drop (the uninvoiced gross charge is still real and still billable) — the net amount actually owed right now is Receivable minus Available Unrestricted Credit, which the four-number model already makes correct by construction (§2's own text: "money either sits here... or has already reduced an invoice's open balance... there is nothing to double-subtract"). The step below makes this explicit with a new row (A0) inserted before the original Step A:

| Step | Event | Receivable | Credit | Pending |
|---|---|---|---|---|
| A0 | Patient pays a €50 deposit before any treatment is performed or any invoice exists | €0 | €50 (on-account) | €0 |
| A | Doctor performs €100 net + €21 VAT filling, directly, no plan/budget | €121 (uninvoiced) | €50 (unchanged — still unapplied, nothing to invoice against yet) | €0 |
| C | Patient pays €50 cash | €71 | €0 | €0 |
| D | Patient pays remaining €71 — invoice auto-flips to paid | €0 | €0 | €0 |
| E | Staff adds a €30 manual line (retail item, no treatment link) on a new invoice, issued | €30 (FIN-15's fix in effect — a line with no earned entry still counts) | €0 | €0 |
| F1 | A €20 credit note is issued against the Step-D invoice (already fully paid), settled entirely as patient credit | €30 (unchanged — the paid invoice's own balance stays €0; the credit note is a new, separate obligation) | €20 | €0 |
| F2 | (alternative to F1) The same €20 credit note settled as "pending" (a refund is intended but not yet executed) | €30 | €0 | €20 |
| F3 | (alternative to F1) The same €20 credit note settled mixed: €10 refunded immediately (cash already handed back), €10 as credit | €30 | €10 | €0 |

F3 also demonstrates the refund cap: the original invoice collected €121, so refunding up to €121 total across all its credit notes is legitimate; refunding more than was ever collected is rejected outright (§5).

## 3. Immediate automatic billing — corrected, not sweep-driven

The scheduled sweep from the prior revision is withdrawn as the primary mechanism, per instruction. The actual mechanism is simpler and already structurally present:

- `TreatmentService.perform()` already creates the treatment's status change and its `PatientEarnedEntry` in one transaction (`db=db`, ADR-0019). The moment that transaction commits, the entry is live, committed, queryable data.
- "Eligible for invoicing" is a direct, always-current query — `patient_earned_entries` (and manual-eligible charges) with no linked invoice line. The Patient Financial Summary and Collect Payment screens query this live, every page load. There is no delay to design around, because nothing asynchronous sits between "treatment performed" and "visible at reception."
- Transactional consistency: already enforced by the existing ADR-0019 transactional-handler contract — a failure anywhere in the chain rolls back the whole operation; nothing partial is ever visible.
- Durable event delivery: the publish is in-process and synchronous inside that same transaction — "delivery" is the commit. There is no queue to lose a message from.
- Retry behavior: a failed `perform()` call leaves nothing committed; the caller retries the identical call cleanly, from a clean starting state — not a duplicate-booking risk.
- Failure recovery: the only genuinely separate transaction is invoice issuance itself (linking an eligible entry into an invoice line). If that fails, the entry simply remains unlinked and eligible, exactly as before — retrying "issue invoice" is safe and idempotent by construction.
- A narrow, explicitly non-primary reconciliation job may still run periodically — purely as an operational reminder (e.g., flagging an entry unlinked for more than 24 hours in case staff simply forgot), never as a correctness mechanism, since the live query is already always correct.

This directly satisfies "the receptionist must never manually reconstruct clinical charges" — the eligible-work list is always populated the instant a treatment is performed, with zero lag.

## 4. Treatment reversal — full workflow, not a bare negative entry

New `TreatmentStatus` value: `reversed` (additive to `planned`/`performed`). `TreatmentService.delete()` is retired for any `performed` treatment — hard delete remains available only for `planned` (never-performed, no financial consequence) treatments; a guard clause rejects any attempt to delete a `performed` one, directing to the new reversal path instead.

`TreatmentService.reverse(target, reason, authorized_by, settlement_choices?)`, generalized per F0 closure to operate over the complete set of earned entries tied to the thing being reversed — not just one. `target` is either a single `treatment_id` (the direct-completion case, exactly one earned entry) or a `planned_treatment_item_id` (the staged case, one earned entry per completed session under that item — reversing the item reverses all of them together, in the same transaction, never one at a time). One transaction, acquiring the same row-lock chokepoint as §1's (implemented) FIN-16 fix — Treatment then PlannedTreatmentItem, in that order, for every treatment the target touches — plus `FOR UPDATE` on every affected earned entry, for the duration:

| Current financial state, per affected entry | Action |
|---|---|
| No invoice line linked | A compensating earned entry (negative, `reverses_entry_id` set to the original) — no credit note needed for this entry |
| Linked to a draft (unissued) invoice line | Remove the draft line (safe — not yet fiscal), plus the compensating earned entry |
| Linked to an issued, unpaid invoice line | Added to one shared credit note covering every such entry in this reversal, each as its own line, settled via a reduction portion (§5) — plus the compensating earned entry |
| Linked to an issued, paid (fully or partially) invoice line | Same shared credit note, settlement type(s) chosen by the authorized user from §5's now-five options (including mixed), capped at what was actually paid for that specific line — plus the compensating earned entry |

Corrected, 2026-12-17 — "one shared credit note" was never structurally possible and the design is wrong as previously written. `Invoice.credit_note_for_id` (`billing/models.py:102`) is a single, nullable FK — one credit note always references exactly one original invoice; there is no junction/many-to-many table, and this program does not add one (no new core billing primitive beyond what §4 already scopes). A staged item whose sessions were invoiced across multiple original invoices therefore cannot be reversed with a single credit-note row. The corrected design: when a reversal's affected entries span more than one original invoice, the reversal creates one linked credit note **per original invoice touched** (never more than one against any single invoice), each carrying its own lines and its own settlement portion(s) — but all of them created together, inside the same transaction, under one `TreatmentReversal`-linking row (§4's own "one linking row if the reversal was item-level" concept, reused as the tie — not a new table) so the whole multi-invoice reversal is still exactly one authorized action, auditable as one event, even though it is N credit-note rows rather than one. When every affected entry happens to share one original invoice (the common case), N = 1 and this degenerates to the simple case with no special handling. This correction is design-only as of this pass — FIN-13's issued/paid cases (where this matters) are F5 scope, not yet built; F5's implementation must follow this corrected design, not the withdrawn "one shared credit note" version. This is also precisely why F3 cannot fully implement the issued/paid cases of this workflow on its own — see §12's corrected phase gate.

Then: every affected treatment's status → `reversed` (never deleted — clinical history, odontogram record, every linked row stays exactly as it was, just flagged); for an item-level reversal, the `PlannedTreatmentItem` itself moves to a parallel `reversed` status alongside its treatments. One new `TreatmentReversal` audit row per reversed treatment (`treatment_id`, `reason`, `authorized_by`, `timestamp`, resulting compensating-entry id, resulting shared credit-note id if any, resulting settlement portion id(s) if any) plus one linking row if the reversal was item-level, tying the individual `TreatmentReversal` rows together under one authorized action. Exactly-once: a unique constraint on `TreatmentReversal.treatment_id` — each treatment can be reversed once; undoing a reversal or reversing twice is a separate, fully manual, fully audited correction, not an automated path.

> **Reconciliation note, 2026-12-17 (this pass):** FIN-13's first two cases (no invoice line
> linked; linked to a draft invoice line) are done, confirmed via `backend/app/modules/odontogram/migrations/versions/odo_0003_treatment_reversals.py`,
> `backend/app/modules/payments/migrations/versions/pay_0008_earned_entry_reversal.py`, the
> `TreatmentStatus.reversed` value and `TreatmentReversal` model, and
> `backend/tests/test_treatment_reversal.py` (8 tests, including the multi-session
> generalization described in root `CLAUDE.md`'s F3 section). Committed and pushed. The
> issued/unpaid and issued/paid cases (this section's third and fourth rows, needing §5's
> settlement mechanism) remain F5 scope, genuinely not started. See §16.

## 5. Credit-note settlement — corrected to support mixed and pending

A credit note settles via one or more **portions**, each typed `reduction` (lowers the original invoice's still-open, unpaid balance — the explicit fifth type F0 closure requires alongside the other four) / `refund` / `credit` / `reapplication` / `pending`, each with its own amount. Enforced at the transactional-service level before commit: Σ `portion.amount` == `credit_note.total`, exactly.

Two independent cumulative caps, both enforced, not one:

1. Σ every credit-note total ever issued against one invoice ≤ that invoice's own original gross total — a line (or a whole invoice) can never be credited for more than it was ever worth, across however many separate credit notes are issued against it over time.
2. Σ `refund`-typed portions across every credit note against one invoice ≤ Σ actual payments collected against that invoice — refunding money that was never collected is rejected outright, independent of cap 1.

Each portion is independently idempotent: a `pending` portion later executed (e.g., a refund actually wired) flips that portion's own status to `executed` once, never re-executes, and that transition is what creates the Payment-reducing or treasury-outflow consequence described in §6 — not the credit note's issuance itself.

## 6. Payment confirmation vs. treasury/bank settlement — two independent state machines

**Patient-facing (`Payment`)**: created the moment staff confirms the transaction itself succeeded — cash handed over, card terminal returned an approval, a bank transfer the clinic's own account has already shown as received. Creating this row immediately reduces the patient's receivable (§2), independent of whether the money has finished clearing anywhere.

**Clinic-money-facing (`TreasuryEntry`, gains a `status`: `pending`/`confirmed`)**: tracks where the clinic's own money actually sits and its clearing state.

- **Cash**: posts `confirmed` immediately — nothing to clear.
- **Card**: the terminal's approval is itself sufficient evidence to create the `Payment` right away (the processor has guaranteed the funds), but the `TreasuryEntry` posts into a "card clearing account" as `pending`. When the bank's settlement batch arrives (a manual, authorized action — no gateway integration, per instruction), staff marks it `confirmed`, which posts the transfer from clearing to the real bank account, net of any processor fee — the fee itself is a separate, auditable, small outflow entry, never silently netted into the original payment amount. None of this ever creates a second `Payment` row; the patient's obligation was already settled at approval time.
- **Bank transfer**: the opposite order from card, specifically because there is no equivalent "guaranteed" confirmation at the moment the patient claims to have sent it. A `Payment` is created only once the clinic's own account confirms receipt — at which point the `Payment` and its `TreasuryEntry` are created together, both already `confirmed`. An unconfirmed transfer is not recorded as a `Payment` at all, and therefore never reduces the patient's receivable, until confirmed.

**Reconciliation invariant**, made explicit per F0 closure; corrected 2026-12-17 — the prior wording used the bank account's entire balance, which is wrong: a clinic's real bank account also holds cash deposits, bank-transfer payments, expense withdrawals, and every other unrelated treasury movement — "confirmed bank balance" as a whole-account figure can never equal a sum of card-only payments, so the equation as originally written could never actually reconcile against a real account and was untestable as stated. The corrected invariant restricts the bank-side term to only the settled-card movements, not the account's balance: at any point in time, `pending card-clearing balance + Σ settlement fees deducted + Σ confirmed card-settlement movements posted from clearing into the bank account == Σ every card payment ever processed, net of refunds against those same payments`. The right-hand side and every left-hand term are scoped to card-related `TreasuryEntry` rows only (identified by their originating clearing-account movement, §6's own `status`: `pending`/`confirmed` column plus a card-settlement source tag — no new table, just the existing filter already implicit in "card clearing account"). This is not just a design intent — it is the literal query F9's acceptance testing runs against seeded card-clearing/fee/settlement scenarios, so card clearing, pending transfers, settlement fees, and the card-attributable portion of the bank balance are proven to reconcile, not merely asserted to be "distinct," and not conflated with the account's unrelated cash/transfer/expense activity.

## 7. Exchange-rate history and base-currency protection — corrected

`organization_exchange_rate_history` table — fixed name, complete schema; corrected 2026-12-17 to match the implemented model exactly, the prior revision's pseudo-schema was malformed — missing a comma and using the wrong column type:

```
id UUID PRIMARY KEY,
organization_id UUID NOT NULL REFERENCES organizations(id),
base_currency VARCHAR(3) NOT NULL,
secondary_currency VARCHAR(3) NOT NULL,
rate NUMERIC(18, 6) NOT NULL,                      -- CHECK (rate > 0)
                                                     -- CHECK (base_currency <> secondary_currency)
effective_from TIMESTAMPTZ NOT NULL,
set_by_user_id UUID REFERENCES users(id),
created_at TIMESTAMPTZ, updated_at TIMESTAMPTZ      -- TimestampMixin
```

Validation: reject `rate ≤ 0`; reject `base_currency == secondary_currency` (an ambiguous, meaningless pair). Each row is self-contained — it records which currency pair the rate applied to, not just the number, so a later change to the organization's configured pair never makes an old history row ambiguous.

Base-currency protection, broadened further per F0 closure: changing `base_currency` is **blocked outright** (not "restricted," not "warned about" — blocked) if the organization has any row in `patient_earned_entries`, `payments`, issued `invoices`, accepted `budgets`, `expenses`, or any `treasury_entry` ever posted (its full movement history, not merely the account's current balance — a currency change is never safe to allow just because today's balance happens to net to zero if movements exist in that history), across any of its clinics. No currency-transition feature is promised by this program — the restriction alone satisfies the instruction. Nothing historical is ever silently relabeled.

Concurrency protection, corrected 2026-12-17 — the prior design was insufficient and genuinely untested. The original design had the base-currency-change endpoint take `pg_advisory_xact_lock` (exclusive) keyed on the organization id, and claimed this closed the check-then-act race — but an advisory lock only ever serializes against another transaction taking the same lock, and nothing else in the codebase ever did. In practice this meant the endpoint only ever contended with a second, concurrent currency-change request for the same organization; a real financial write (a payment, an invoice being issued, a budget being accepted, an expense, a treasury entry, an earned entry) could still land in the exact race window between the existence check and the change, with zero serialization. "Every relevant financial writer must participate in the same serialization mechanism" cannot be achieved by remembering to add a lock call at every current and future write call site across five different modules — that is exactly the kind of thing a forgotten call site quietly breaks, and auditing this during the correction found it had, in fact, never been wired anywhere.

The fix moves the chokepoint into the database itself: one shared Postgres trigger function, `fn_lock_org_currency_change()` (core migration `0025`), takes a shared advisory lock (`pg_advisory_xact_lock_shared`) on the same key, resolved from the writing row's `clinic_id`. Each of the five modules owning one of the six financial-activity tables attaches its own trigger to its own table, in its own migration branch (payments — `pay_0006`, on `patient_earned_entries` and `payments`, `BEFORE INSERT`; billing — `bil_0008`, on `invoices`, `BEFORE INSERT OR UPDATE OF status`, gated `WHEN (NEW.status <> 'draft')` to match the existence check's own condition exactly; budget — `bud_0005`, on `budgets`, gated `WHEN (NEW.status IN ('accepted','completed'))`; expenses — `exp_0003`; treasury — `tre_0002`), each declaring `depends_on = ("0025",)` so Alembic orders the shared function's creation first regardless of which branch head runs next. Many concurrent financial writers can hold the shared lock at once (shared locks don't conflict with each other) — only the currency-change endpoint's exclusive lock (unchanged) actually blocks on it: an exclusive-lock request waits for every currently in-flight shared holder to finish, and blocks any new shared acquisition from starting until it releases, which is exactly the serialization the check-then-change sequence needs. A trigger-based chokepoint means every writer participates automatically, including any future call site against these tables — not a thing that has to be remembered per call site.

Verified with genuine two-connection concurrency, not test orchestration (`tests/test_organization_currency_concurrency.py`, `alembic_roundtrip`-marked — it needs the real migrated schema, which a `create_all()`-built test database doesn't have, since a trigger defined only inside a migration's raw SQL is invisible to ORM metadata reflection; confirmed directly — an earlier version of this test ran against the ORM-reflected schema and "passed" without the trigger ever firing at all, which is exactly the trap a non-`alembic_roundtrip` test would have fallen into here): one connection holds the exclusive lock open for 1s; a second, independent connection's `INSERT INTO payments` (and separately, an `UPDATE invoices SET status = 'issued'`) both measurably block for the full duration and only complete after the first connection's transaction commits — while a draft invoice insert, which the gated trigger correctly treats as not-yet-financial-activity, completes immediately, unblocked, regardless of any lock state in the system. A collateral bug was caught and fixed in the course of this verification: treasury's own uninstall-roundtrip test downgraded with a hardcoded `treasury@-1`, which only reached the module's actual empty state back when its branch had exactly one revision — adding `tre_0002` grew the branch to two, so that single downgrade step left `tre_0001` (and both tables) still installed. Fixed with the same bounded-loop pattern expenses' sibling test already used for the identical reason (documents/inventory's original precedent) — not a hardcoded step count.

## 8. Staged billing, independent of a budget — simplified

The prior revision's `BudgetItem.invoiced_amount` cap is withdrawn — unnecessary once the real mechanism is identified. `PlannedTreatmentItemSession.amount` is already the authoritative per-session agreed amount, with or without a budget:

- **With a budget**: `_reprice_sessions` already scales sessions to sum exactly to the accepted budget item's signed total, at repricing time — invoicing doesn't need to re-check this; it's already true by construction before any session is even completable.
- **Without a budget** (DIR-02's direct-activation path): sessions simply keep whatever amount they were assigned when added to the plan — that amount is the agreed total, by definition, since there was never a budget to reprice against.

In both cases, `InvoiceItemFromTreatment`/`FromSession` invoices exactly a session's own `.amount` — never a computed fraction — and a uniqueness rule on the session→invoice-line link prevents invoicing the same session twice. This self-caps overbilling identically on both paths, with no new "fractional unit" representation and no dependency on a `BudgetItem` that may not exist.

## 9. See FIN-16 (§1) for the cross-path recognition defect and its fix — the substantive content of this section.

## 10. Optional taxation — enforcement corrected

The org-level `taxation_enabled` flag (`OrganizationFinancialSettings`) is checked at calculation time, every time — in `catalog/pricing.py`/`billing/service.py`, wherever `vat_type_id`/`VatType.rate` is read. If `taxation_enabled=False`: the effective rate used in that specific calculation is forced to zero, unconditionally, regardless of what `vat_type_id` an item still carries or what `VatType.rate` says. The stored classification is never mutated — re-enabling taxation later restores every item's original behavior exactly, because nothing was ever changed on the item itself, only the calculation's output was overridden for the duration `taxation_enabled` was false.

This reuses the existing `VatType` model (clinic-scoped, confirmed via direct read — `catalog/models.py:33`) as-is. No new tax-configuration structure is introduced; the prior revision's `default_tax_configuration` JSONB field is dropped as unnecessary. A second float-precision defect found in this same model, folded into FIN-14: `VatType.rate` (`catalog/models.py`) is also a native `Float`, the same class of defect as `InvoiceItem.vat_rate` — both migrate to `Numeric` together.

Historical documents and their tax snapshots are untouched by any later toggle, per the existing immutability invariants — this section changes nothing about history, only about how a new calculation reads the flag.

## 11. Currency scope and mixed-currency checkout

Scope, confirmed unchanged: exactly one configurable base currency and one optional secondary currency per organization. No unsupported third currency without a dedicated, separately-authorized exchange-rate architecture capable of handling more than a pair — not built in this program.

**Mixed-currency checkout, new design**: one Collect Payment action creates multiple `Payment` rows in a single transaction — one per currency/method portion — all sharing a new `collection_batch_id` (a plain grouping key, not a new heavyweight model) for receipt printing and audit, all allocated together against the same target via the existing allocation mechanism. Each portion independently carries its own currency, amount, method, `fx_rate_applied` (null if already base currency), `base_currency_equivalent`, and destination treasury account/clearing entry (§6). The checkout's total base-currency-equivalent across every portion is what gets checked against D7's rounding tolerance — not each portion individually, since a portion can be currency-exact on its own while the sum still carries a small aggregate remainder.

**Worked example** (as given): patient owes $90. Receptionist collects $50 USD cash + 4,000,000 LBP cash (rate 100,000 LBP/USD → $40 equivalent) in one action.

- Payment A: 50.00 USD, `fx_rate_applied` = NULL, `base_equivalent` = 50.00 USD
- Payment B: 4,000,000 LBP, `fx_rate_applied` = 100,000, `base_equivalent` = 40.00 USD
- `collection_batch_id`: shared between A and B
- Total base equivalent: 90.00 USD → Receivable: 0.00

**Refund rule**, corrected to structured fields per F0 closure — a descriptive note is insufficient. A refund always references one specific original `Payment` row and carries its own authoritative amount/currency, fixed to that original payment's currency — never a new, invented conversion at the authoritative level. When the clinic physically disburses in a different currency than the original payment (a till choice, e.g. patient paid USD, wants cash back in LBP), the refund row additionally carries: `disbursement_currency`, `disbursement_amount`, `disbursement_fx_rate_applied` (the rate used for that specific disbursement, independently of whatever rate applied to the original payment) — all structured columns, not a free-text note. The resulting treasury movement reflects the disbursement currency/amount (what actually left the till); the patient's ledger reflects the authoritative amount/currency (what the original payment was in) — the two are reconciled by the stored `disbursement_fx_rate_applied`, not by prose.

> **D7, recovered partially — flagged, not invented (this pass).** This document's own F0
> line references "approval of D1–D10" as pre-existing decisions, but the recovered text does
> not carry D1–D10's own definitions anywhere — only this section's passing references to
> "D7's rounding tolerance." The implementation in F4 (§16) therefore made an explicit,
> narrowly-scoped engineering call rather than guessing at a broader policy: the aggregate
> rounding tolerance for one mixed-currency checkout is **one minor unit of the base
> currency** (i.e. the smallest representable amount for that currency's own decimal
> precision — 1 cent for a 2-decimal currency, 1 unit for a zero-decimal currency like LBP),
> applied only to the sum of a batch's base-currency equivalents against the amount actually
> due, never per-portion. If the original D1–D10 decisions are recovered later and specify a
> different tolerance or method, this is the one place in the codebase to update
> (`payments/service.py`'s `MIXED_CURRENCY_ROUNDING_TOLERANCE` constant — see §16).

## 12. One sequential roadmap — F0 through F9, corrected

| Phase | Contents | Gate | Correction applied |
|---|---|---|---|
| F0 | This document; approval of D1–D10 and this architecture | — | — |
| F1 | FIN-02 (the one-line multiplication fix), FIN-16 (the locked-remaining-amount fix — must land with FIN-02, same code path), FIN-09's soft-delete only (no currency/treasury dependency yet), FIN-14 (vat_rate/VatType.rate → Numeric), CUR-02 (frontend formatter adoption) | F0 | FIN-16 added; FIN-09's currency/treasury-linked portions moved out (see F6) |
| F2 | OrganizationFinancialSettings, organization_exchange_rate_history (CUR-01, CUR-06), settings page, base-currency protection (§7) | F0 | Unchanged |
| F3 | DIR-01, DIR-02, STG-01 (§8's simplified design), FIN-13's reversal workflow for its first two cases only (no invoice line linked; linked to a draft invoice line — neither needs a credit note) | F1 (needs FIN-02/FIN-16 correct before anything bills on top of them), F2 not required — this phase is currency-independent | Corrected — F3 is explicitly partial for FIN-13, not complete. The issued-invoice cases cannot exist yet; see F5. Status 2026-12-17: DIR-01/DIR-02/STG-01 done (see §14); FIN-13's two cases **now also done** (§16, this pass) — F3 is complete. |
| F4 | FIN-01 (§2's formula), FIN-03, FIN-05, SET-01, CUR-04 (payment selection), CUR-07 (notification-context formatting), D7 rounding, §11's mixed-currency checkout | F2, F3 | CUR-07 added; mixed-currency checkout placed here, not deferred to F7. Status 2026-12-17: **F4 complete** — FIN-01/FIN-03/FIN-05/FIN-15/CUR-07/CUR-08-foundation/SET-01/CUR-04/D7/§11 all done — see §16. |
| F5 | FIN-06 and §5's multi-portion settlement, FIN-10, GAP-01, the remaining two FIN-13 reversal cases (issued-unpaid, issued-paid), which depend on this phase's settlement mechanism existing | F4 | Settlement design now complete; FIN-13 formally closes here, not in F3 — corrected dependency per F0 closure. Status 2026-12-18: **F5 complete** — FIN-06, FIN-13 (cases 3–4, closing it in full), FIN-10, and GAP-01 all done. |
| F6 | FIN-07, CUR-05, SET-02, §6's two-state-machine treasury design, the currency/treasury-linked portions of FIN-09/D3 moved from F1 | F4 | Expense/treasury-account currency work correctly sequenced after F2's foundations, per instruction |
| F7 | Unified workflow, FIN-12 (moved here from F1 — the redundant "generate budget" button and `billing_mode` cleanup only make sense once DIR-02's direct-activation path and the unified workflow actually replace what they're removing), full currency-presentation adoption (including CUR-08, done 2026-12-17 — see §16) | F3, F4, F5, F6 | FIN-12 placement corrected |
| F8 | FIN-04, GAP-03, the historical-reconciliation dry-run | F4, F5 | Unchanged |
| F9 | Full automated regression, financial reconciliation, manual end-to-end acceptance | Everything above | Unchanged |

Internal tasks inside one phase may run in parallel; phases gate sequentially exactly as shown. This remains the one program root `CLAUDE.md`'s sequencing gate on SC-1/SC-3 refers to.

## 13. Consolidated acceptance matrix — complete, self-contained

| ID | Finding/gap | Phase | Evidence | Required test | Migration | Acceptance criterion |
|---|---|---|---|---|---|---|
| FIN-01 | Tax-exclusive production vs. tax-inclusive debt | F4 — **Done, 2026-12-17** | `treatment_plan/service.py:2002`, `payments/service.py:521` | §2's Step-B example, exact | None (formula-only) | €100+€21 VAT paid in full → €0 receivable |
| FIN-02 | Double tooth-count multiplication | F1 | `odontogram/service.py:864-868` | Flat €100×3 teeth → €100 | None | Exact amounts per §13 of the first revision's matrix |
| FIN-03 | Refunds not netted in budget/on-account sums | F4 — **Done, 2026-12-17** | `payments/service.py:220-333` | €108 paid, €20 refunded → €88 net, every view | None | Single consistent figure across budget/invoice/export |
| FIN-04 | Exports/reports omit refund, advance, credit, and expense economics — broadened per F0 closure, not refunds alone | F8 | `accounting_export/service.py:94` | Export/report reflects FIN-03's netted refund figure and correctly includes unallocated payments, reserved/unrestricted advances, applied credit, and expenses, each exactly once, in the organization's base currency | None | Every exported/reported total matches the live authoritative figure (§2), with no double count across any of these categories |
| FIN-05 | Manual-invoice double-booking | F4 — **Done, 2026-12-17** | `billing/router.py:946`, issue #178 | Pay a manual invoice → credit balance does not also rise | None (behavior change only) | One euro settles one obligation, never two |
| FIN-06 | Credit notes unsettled | F5 — **Done, 2026-12-18** | `billing/workflow.py:559` previously had no settlement concept at all | §5's multi-portion scenarios — `tests/modules/billing/test_credit_note_settlement.py` (7 tests, including the F1/F2/F3 worked examples; confirmed 3 to fail against a revert of the reduction/credit consequences) | New `credit_note_settlement_portions` table (migration `bil_0011`) | Σ portions == credit-note total, always — verified. Three of five types (`reduction`, `refund`, `credit`) have a real, immediate consequence; `reapplication`'s spend workflow is explicitly not yet built (see `billing/CHANGELOG.md`) |
| FIN-07 | Treasury disconnected | F6 | `treasury/models.py` docstring | One payment → exactly one treasury entry | `TreasuryEntry.status` column | No duplicate posting on retry |
| FIN-08 | (superseded by CUR-01/03/06, not deleted) | F2 | — | — | — | — |
| FIN-09 | Expense hard-delete | F1 soft-delete half: Done, 2026-12-16 / F6 (currency+account, not yet started) | `expenses/service.py` (`delete_expense`, `list_expenses`, `get_expense`, `monthly_totals_by_category`), `expenses/models.py` (`deleted_at`), migration `exp_0002` | Delete → recoverable | `deleted_at` (landed); currency, `treasury_account_id`, `receipt_attachment_id` still pending, F6 | No expense is ever unrecoverable — verified for the soft-delete half |
| FIN-10 | VAT exemption not structurally snapshotted | F5 — **Done, 2026-12-18** | `billing/models.py:264` | Credit-note leg already correct (confirmed, unchanged); catalog→budget→invoice leg done and tested — `tests/modules/billing/test_vat_exemption_snapshot.py` (4 tests, confirmed 3 to fail against a revert) | New nullable `BudgetItem.vat_exempt_reason` (migration `bud_0006`) | Exemption reason flows end to end for the budget path — verified. The direct-completion (no-budget) path has no VAT-type-snapshot mechanism at all yet (`PatientEarnedEntry` carries only a numeric `vat_rate`) — explicitly scoped out, tracked as a follow-up, not silently left broken |
| FIN-11 | (superseded by STG-01, not deleted) | F3 | — | — | — | — |
| FIN-12 | Dead concepts | F7 | `catalog/tools.py:74`, `budget/service.py`, `PlanDetailView.vue` | Confirm unreachable, then remove | Migration dropping `billing_mode` if decided | No dead UI action remains after F7 |
| FIN-13 | Deletion doesn't reverse | **Done in full, 2026-12-18** — F3 (cases 1–2, 2026-12-17) + F5 (cases 3–4, 2026-12-18, now that the settlement mechanism exists) | `odontogram/service.py:875-894` | §4's four-case table, each exercised — `tests/test_treatment_reversal.py` (10 tests total; the 3 new cases confirmed to fail against a revert of billing's new handler logic) | `reversed` status, `TreatmentReversal` table, `credit_note_settlement_portions` (FIN-06) | Exactly-once per treatment, full audit trail, multi-session items reversed together under one authorized action — verified for all four cases |
| FIN-14 | `vat_rate`/`VatType.rate` as Float | F1 — Done, 2026-12-16; follow-up gap found + closed F2, 2026-12-17 | `billing/models.py`, `catalog/models.py` | Precision regression test at 3+ decimal boundary | Float → `Numeric(5, 3)` on both columns (migrations `cat_0006`, `bil_0007`) | No float-rounding artifact in tax math — verified |
| FIN-15 | Manual lines invisible to receivable | F4 — **Done, 2026-12-17** | `billing/schemas.py:166` (no `treatment_id`) | §2's Step-E example | None (formula-only) | Manual charges counted, never double-counted |
| FIN-16 | Cross-path over-booking under concurrency | F1 — Done, 2026-12-16 | `treatment_plan/events.py`, `treatment_plan/service.py`, `payments/events.py` | Partial-session-then-direct-completion scenario + genuine two-connection test | Shared `PlannedTreatmentItem`/`Treatment` row locks | Total recognized revenue per treatment never exceeds `price_snapshot`, including under real concurrency — verified |
| SIM-01 | Unified Collect Payment workflow | F7 | Not built as of the original audit | Built via F3/F4/F7's combined work | None | One screen: patient, amount, currency, method, auto-routed |
| SIM-02 | Net production vs. gross receivable, miscalibrated | F4 | Is FIN-01 — not independent work | Covered by FIN-01's test | Covered by FIN-01's migration | Covered by FIN-01's criterion |
| SIM-03 | One patient financial summary | F7 | Partially existed server-side pre-program | §2's four-number model rendered as one screen | None | Receivable, credit, reserved, pending all visible, correctly labeled |
| SIM-04 | Guided refund/credit-note settlement | F5 | Is FIN-06 | Covered by FIN-06's test | Covered by FIN-06's migration | Covered by FIN-06's criterion |
| SIM-05 | Automatic treasury posting | F6 | Is FIN-07 | Covered by FIN-07's test | Covered by FIN-07's migration | Covered by FIN-07's criterion |
| SIM-06 | Expense tracker vs. subledger | F1/F6 | Is FIN-09's decision (D3) — resolved: simple tracker, expanded scope | Covered by FIN-09's test | Covered by FIN-09's migration | Covered by FIN-09's criterion |
| SIM-07 | Refund-aware reports/exports | F8 | Is FIN-04/GAP-03, now broadened | Covered by FIN-04's test | None | Covered by FIN-04's criterion |
| SIM-08 | Remove dead complexity | F7 | Is FIN-12 | Covered by FIN-12's test | Covered by FIN-12's migration | Covered by FIN-12's criterion |
| SIM-09 | Protect historical currency/tax | F2/F5 | Is CUR-01/06 + FIN-10 | Covered by those tests | Covered by those migrations | Covered by those criteria |
| GAP-01 | No payment receipt | F5 — Done, 2026-12-18 | `payments/receipt.py` (`PaymentReceiptService`), `GET /payments/{id}/receipt` | `tests/modules/notifications/test_gap01_payment_receipt.py` (3 tests) | None | Receipt references the real payment — PDF built from the live `Payment` row, attached to the `payment.recorded` email, and independently downloadable |
| GAP-02 | Budget acceptance auto-activates its linked plan | — | `treatment_plan`'s own CLAUDE.md "events consumed" table | — | — | Confirmed working-as-designed, not a defect |
| GAP-03 | Export excludes unallocated payments | F8 | `accounting_export/service.py` | Folded into FIN-04's broadened test | None | Covered by FIN-04's criterion |
| GAP-04 | No multi-currency/FX capability | F2 | Restates CUR-01, not independent | Covered by CUR-01's test | Covered by CUR-01's migration | Covered by CUR-01's criterion |
| DIR-01 | No treatment→invoice link | F3 — Done, 2026-12-17 | `InvoiceItem.earned_entry_id` | `tests/test_direct_treatment_invoicing.py` (5 tests) | `pay_0007`, `bil_0009` | Eligible work appears immediately, zero lag — verified |
| DIR-02 | No budget-free plan activation | F3 — verified already working, 2026-12-17, no new code needed | `treatment_plan/service.py`'s `VALID_PLAN_TRANSITIONS` | `test_budget_free_plan_activation_and_staged_session_billing` | None | Activate a plan, no budget, complete a session, bill it — verified directly |
| CUR-01 | No org currency/rate concept | F2 — Done, 2026-12-17 | Exhaustive grep, zero hits | Settings CRUD — 21 tests | New tables (§7), migrations `0021`/`0022` | Org can configure base+secondary+rate — verified |
| CUR-02 | Frontend formatter adoption | F1 — Done, 2026-12-16 | Re-derived candidate list, triaged individually | Each real offender renders via the shared composable | None | No hardcoded currency literal remains on a clinic-currency-facing surface — verified |
| CUR-03 | Symbol positioning | F1/F2 — Done, 2026-12-17 | Babel spacing bug, not a decimals issue | `test_currency.py` rewritten | None | Matches the exact requested format — verified |
| CUR-04 | No payment-currency selection | F4 — **Done, 2026-12-17** | `payments/router.py` previously hardcoded `currency=effective_currency(ctx.clinic)` unconditionally | Collect in secondary currency, verify equivalent — `tests/modules/payments/test_currency_selection.py` (8 tests, confirmed 4 to genuinely fail against a no-conversion revert) | `PaymentCreate.currency` (optional) + `Payment.fx_rate_applied`/`base_currency_equivalent` (migration `pay_0010`) | Correct suggested/equivalent amounts — verified; zero behavior change when `currency` is omitted |
| CUR-05 | No treasury-account currency | F6 | `treasury/models.py:30-45` | Two accounts, two currencies, never summed | New currency column | `balances()` stays per-account-and-currency |
| CUR-06 | Exchange-rate history incomplete/unvalidated | F2 — Done, 2026-12-17 | Prior revision's own schema gap | Reject zero/negative rate, reject equal-currency pair | Schema per §7 — `organization_exchange_rate_history` (migration `0022`, append-only) | Every history row is self-contained — verified |
| CUR-07 | Notification context bypasses the formatter | F4 — **Done, 2026-12-17** | `notifications/handlers.py:591/706/780/854` (`float(budget.total)`) | WhatsApp renders via `format_currency`/`format_currency_amount`, not raw float | None | No unformatted number reaches a patient-facing message |
| CUR-08 | Issued invoice has no currency snapshot of its own | F7 (full currency-presentation adoption) — **Done, 2026-12-17 (foundation landed in F4, ahead of schedule)** | `billing/models.py` (no currency column since `bil_0003_drop_currency.py`); `billing/pdf.py` (`effective_currency(clinic)`, live) | `tests/test_invoice_currency_snapshot.py` (2 tests) | New nullable `Invoice.currency`, snapshotted at issue time — `bil_0010_invoice_currency_snapshot.py` | A fiscal document's legal total is always expressed in the currency it was actually issued in, immutably — **verified** |
| SET-01 | No reserved-advance concept | F4 — **Done, 2026-12-17** | `PaymentAllocation.target_type` only had `budget`/`on_account` | Reserved advance not auto-applied by general FIFO — `tests/modules/billing/test_reserved_advance.py` (4 tests, including the negative cross-budget case) | New nullable `reserved_for_budget_id` FK (migration `pay_0009`) — a single column rather than a separate persisted `is_reserved` flag, since the two would only ever need to agree | Reserved money only applies to its named target — verified: excluded from `available_credit`, released into a plain budget allocation (picked up by the existing FIFO sweep) only when its own named budget is billed, untouched when a different budget is billed |
| SET-02 | No pending/confirmed treasury distinction | F6 | `TreasuryEntry` has no status today | §6's card/bank scenarios | New status column | A patient's payment and the clinic's cleared money are never conflated |
| STG-01 | Integer-quantity staged billing | F3 — the budget-free half verified already working, 2026-12-17; the budget-linked half unchanged, pre-existing, out of scope | `billing/models.py:251`, `billing/service.py:1156` | Same test as DIR-02 above | None beyond §8's design | No fractional quantity anywhere, no overbilling either path |

### Complete financial invariants, self-contained — all 20

1. A treatment is financially recognized exactly once
2. Pricing strategies apply exactly once
3. Historical prices/VAT/currency remain immutable
4. Tax-exclusive revenue is never confused with tax-inclusive patient debt
5. Refunds cannot exceed eligible original payments
6. Refunds are reflected consistently in every relevant balance
7. Money allocated to an invoice cannot simultaneously remain available as spendable patient credit
8. Credit notes cannot create duplicate settlement value
9. Invoices cannot exceed eligible billable amounts
10. Financial documents preserve historical currency and tax information
11. Treasury movements cannot be duplicated
12. Reports and exports reconcile with source transactions
13. Financial operations respect organization and clinic isolation
14. Financial corrections remain auditable
15. Historical issued documents cannot be silently modified
16. A fiscal document's legal total is always expressed in the organization's base currency, immutably
17. A payment's base-currency equivalent is frozen at the moment it's recorded — a later exchange-rate change never changes it
18. Balances across different currencies are never summed without conversion
19. A direct treatment and a plan-linked treatment recognize revenue through the same mechanism, exactly once, regardless of activation path
20. A treatment's total recognized revenue, summed across every earned entry referencing it by any key, never exceeds its `price_snapshot` — enforced by a shared, consistently-ordered row-lock chokepoint (Treatment then PlannedTreatmentItem) serializing every writer, closing FIN-16 — verified, F1, 2026-12-16

### Cross-cutting requirements, every phase

- **Tenant isolation**: `clinic_id`/`organization_id` filtering on every new query and write, following this codebase's existing standing convention — re-verified per phase via a dedicated cross-tenant test, never re-architected.
- **Permissions**: every new action gated by an existing permission or a narrowly-added one, following the existing relative-permission convention (`organizations.financial_settings.write`, etc.) — no new role invented.
- **Concurrency**: every new write path above uses either a shared, consistently-ordered row-lock chokepoint (§1's implemented FIN-16 fix), the advisory-lock pattern where no pre-existing row lock fits (§7's base-currency protection), or an existing row-lock/idempotency-key idiom already proven elsewhere in this codebase — nothing invented from scratch, nothing asserted safe without the specific mechanism named.
- **Idempotency**: every write path that could plausibly retry (payment collection, treasury posting, credit-note settlement execution) has an explicit idempotency key or unique constraint named in its own section above.
- **Transaction rollback**: every multi-step action in §2–§11 is one transaction; no step commits independently of its siblings — a failure anywhere rolls back everything in that action.
- **Historical reconciliation**: the read-only dry-run (prior revision's §8, unchanged) remains strictly read-only; any correction is a separate, explicitly-authorized compensating entry per category, never automatic.

## 14. Implementation progress (updated as each phase lands)

> The full session-by-session F1/F2/F3 implementation log (per-item evidence, test counts,
> full-regression results) is preserved exactly as recovered from the external source. It is
> reproduced in this document's git history and in root `CLAUDE.md`'s own "Financial
> architecture program" section, which carries the authoritative, continuously-updated
> session log going forward. This document's own §16 below records only what changed
> between the recovered text and the state confirmed in this reconciliation pass — it does
> not duplicate the full F1/F2/F3 narrative a second time.

## 15. Genuinely unresolved technical blockers

- Two pre-existing, unrelated test failures found during F1's full-suite sign-off run (2026-12-16) — neither caused by this program, neither fixed by it: the WhatsApp concurrent-load-test DB recovery-mode crash (root-caused to a sandbox resource ceiling, not an application defect — see root `CLAUDE.md`'s Environment Finding A) and the `EmailService` singleton test-pollution issue (closed under the separate Communications Repair Program — see root `CLAUDE.md`'s Environment Finding B).
- Two further environment findings from the F2 settings-page frontend work (2026-12-17): the frontend dev container memory failure and the frontend API-proxy/login 404 — both root-caused and closed under root `CLAUDE.md`'s Environment Findings C/D.
- "Full clinical-module acceptance", the other half of the standing SC-1/SC-3 sequencing gate, remains outside this document's scope, unchanged across every revision.
- No historical backfill of any amount is proposed anywhere in this document. Every fix is forward-only; §8's dry-run (prior revision, unchanged) is read-only.
- **D1–D10**, referenced by F0 but not defined anywhere in the recovered text — see §11's D7 note. If the original decisions are located, they should be appended here rather than re-derived.

## 16. Reconciliation addendum — recovered text vs. confirmed repo state, 2026-12-17

This section is new in this pass. It exists because the recovered document's own `§14`
"Implementation progress" narrative predates several items this same program has since
completed in the live repository, within the same day. Rather than silently overwrite that
narrative's claims or leave contradictory status lines standing, every discrepancy found is
listed here with its real evidence:

| Item | Recovered text said | Confirmed repo state (this pass) |
|---|---|---|
| Exchange-rate-history table name | `OrahJ91ZuNL8Y2px8iYciYeHN8sfSh5eXH8` (corrupted, both in §7 and CUR-06's row) | `organization_exchange_rate_history` — confirmed directly in `backend/alembic/versions/0022_organization_financial_settings.py`. Corrected throughout. |
| FIN-13 (§4, §13) | "Not started" (F3 explicitly marked incomplete because of it) | Cases 1–2 done: `odo_0003_treatment_reversals.py`, `pay_0008_earned_entry_reversal.py`, `TreatmentReversal` model, `tests/test_treatment_reversal.py` (8 tests, generalized across direct and staged/multi-session treatments). Committed (`84bedef1`) and pushed. F3 is now complete. |
| CUR-08 (§13) | "Not yet fixed, tracked for F7" | Done: `Invoice.currency` (nullable, snapshotted at issue time) added via `bil_0010_invoice_currency_snapshot.py`; `workflow.py`/`pdf.py` updated; `tests/test_invoice_currency_snapshot.py` (2 tests). Committed (`3f0dacc0`) and pushed. |
| FIN-01 (§2, §13) | Formula designed, not yet implemented in `LedgerService.get_patient_ledger` | Done: `total_earned_gross` (tax-inclusive, zeroed when taxation is disabled) now drives `patient_credit`/`clinic_receivable`. `billing/service.py`'s new `PatientReceivableService.get_patient_receivable` implements the full four-number formula. Tests in `tests/modules/payments/test_payment_create.py` and `tests/test_patient_receivable.py`. Committed (`820f7a35`, `20a9584c`) and pushed. |
| FIN-05 (§13) | Manual-invoice double-booking, not yet fixed | Done: `available_credit` nets out `InvoicePayment` amounts already linked from on-account allocations. `tests/test_patient_receivable.py::test_manual_invoice_payment_does_not_double_book_as_available_credit`. Committed (`055ef710`) and pushed. |
| FIN-03 (§13) | Refund-netting gap in bulk budget/patient summaries | Done: `_refund_adjusted_allocation_total` helper, `summaries_by_budgets`/`summaries_by_patients` rewritten. `tests/test_refund_aware_summaries.py` (2 tests). Committed (`4c50ffe2`) and pushed. |
| CUR-07 (§13) | WhatsApp notification params unformatted | Done: `format_currency_amount` added (`core/utils/currency.py`); `KapsoAdapter._formatted_template_context` formats every known money parameter before `build_named_components`. `tests/modules/whatsapp_kapso/test_adapter.py` (2 new tests). Committed (`2d76d175`) and pushed. |
| D7 rounding tolerance (§11) | Referenced but never defined (D1–D10 not carried in the recovered text) | Implemented this pass as the documented engineering default (`core/utils/currency.minor_unit`, one minor currency unit of the base currency, checked against the aggregate across every checkout portion, not per-portion) — `payments.workflow.record_mixed_currency_checkout` + its tests. |
| SET-01 | Scoped, not yet built | Done this pass — see this document's own §13 row and `payments`/`billing` CHANGELOG.md for full evidence. |
| CUR-04, §11 mixed-currency checkout | Scoped, not yet built | Done this pass — `record_payment`'s new `currency` field, `POST /payments/checkout`. A real latent bug found and fixed as a byproduct: `LedgerService.get_patient_ledger`'s `total_paid` summed `Payment.amount` directly, which this feature would have silently corrupted for any clinic mixing currencies — fixed to sum `base_currency_equivalent`. A dozen-odd report aggregates were **not** converted — explicitly scoped out and documented as a known limitation (`payments/CHANGELOG.md`), not silently left broken. |
| F5 full closure (FIN-06, FIN-13 cases 3–4, FIN-10, GAP-01), 2026-12-18 | GAP-01 listed as the only remaining F5 item | Done: `billing/settlement.py` (`CreditNoteSettlementPortion`, `create_settlement`, `build_reversal_settlement_portions`) closes FIN-06 and FIN-13's remaining two cases together — a reversed treatment on an issued/partially-paid invoice now auto-splits into a reduction (unpaid share) plus a credit/refund (paid share, FIFO-allocated across the invoice's linked payments, per the caller's `settlement_preference`). `BudgetItem.vat_exempt_reason` (migration `bud_0006`) closes FIN-10 for the budget-linked path; the direct/no-budget completion path is explicitly scoped out (no VAT-exemption field exists on `PatientEarnedEntry`). GAP-01 closed via `payments/receipt.py` (`PaymentReceiptService`, WeasyPrint HTML) + `GET /payments/{id}/receipt` + `notifications`' `on_payment_recorded` attaching the PDF to the payment-recorded email (new `payments` entry in that module's `manifest.depends`, same "heavy subscriber reads the publisher's model directly" shape as prescriptions/staff_tasks/lab_orders). Tests: `test_credit_note_settlement.py` (7), `test_treatment_reversal.py` (10, replacing the obsolete issued-invoice rejection test), `test_vat_exemption_snapshot.py` (4), `test_gap01_payment_receipt.py` (3). Full `tests/modules/notifications tests/modules/payments tests/test_manifest_validator.py` regression: 182 passed. **F5 is now complete in full.** |
| §11 mixed-currency checkout tolerance, corrected 2026-12-18 (GitHub audit #2–#4, DF-01/02/03) | "not each portion individually" (line above) — only the aggregate was ever meant to carry D7's tolerance | A static review of the live repo (independent of this document, filed as GitHub issues against commit `9b77f791`) found this was actually a defect, not a deliberate design choice: `record_mixed_currency_checkout` never enforced *any* per-portion bound, so an arbitrarily large excess on one portion and an equally large shortfall on another could cancel out in the aggregate check and pass with zero complaint, misattributing money between the two payments. Fixed by also bounding each portion to D7's own tolerance against its own `base_currency_equivalent`, **alongside** (not instead of) the aggregate check — closes GitHub #2/#3/#4 (DF-01 reallocation currency, DF-02 offsetting portions, DF-03 test boundary coverage). See `payments/CHANGELOG.md` and `payments/CLAUDE.md`'s own gotcha for full evidence. The sentence this corrects, two paragraphs up, is left as originally recovered — not rewritten in place — per this section's own standing convention of appending corrections rather than silently editing history.

No other claim in the recovered text was found to be incorrect during this pass's spot
checks (migration file existence across `payments`/`billing`/`catalog`/`budget`/`expenses`/
`treasury`/core `alembic/versions`, the `0021`–`0025` core migrations, the FIN-16 lock-order
code in `treatment_plan/service.py`, and `PaymentAllocation.target_type`'s current two-value
shape for SET-01). Everything not listed in the table above is carried forward as recovered,
on the strength of those checks — not re-audited line by line given the size of the
document, per the standing "we do not need to retest" instruction for already-settled work.
