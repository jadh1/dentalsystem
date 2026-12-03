---
module: reports
screen: organization
route: /reports/organization
related_endpoints:
  - GET /api/v1/reports/organization/billing-summary
related_permissions:
  - reports.organization.read
related_paths:
  - backend/app/modules/reports/frontend/pages/reports/organization.vue
  - backend/app/core/auth/router_organizations.py
last_verified_commit: b9e1a99b
---

# Organization billing report

Cross-clinic billing summary for an organization-level viewer — totals
and a per-clinic breakdown across every clinic in your organization,
not just the clinic you're currently signed into.

## At a glance

- **Date range** — pick a start/end date; the report reloads
  automatically when either changes.
- **Totals row** — total invoiced, total collected, total pending, and
  overdue invoice count across the whole organization for the range.
- **By clinic** — the same figures broken down per clinic, in a table.
- Reuses the same off-books boundary as the single-clinic billing
  report: it shows what has been invoiced and collected, never a
  cross-check between the two (ADR 0010).

## Who can see this

Access is organization-scoped, not clinic-scoped: it does **not** come
from your usual clinic role. You need an organization membership with
either:

- **`org_admin`** — full organization administration, including
  managing other members' access (see *Settings → Organization*), or
- **`org_reporting_viewer`** — read-only access to this report only.

A clinic admin (even with the wildcard `admin` role) does **not**
automatically see this report — organization membership is a separate,
explicit grant. If you believe you should have access, ask whoever
holds `org_admin` for your organization to add you under *Settings →
Organization*.

## Permissions

| What you see / can do | Permission |
|-----------------------|------------|
| View this report | `reports.organization.read` (granted to both `org_admin` and `org_reporting_viewer`) |
| Manage organization membership | `admin.organizations.write` (`org_admin` only) |

## Troubleshooting

- **"You don't have organization-admin access here" / the page looks
  empty.** You don't currently hold an organization membership, or the
  one you hold doesn't carry `reports.organization.read`. This is
  independent of your clinic role — ask your organization's admin.
- **A clinic is missing from the breakdown.** The report includes every
  clinic in your organization, not just ones you personally have a
  seat in — if a clinic is still missing, confirm it's actually
  assigned to this organization under its own clinic settings.
