# Known application defects found during the QA-infrastructure completion program

This file tracks application-level defects discovered incidentally while building out CI/QA
infrastructure (repository repairs, P05–P10). Per that program's own restriction ("do not repair
application business logic during this phase"), each entry is recorded with reproduction
evidence here, not fixed in place — remediation is a separate, deferred program. The one
exception below was later authorized and fixed directly (a type-only correction, zero runtime
behavior change) once this program's own blocking `frontend-typecheck` CI job made leaving it
unfixed impossible to reconcile with "permanently resolve every CI failure."

## `frontend/app/composables/useCurrency.ts:61` — FIXED

**Status update:** fixed directly (not left as a recorded-only defect) once blocking
`frontend-typecheck` CI needed a real green result, not just documentation. The fix is the exact
one-liner this entry already proposed below (`?? 2`, matching the function's own existing
catch-all `catch` fallback) — a type-level correction only; `Intl.NumberFormat(...)
.resolvedOptions().maximumFractionDigits` is never actually `undefined` for `style: 'currency'`
in any real JS engine, so this changes zero runtime behavior, only satisfies the type checker.
Original finding preserved below for the record.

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
