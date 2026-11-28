# Future: SaaS Owner Dashboard

Status: **deliberately deferred.** Per explicit direction, this work does not
begin until `BASE_SYSTEM_REPAIR_PLAN.md` Phase 8 (full base-system
verification, including the RBAC security/migration gate, tenant-isolation
verification, and live integration testing) is signed off.

## Scope correction

An earlier pass of this investigation placed organization management,
multiple clinic locations, custom departments, employee assignment, tenant
isolation, location switching, and location-scoped custom permissions here.
**That was wrong — all of that is base-system scope** and now lives in
`BASE_SYSTEM_FINDINGS.md` (B1–B7) and `BASE_SYSTEM_REPAIR_PLAN.md` Phase 2.
A clinic business that operates several locations, with departments and
staff assigned to them, is a base-system capability every customer may need
— it is not specific to Dentisflow operating a platform of such customers.

**This file's scope is now narrow and specifically commercial/platform:**

- Platform administration — an operator role that spans *across* customer
  organizations, distinct from any customer's own multi-location structure.
- Commercial provisioning — bringing a new customer organization onto the
  platform.
- Subscriptions and licensing — what a customer is entitled to, and
  enforcement of it.
- Trials.
- Hosting billing — what Dentisflow charges a customer for running their
  instance/data, as opposed to what a customer's own clinic charges its
  patients (billing/invoicing is already a base-system module and is
  unaffected by this).
- Centralized customer management — an operator's view across all customer
  organizations on the platform.

## Relevant findings carried forward (from `BASE_SYSTEM_FINDINGS.md`, section C)

- **C1 — No platform-admin / cross-clinic super-admin role exists.** The
  base system has no concept of an actor who operates across customer
  organizations rather than within one.
- **C2 — No commercial multi-tenant SaaS layer.** No control-plane/data-
  plane split, no provisioning, billing, or metering layer independent of
  the running application. This is distinct from — and sits architecturally
  above — the organization/location data model being built as base-system
  work; it does not require that model to be rebuilt, only to exist
  underneath it.

## Scope notes for when this work begins (not a commitment, not a plan)

Whatever the eventual dashboard looks like, it will need: a platform-admin
identity model kept strictly separate from any customer organization's own
admin/owner role (no platform operator action may be indistinguishable from,
or perform as, a customer-level action without being explicitly scoped as
platform-level); a customer-organization-as-tenant model that sits above the
base system's own organization/location model (a platform customer may *be*
one base-system `Organization`, but the platform's provisioning/billing
relationship to that organization is not the same thing as the
organization's own internal location/department structure); and licensing/
subscription enforcement that never leaks into, or depends on, a customer's
own RBAC or custom-role configuration.

No further action on this file until Phase 8 of the base-system repair plan
is complete.
