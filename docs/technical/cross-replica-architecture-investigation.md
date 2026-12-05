# Cross-replica architecture: investigation + implementation roadmap

**Status: investigation and roadmap only. Nothing in this document has been implemented. No code changes land until this is explicitly authorized, point by point if needed.**

## Mandate

Dentisflow must be architecturally ready for multiple backend replicas from
day one. The initial production deployment may run one replica, scaling to
two, three, or more as demand and infrastructure capacity require — but
correctness must never depend on staying at one. In particular: **immediate
permission revocation, role changes, and membership removal must hold
correctly under multiple replicas, now, regardless of how many replicas the
initial deployment actually runs.** Scheduled jobs, background workers, and
tenant isolation must hold too. Existing correctly-implemented guards
(the row-claim locking pattern already used throughout the scheduler) must
be preserved, not rewritten. The target architecture should be the one
authoritative, secure, scalable design — not a patch — and should not
introduce infrastructure the system doesn't already depend on unless the
investigation concludes nothing simpler closes the gap.

## Method

Every piece of process-local or in-memory state in `backend/app/` was
enumerated directly (not assumed, not carried over from the earlier
reconciliation pass) via a grep sweep for module-level mutable caches,
`@lru_cache` usages, and known singleton registries, then each one traced
to how it's populated, invalidated, and read.

## Inventory: already correctly replica-safe (no action needed)

These were checked specifically because "investigate everything" means
confirming the safe things are actually safe, not just the ones already
suspected broken.

1. **JWT access-token verification** (`core/auth/dependencies.py:get_current_user`).
   Stateless signature check, then a live `SELECT` against `users` on every
   single request — `token_version` is compared against the row's current
   value, not a cached one. A revoked token is rejected on the very next
   request regardless of which replica serves it, because there is no
   cache in the path at all.
2. **Refresh tokens** (`auth_refresh_tokens` table, `RefreshToken` model).
   DB-backed, not in-memory. Rotation/reuse-detection state lives in the
   same table every replica reads and writes.
3. **Scheduled-job row-claiming.** Every job that processes a batch of rows
   uses `SELECT ... FOR UPDATE SKIP LOCKED` (+ `.execution_options(populate_existing=True)`
   where the row is then read) — a Postgres-level lock, correct by
   construction regardless of how many replicas are polling at once:
   `budget.expire_budgets`, `budget.send_budget_reminders`,
   `notifications.dispatch_outbox`, `notifications.recover_stuck_sending`,
   `patient_timeline.process_outbox`, `calendar_sync.dispatch_pending`,
   `integrations.gateway.dispatch_outbox`. The copilot digest job uses a
   different but equally correct primitive — an atomic claim via a DB
   unique constraint (`_claim_digest_session`, `copilot/tasks.py:95`),
   where a concurrent claim attempt raises `IntegrityError` instead of
   racing a read-then-write check. **None of this needs to change.** This
   is the existing correctly-implemented pattern the mandate says to
   preserve, and the investigation below extends the same principle
   (authority lives in Postgres, not in a process) to the two places that
   don't yet follow it.
4. **`ClinicBudgetGuard.check()`** (copilot token-budget enforcement) — takes
   `SELECT ... FOR UPDATE` on the clinic's settings row before comparing
   counters. Same pattern, same correctness, already replica-safe.
