# 0049 — Entitlement/licensing foundation (Phase 4 Batch 9)

- Status: superseded by 0050 — moot, there is no license model left to gate entitlements on
- Date: 2026-12-03
- Deciders: (pending)
- Tags: licensing, entitlements, organizations

## ⚠️ This design does not resolve, and must not be read as resolving, E8

`EXISTING_SYSTEM_READINESS_REPORT.md` (§E8) flags an **unresolved legal
question**: whether Dentisflow's BSL 1.1 license, and each integrated
third-party provider's terms of service (Resend, SES, Brevo, Twilio,
Kapso), actually permit the intended white-label SaaS resale model —
verbatim: "a potential commercial launch blocker for the stated
SaaS/white-label business model... do not schedule a commercial
SaaS/white-label launch against an assumption." That is a legal-review
question, not a code question, and nothing below changes that. This ADR
designs the *technical scaffolding* an entitlement system would need **if**
E8 clears — it is explicitly not a go-ahead to build toward a commercial
launch, and `Entitlement` rows described here must not gate any real
feature until E8 is actually closed.

## Context

Phase 4 Batch 9's own design sketch
(`docs/technical/BASE_SYSTEM_PHASE2_FOUNDATION.md` §9) proposes an
`Entitlement` concept: organization-scoped, naming an enabled module or
feature flag and its state (trial/active/expired), sitting *beside* —
never replacing — the existing per-module `installable`/`auto_install`
manifest mechanism (`app/core/plugins/base.py`,
`app/core/plugins/manifest.py`). The sketch is explicit that this is
"deliberately NOT a commercial-feature build (no dashboard, no purchasing,
no payment processing)."

No entitlement/license/feature-flag code exists anywhere in the backend
today (confirmed by grep) — this is a greenfield design, not an extension
of something partially built.

## Decision (proposed, pending authorization)

### 1. Schema

```python
class Entitlement(Base, TimestampMixin):
    __tablename__ = "entitlements"
    __table_args__ = (
        UniqueConstraint("organization_id", "module_name", name="uq_entitlements_org_module"),
    )
    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    module_name: Mapped[str] = mapped_column(String(100))  # matches manifest["name"]
    state: Mapped[str] = mapped_column(String(20))  # trial | active | expired | revoked
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
```

One row per `(organization, module)`. No per-clinic entitlements — a
module is active for every clinic in an organization or none, consistent
with "sits beside, not replacing" the existing global `installable` gate:
`installable`/`auto_install` still controls whether a module *can* mount
at all process-wide; `Entitlement` would additionally gate whether an
*already-installed* module's features are live for a given organization.

**Packages (Core/Pro), as a resolution rule in code, not a new table.**
A package name is never written to `entitlements.module_name` directly —
`module_name` always names a real module, matching `manifest["name"]`, so
every row stays joinable against the module registry with no special
case. Packages are a static map in code instead, the same
`get_role_permissions`-style "merge a declared bundle at lookup time"
shape this codebase already uses for permissions:

```python
PACKAGE_MODULES: Final[dict[str, list[str]]] = {
    "core": ["patients", "agenda", "billing", ...],   # ships with every org
    "pro": ["copilot", "whatsapp_kapso", "imaging_ai", ...],  # Pro-only modules
}
```

Granting an organization the `pro` package means writing one
`Entitlement` row per module `PACKAGE_MODULES["pro"]` lists, state
`"active"` (or `"trial"`) — an ordinary bulk insert against the existing
schema, not a new concept the schema needs to represent. This keeps
`entitlements` itself trivially simple (one module, one state, one
expiry) while still letting "sell the Pro package" mean something
concrete; the alternative (a `packages` table + a
`package_entitlements` join) would be two more tables to get the exact
same effective behavior, for a mapping that changes by product decision
far more often than it would be worth a migration.

### 2. Enforcement point

A single new dependency, `require_entitlement(module_name)`, checked
alongside (never instead of) `require_permission` on entitlement-gated
endpoints — same additive-dependency pattern FastAPI already uses
throughout this codebase, not a new enforcement mechanism. Absence of an
`Entitlement` row for an organization defaults to "active" (fail-open) for
every module that predates this ADR, so shipping this schema is itself a
zero-behavior-change migration — gating only applies to a module an
operator explicitly marks entitlement-checked going forward.

### 3. What this ADR explicitly does not include

No dashboard, no purchasing/checkout flow, no payment processor
integration, no pricing model, no usage metering. Per the original design
sketch's own exclusion, repeated here deliberately so a future
implementer doesn't quietly expand scope.

## Consequences

**Good:** minimal, additive, reuses the existing module-manifest concept
instead of duplicating it; fail-open default means zero risk to any
currently-installed module until an operator opts a module in.

**Bad:** an `Entitlement` row with no enforcement point wired up yet is
dead weight — this ADR is schema-only until a real gated feature needs it,
and should not be implemented speculatively ahead of that need (per
CLAUDE.md's "no over-engineering" posture) **or** ahead of E8 clearing.

## Alternatives considered

**Per-clinic entitlements** instead of per-organization — rejected: the
design sketch is explicit this is organization-scoped (billing/licensing
is a commercial-tenant concept, and `Organization` is already the
"authoritative commercial and administrative tenant" per its own
docstring); a clinic-level grain would need re-deriving from
`Clinic.organization_id` on every check for no stated benefit.

**Extending `manifest.installable`** to carry per-organization state
directly — rejected: manifests are process-global/static (loaded at
import time, shared across every organization in the deployment); organization-
scoped state cannot live there without turning the manifest system itself
into a database-backed, per-tenant concept, a far larger change than this
sketch calls for.

## How to verify

Not applicable yet — no implementation is authorized. When authorized:
a module with `require_entitlement` + no `Entitlement` row still works
(fail-open default); an `expired`/`revoked` state blocks the gated
endpoint; an organization's entitlement never affects a different
organization's access to the same module (tenant isolation, same test
shape as every other organization-scoped check in this codebase).

## Open items

1. **E8 (legal review) must close before any real feature is gated by
   this.** This is the blocking item, not an engineering one.
2. Who can read/write `Entitlement` rows (an internal admin tool, a future
   billing-provider webhook, a manual operator action) is undesigned —
   deliberately, since the purchasing/billing flow is explicitly out of
   scope here.
3. Whether `state` needs a `grace` period between `expired` and actually
   blocking access (common in subscription products) is undesigned.

## References

- `docs/technical/BASE_SYSTEM_PHASE2_FOUNDATION.md` §9 — the original
  design sketch this ADR formalizes.
- `docs/technical/EXISTING_SYSTEM_READINESS_REPORT.md` §E8 — the open
  legal blocker this ADR does not resolve.
- `app/core/plugins/base.py`, `manifest.py` — the existing module-lifecycle
  mechanism this sits beside.
