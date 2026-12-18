# Semgrep baseline finding — investigated: `treatment_plan/service.py` raw-SQL `ORDER BY`

**Verdict: not a vulnerability.** Confirmed by reading the actual code paths, not assumed.

## The finding

Semgrep rule `python.sqlalchemy.security.audit.avoid-sqlalchemy-text` flagged
`backend/app/modules/treatment_plan/service.py:1673` and `:1682`:

```python
sa_text(f"SELECT COUNT(*) AS total FROM ({base_sql}) sub"),            # line 1673
...
sa_text(f"{base_sql} ORDER BY {order_by} LIMIT :limit OFFSET :offset"),  # line 1682
```

The rule's generic concern: `text()` bypasses SQLAlchemy's normal escaping, so any
caller-controlled string reaching it is a SQL-injection risk. `order_by` is f-string-interpolated
directly into the query, which is exactly the shape the rule looks for.

## Trace: where does `order_by` actually come from?

`TreatmentPlanService.list_pipeline` (`service.py:1521-1569`) takes a `tab: str` parameter and
assigns `order_by` via a closed `if/elif/else` chain — five branches, each setting `order_by` to
one of five **hardcoded literal strings** written by the developer:

```python
if tab == "por_presupuestar":
    order_by = "COALESCE(p.confirmed_at, p.created_at) DESC"
elif tab == "esperando_paciente":
    order_by = "COALESCE(p.confirmed_at, p.created_at) ASC"
elif tab == "sin_cita":
    order_by = "p.updated_at DESC"
elif tab == "sin_proxima_cita":
    order_by = "appt.last_past_at DESC NULLS LAST"
elif tab == "cerrados":
    order_by = "p.closed_at DESC"
else:
    raise ValueError(f"Unknown pipeline tab '{tab}'")
```

`order_by` is **never** built from `tab`'s own characters (no concatenation, no lookup table
keyed by arbitrary input) — it is one of five fixed strings, selected by equality comparison.
There is no code path by which request input changes what ends up inside the f-string.

## Is `tab` itself reachable with an arbitrary value before this code runs?

Checked the caller, `backend/app/modules/treatment_plan/router.py:60-81`:

```python
PIPELINE_TABS = { ... }  # line 47, the same 5 values

async def list_pipeline(
    ...,
    tab: str = Query(..., description="One of: " + ", ".join(sorted(PIPELINE_TABS))),
    ...
):
    if tab not in PIPELINE_TABS:
        raise HTTPException(status_code=400, detail=f"Unknown tab '{tab}'")
    rows, total = await TreatmentPlanService.list_pipeline(db, clinic_id=..., tab=tab, ...)
```

Two independent layers both constrain `tab` to the same 5-value set before `order_by` is ever
assigned: the router rejects anything outside `PIPELINE_TABS` with a 400, and the service's own
`else: raise ValueError` is a second, redundant check if it were ever called directly. An attacker
controls `tab`'s *text*, but that text only ever reaches an `==` comparison against 5 literals —
it never becomes part of the SQL string itself.

## Conclusion

Reproducing an injection here would require either bypassing the router's allowlist check (not
possible — it runs first, unconditionally) or finding a code path that assigns `order_by` from
`tab` directly rather than through the five-branch literal selection (none exists — checked every
assignment to `order_by` in the file via `grep -n "order_by" service.py`, all five are on lines
1546-1567, all are literals). **Closing this finding as a false positive** — the rule is doing its
job (flagging `text()` usage for audit), the actual code just happens to already gate the
interpolated value through two allowlists before the pattern the rule matches on.

No code was changed as part of this investigation — nothing needed fixing.

**Minor, unrelated, non-security observation**: `tab` is typed `str` rather than a `Literal`/enum
at the router signature level, so FastAPI's own request validation doesn't reject a bad value
before the handler body runs — the explicit `if tab not in PIPELINE_TABS` check carries that
weight instead. Tightening the type would move the rejection one layer earlier and let OpenAPI
document the exact enum, but this is a code-quality observation, not a defect — the current
handler-level check is correct and already runs before any query is built.
