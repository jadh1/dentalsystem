<!--
Engineering standard: root CLAUDE.md § "Engineering standard (GitHub #204)".
Fill in the evidence block below with actual results — do not invent
commands, test counts, or reviewer approval. Delete sections that are
genuinely not applicable and say why.
-->

## Issue and business rule

<!-- Which GitHub issue, and which business rule or requirement this protects. -->

## Evidence block

```
Base SHA / candidate SHA / integrated SHA:
Root cause and prior coverage gap:
Pre-fix reproduction and failing assertion:
New regression tests and independent expected values:
Commands, CI links:
Passed / failed / skipped / blocked:
Remaining risk, follow-up owner:
Decision: implemented / verification pending / verified
```

## Risk-based checklist

Check the rows that apply to this change; for each, confirm the matching minimum evidence above.

- [ ] Money, discounts, currency, or taxes — exact decimal examples, refunds/reversals, agreement across UI/ledger/reports/export, re-read after `expire_all()`.
- [ ] Clinical records or treatment plans — patient identity, allowed transitions, partial completion, reversal, immutable history.
- [ ] Scheduling or integrations — clinic-local dates, conflicts, retries, duplicate/out-of-order delivery.
- [ ] Roles, tenancy, or patient data — same-clinic-wrong-patient, other-clinic, other-organization, revoked-permission cases.
- [ ] Transactions or background jobs — duplicate request, independent transactions, commit/rollback, exactly-once effects.
- [ ] None of the above applies — explain why:

## Independent review

- [ ] An independent reviewer inspected the diff and provided at least one additional counterexample or boundary check (required for high-risk changes). Claude Code must not claim its own patch is independently approved.
