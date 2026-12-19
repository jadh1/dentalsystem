# Known application defects found during the QA-infrastructure completion program

This file tracks application-level defects discovered incidentally while building out CI/QA
infrastructure (repository repairs, P05–P10). Per that program's own restriction ("do not repair
application business logic during this phase"), each entry is recorded with reproduction
evidence here, not fixed in place — remediation is a separate, deferred program.

## `frontend/app/composables/useCurrency.ts:61`

`decimals()` declares return type `number`, but
`Intl.NumberFormat(...).resolvedOptions().maximumFractionDigits` is typed `number | undefined` by
TypeScript's own `lib.es5.d.ts` (`Intl.ResolvedNumberFormatOptions.maximumFractionDigits` is
declared as an optional field). This is a genuine `TS2322` type mismatch, confirmed by an isolated
`tsc --strict` reproduction (2026-12-19):

```typescript
function decimals(): number {
  return new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' })
    .resolvedOptions().maximumFractionDigits
}
```

```
error TS2322: Type 'number | undefined' is not assignable to type 'number'.
  Type 'undefined' is not assignable to type 'number'.
```

Not caught by this repo's current `vue-tsc --noEmit`/`npm run typecheck:layers` invocations —
confirmed to be a tooling gap (vue-tsc's program graph doesn't appear to pull in this
auto-imported composable file the way a full Nuxt build would), not evidence the defect is fake.

**Likely fix, once authorized:** `?? 2` on the return, matching the function's own existing
catch-all fallback in its `catch` branch three lines below.
