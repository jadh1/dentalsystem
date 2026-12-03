# 0050 — Closed-source: no public license grant, supersedes 0004

- **Status:** accepted
- **Date:** 2026-12-03
- **Tags:** licensing

## Context

ADR 0004 adopted BSL 1.1 as a source-available license for Dentisflow,
with a per-release conversion to Apache 2.0 after four years. That
decision was made without an actual confirmed relationship to the
project's own real-world history: a separate reconciliation pass this
session found that the BSL 1.1 text and licensor framing in this
codebase's documentation were copied from publicly available reference
material, not drawn from any license this project's own maintainer
holds or has negotiated. The codebase also carries unrelated evidence
(`verifactu/README.md`, `sistema_informatico.py`, `CHANGELOG.md`) that
it may be a fork of a disconnected, pre-squash git lineage belonging to
an unrelated third party — a fact ADR 0004 did not account for and that
makes its BSL framing (a specific named licensor, a specific Additional
Use Grant, a specific Change Date) not something this project can
actually stand behind.

## Decision

Dentisflow is **closed-source**, effective immediately. No license is
granted to the public. All rights are reserved by default. There is no
BSL text, no Apache-2.0 conversion date, no source-available grant, and
no public distribution of this codebase is authorized.

Every reference to BSL 1.1, the Additional Use Grant, Apache 2.0
conversion, and the third-party licensor framing (the company named in
the copied reference material) has been removed from the active
documentation this session (`CLAUDE.md`, the docs portal footer,
planning docs, the reconciliation report family, module docs). ADR
0004 itself is kept — per this project's own "never delete an ADR"
rule (`docs/adr/README.md`) — but its `Status` is updated to
`superseded by 0050` rather than rewritten, so the historical record of
what was once decided (and why it no longer applies) stays intact.

If this project is ever licensed to the public again, that is a new,
separate decision — made fresh, by whoever actually holds the rights at
that time — not a reinstatement of ADR 0004's borrowed framing.

## Consequences

### Good

- No license text in this repository claims authority it doesn't have.
- No confusion between "this project's own license choice" and
  "licensing text copied from an unrelated reference project."
- Simpler: nothing to track against a Change Date, no commercial-SaaS
  carve-out to reason about, no licensor identity to confirm.

### Bad / accepted trade-offs

- Third-party dependency and dataset licenses are **unaffected by this
  ADR** and still apply on their own terms regardless of Dentisflow's
  own license status — see `backend/app/modules/imaging_ai/CLAUDE.md`
  (if a NOTICE-style file is reintroduced) and `docs/adr/0035-united-states-dental-claims-and-hipaa-position.md`
  for the CDT/X12 content-licensing constraints, which are about content
  this project consumes, not content it grants.
- Without a public license, no external contributor has any standing
  right to use, modify, or redistribute this codebase. That is the
  deliberate effect of "closed-source," not an oversight.

## Alternatives considered

- **Keep BSL 1.1, confirm the real licensor instead.** Rejected for
  now — confirming a real licensor relationship (or establishing this
  project's own independent rights) is a separate, unresolved
  fact-finding question or commercial relationship, not something this
  decision manufactures by choosing a license text.
- **Leave ADR 0004 as the live decision, just stop enforcing it.**
  Rejected — an unenforced license that's still documented as current
  is actively misleading to anyone who reads it.

## References

- `docs/adr/0004-bsl-license.md` (superseded by this ADR)
- `docs/adr/0049-entitlement-licensing-foundation.md` (superseded by
  this ADR — its entitlement/licensing-tier design has no license
  model left to gate on)
- `docs/adr/0035-united-states-dental-claims-and-hipaa-position.md` —
  third-party content-licensing constraints, unaffected by this ADR