5. **Module/tool/channel registries** (`module_registry`, `tool_registry`,
   `channel_registry`). Process-local, populated once at boot from the
   `installed_modules` DB table plus filesystem discovery. Confirmed this
   is **already, deliberately, a restart-bound operation** — installing or
   uninstalling a module writes `frontend/modules.json` specifically "so
   the Nuxt host picks up [the change] on next build"
   (`core/plugins/processor.py:82`), and the backend's own pending-operations
   processor applies queued install/uninstall work at boot
   (`app/main.py`'s startup sequence). A replica that's already running
   will not see a module installed after it started, until it restarts —
   and that's correct today, not a bug: module install/uninstall is an
   infrequent, deploy-adjacent admin action, not a per-request
   authorization decision. **Out of scope for this investigation** — it
   doesn't belong in the same bucket as permission/role/membership changes,
   which must be instant.
6. **The small `@lru_cache` usages** (`core/plugins/alembic_paths.py`,
   `modules/sistema_ts/services/crypto.py`, `modules/media/storage/__init__.py`,
   `modules/notifications/channels/vapid.py`) — each caches deployment-level,
   effectively-static inputs (filesystem branch-path discovery, a parsed
   certificate/key, a storage backend client, VAPID keys from env vars).
   None of these change during normal runtime without a redeploy. Reviewed
   individually; none is a correctness gap.

## Inventory: real gaps found

### 1. `_RoleSetCache` (`core/auth/rbac.py`) — the primary gap, must fix

```python
class _RoleSetCache:
    """Per-process, TTL-less cache keyed by (clinic_id, role_name)."""
    def invalidate(self) -> None:
        self._cache.clear()
```

This is worse than "eventually stale" — it has **no TTL at all**. Once a
`(clinic_id, role_name)` entry is populated on a given replica, it never
expires on its own. `invalidate_rbac_cache()` clears the *whole local
cache*, but it only runs on whichever replica's process actually handled
the write (a role/permission/override mutation, or Batch 8's
`require_org_permission` siblings). Every *other* replica keeps serving
the pre-change grant set **indefinitely** — not for a bounded window, but
until that replica happens to independently process some other mutation
that triggers its own `invalidate()`, or restarts. This is exactly what the
mandate names: a revoked permission, a changed role, a removed membership
would not reliably take effect on a request a load balancer routes to a
different replica than the one that made the change.

### 2. `_role_perms_cache` (`core/auth/permissions.py`) — same bug, secondary path

```python
_role_perms_cache: dict[str, list[str]] = {}
```

Same shape of bug (process-local, cleared only in-process via
`invalidate_role_permissions_cache()`), on the **legacy static-map path**
(`RBAC_FROM_DB=False`, or any direct caller of `get_role_permissions`).
Lower priority than #1 since `RBAC_FROM_DB=True` is now the default and
the primary runtime path doesn't touch this — but the flag is still fully
supported both ways, and the same architectural fix should cover both
caches rather than fixing one and leaving a known-identical bug in the
other.

### 3. In-memory rate limiter (`slowapi`, `core/auth/router.py:97`)

```python
limiter = Limiter(key_func=get_remote_address, enabled=_limiter_enabled)
```

No `storage_uri` is passed, so `slowapi` defaults to in-process
`MemoryStorage`. `LOGIN_RATE_LIMIT` (5/minute) and `REGISTER_RATE_LIMIT`
(3/hour) are each tracked per-replica independently — with N replicas
behind a load balancer, an attacker gets effectively N× the intended
budget, since each replica's counter starts fresh and never sees the
others' hits. This is security-adjacent (brute-force throttling), not an
authorization-correctness bug like #1/#2, but it's squarely the kind of
"distributed concurrency, shared application state" gap the mandate asks
to find. Flagged, not yet assessed for fix priority relative to #1/#2 —
see recommendation below.

### 4. Scheduler redundancy (not a correctness bug — flagged for completeness)

`core/scheduler.py:init_scheduler()` starts a full `AsyncIOScheduler` on
*every* replica unconditionally, with no leader election. With N replicas,
N independent schedulers fire the same job on the same interval
simultaneously. Because every job already uses the row-claim pattern
(§ "already correctly replica-safe" above), this does **not** cause
double-processing or any correctness problem — it causes N× redundant
`SELECT ... FOR UPDATE SKIP LOCKED` polling queries per tick, all but one
of which find nothing to claim. This is inefficiency, not a bug, and the
mandate's explicit correctness list (permission revocation, role changes,
membership removal, concurrent operations, tenant isolation) doesn't name
it. Documented here so it isn't silently missed, not recommended for this
pass.

## Proposed architecture for the two real gaps (#1 and #2)

Three options were considered. The mandate's own constraint — "one
authoritative, secure, scalable architecture... without introducing
unnecessary infrastructure dependencies" — does most of the deciding work
here.

**Option A — Redis-backed cache or pub/sub.** The conventional answer to
this class of problem. Rejected as the primary recommendation: it adds a
new infrastructure dependency (Redis) the system does not otherwise need,
specifically to solve a problem that Postgres — already the system's one
hard dependency — can solve natively (Option B) or that can be eliminated
outright (Option C). Not ruled out forever: if a future load-testing pass
finds Option C measurably too slow, Redis is the fallback, but it
shouldn't be reached for first.

**Option B — Postgres `LISTEN`/`NOTIFY` for cache invalidation.** Keep the
in-process caches for their performance benefit, but have every replica
hold a long-lived `LISTEN rbac_invalidate` connection; any role/permission/
override/membership mutation issues `NOTIFY rbac_invalidate` in the same
transaction, and every replica (including the writer) clears its local
cache on receipt — sub-second propagation, zero new infrastructure, since
Postgres is already a hard dependency. Real cost: a dedicated
always-open connection per replica outside the normal pool, and the
operational complexity of a reconnect/backoff loop if that connection
drops (a `LISTEN` connection that silently dies would silently reintroduce
the exact bug this is meant to fix).

**Option C — Remove the process-local cache entirely; always resolve from
the DB.** `resolve_granted_permissions`'s cache-miss path already costs at
most 2–3 indexed queries (`_load_role`, `_role_granted_permissions`,
optionally `_apply_clinic_overrides`) — cheap on Postgres, and this is the
exact cost every cold cache entry already pays today. If `require_permission`
resolves once per request (not once per internal permission-matching call
within a request), removing the cache means every request pays those 2–3
extra indexed lookups instead of amortizing them after the first. No new
infrastructure, no distributed-invalidation logic to get wrong, no
TTL/staleness window to reason about at all — the DB row is simply always
the answer. This is the simplest option and the one most directly aligned
with "one authoritative source," since it removes the second source of
truth instead of trying to keep two in sync.

**Recommendation: Option C first, Option B as the documented fallback.**
Removing the cache is the smallest, lowest-risk change that fully closes
the gap, introduces zero new moving parts, and matches this project's own
stated engineering posture (no over-engineering, no tech debt, don't solve
a problem you don't have yet). It should be tried and load-tested before
reaching for Option B's added operational complexity. If a real
performance regression shows up under production-representative load,
Option B is the next step — not Option A.

**For the rate limiter (#3):** the same reasoning argues against adding
Redis solely for this. A Postgres-backed limiter (a small table keyed on
`(ip, window_start)`, upserted with the same row-locking discipline already
used everywhere else in this codebase) avoids new infrastructure at the
cost of a small amount of custom code `slowapi`'s built-in backends don't
provide out of the box. Flagged as a decision for whoever authorizes
implementation: accept the custom table, or decide the brute-force-budget
weakening is acceptable at the currently-planned replica count and defer
it. Either way, not blocking on the primary RBAC-cache fix.

## Verification plan (to run once implementation is authorized)

All of the following require actually running ≥2 backend replicas against
one shared Postgres — the existing single-process test suite cannot catch
this class of bug by construction, which is exactly how it was invisible
until now.

1. **Immediate permission revocation.** Two app instances (e.g.
   `docker compose up --scale backend=2` behind a shared DB, or two
   `uvicorn` processes bound to different ports in a test harness). Grant
   a role a permission, confirm instance A serves it; revoke it through
   instance B; confirm instance A denies it on the *very next* request —
   not eventually, not after a TTL window.
2. **Role changes / membership removal**, same two-instance shape: change
   a user's role via one instance, confirm the other instance's next
   request reflects the new role; remove a `ClinicMembership` via one
   instance, confirm the other instance's next request 403s.
3. **Concurrent operations**: two near-simultaneous writes to the same
   role's permission set from two different instances — confirm no lost
   update and no instance left holding a cache entry that predates either
   write.
4. **Tenant isolation**, re-run under the two-instance topology
   specifically — the existing `test_tenant_scope_convention.py` structural
   guard and the RBAC adversarial tests (`test_rbac_privilege_escalation.py`,
   `test_admin_lockout_concurrency.py`, `test_organization_scoped_rbac.py`)
   should all be re-run against the multi-instance topology, not just the
   single-process suite, since the whole point is that single-process
   tests cannot see this class of bug.
5. **Scheduler correctness under multi-replica** (sanity check, not
   expected to find anything new per the inventory above): confirm no
   double-send/double-expire/double-claim occurs when the same job fires
   from two replicas at once — this should already pass given the
   row-claim pattern, and running it is the actual proof rather than an
   assumption.

## Explicit non-goals of this document

- No code has been written or changed. This is the investigation and the
  recommendation only.
- Module/tool/channel registry staleness across replicas is reviewed and
  found to be correct-by-design (restart-bound, matching the existing
  module-install deploy flow) — not something this roadmap proposes
  changing.
- Scheduler redundancy (§4 above) is documented, not scheduled for fixing
  in this pass, since it's an efficiency question the mandate didn't name.
- The actual replica count for production is explicitly left open per the
  mandate — this document does not recommend a number; it makes the
  architecture correct at any number.

## References

- `backend/app/core/auth/rbac.py` — `_RoleSetCache`, the primary gap.
- `backend/app/core/auth/permissions.py` — `_role_perms_cache`, the
  secondary/legacy-path instance of the same gap.
- `backend/app/core/auth/router.py:97` — the in-memory rate limiter.
- `backend/app/core/scheduler.py` — confirmed-safe-but-redundant scheduler
  startup.
- `docs/technical/DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` §K —
  where this item (E3) was originally raised as an infrastructure
  decision blocker.
