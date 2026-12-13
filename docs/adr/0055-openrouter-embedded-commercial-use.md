# 0055 — OpenRouter as an embedded Copilot provider, not a reseller

- **Status:** accepted, 2026-12-13 (product owner) — the embedded
  integration model is approved; production acceptance of any specific
  deployment still requires the privacy/retention/contractual review
  below to be completed for that deployment.
- **Date:** 2026-12-13
- **Deciders:** Engineering researched; product owner approved (SD-7)
- **Tags:** compliance, AI, third-party-terms

## Context

Dentisflow embeds an AI Copilot (`docs/technical/copilot-agentic-architecture.md`)
that calls OpenRouter as its default model-routing provider
(`COPILOT_PROVIDER_DEFAULT=openrouter`, CLAUDE.md § AI/Copilot provider
configuration). OpenRouter's Terms of Service (checked directly, not
summarized secondhand, 2026-12-12):

- **Section 7** prohibits "reselling API access to Models or otherwise
  developing a competing service."
- **Section 5.1** separately and explicitly permits providing the
  Service to "your customers (to the extent you incorporate the Service
  into your own products and services)."

The question this card answers: which of those two clauses describes
Dentisflow's actual shape.

## Decision

**Dentisflow is Section 5.1's case, not Section 7's.** It is dental-clinic
management software that *incorporates* AI functionality as one feature
among many (patients, scheduling, billing, odontogram, etc.) — it does
not sell OpenRouter API access itself, does not expose a raw
model-routing endpoint to customers, and does not compete with
OpenRouter's own business (routing requests across model providers for
third-party developers). A clinic using Dentisflow's Copilot never sees
an OpenRouter key, a model name it can swap freely, or any interface
resembling direct API access — it sees clinic-scoped assistant features
inside the product.

### What is explicitly NOT authorized by this card

- **No raw OpenRouter API access may ever be exposed to a customer** —
  no "bring your own model string," no pass-through endpoint, no
  Copilot setting that forwards arbitrary OpenRouter parameters
  unfiltered. The entire integration surface is Dentisflow's own tool
  registry (`backend/app/modules/*/tools.py`) calling OpenRouter
  server-side; customers call Dentisflow's own API/UI only.
- This card does not approve SC-1's broader AI-budget-governance
  program (per-org enable/disable, $10 managed allowance, spend caps,
  customer-owned keys) — that is tracked and authorized separately
  (SC-1, ADR/ledger entry for that item) and scheduled in its own
  roadmap phase, not bundled into this commercial-use decision.

## Commercial-use conditions, verified

- **Model-provider restrictions**: OpenRouter's own terms govern which
  underlying model providers (OpenAI, Anthropic, etc.) are available
  through it; Dentisflow does not control or guarantee any specific
  provider's own terms beyond what OpenRouter exposes. No per-provider
  compliance review has been done for every model OpenRouter might
  route to — if a specific regulated use case needs a specific
  provider's own BAA/DPA, that is a future, narrower decision, not
  covered by this card.

## Patient-data privacy and retention — what exists, what doesn't

- **Redaction**: the Copilot's agentic tool layer already redacts
  PII before any cloud LLM call, keyed by field name (`full_name`,
  `phone`, `email`, `dni`, `date_of_birth`, `*_id` — CLAUDE.md's "New
  agent-exposed capability" checklist) and by `exposes_free_text` on any
  tool returning prose. This is existing, built infrastructure, not new
  work from this card.
- **What is NOT verified by this card**: OpenRouter's own data-retention
  policy for request/response logging, whether it offers a
  zero-retention or enterprise data-processing agreement, and whether
  Dentisflow's current plan/contract with OpenRouter includes one. This
  is a genuine open item — **engineering cannot self-certify a vendor's
  own retention practice**; it needs either reading OpenRouter's current
  DPA/privacy terms directly (not yet done as of this card) or contract
  negotiation, both outside what this pass verified.
- **Contractual requirements**: no BAA, DPA, or clinic-data-processing
  addendum with OpenRouter is confirmed to exist. If any clinic's own
  regulatory posture (e.g. health-data rules in its jurisdiction)
  requires one, that is a prerequisite to enabling the Copilot for that
  clinic, not something this card's "approved" status overrides.

## Consequences

### Good

- Removes the open legal-risk question that was blocking SD-7 — the
  ToS reading itself is settled (Section 5.1, not Section 7).
- Keeps the no-raw-access boundary explicit and testable going forward:
  any future PR that exposes OpenRouter parameters directly to a
  customer-facing setting should be treated as violating this card's
  premise, not as a minor feature.

### Bad / accepted trade-offs

- The retention/DPA gap above stays open — this card approves the
  *integration shape*, not a specific contractual guarantee. A clinic
  with strict data-residency/retention requirements should not be told
  "fully cleared" based on this card alone.

## Alternatives considered

- **Self-host an open-weight model instead of OpenRouter** — rejected
  as out of scope here: a large infrastructure decision, not a
  commercial-terms question.
- **Wait for a written confirmation from OpenRouter directly** —
  preferable in principle, not pursued in this pass since the ToS
  carve-out (5.1) is explicit and unambiguous on its own text; worth
  doing before any contract renewal if the retention question above
  needs a firmer answer.

## How to verify the rule still holds

- Re-read OpenRouter's current ToS at each contract renewal — Section
  numbers/wording could shift between versions.
- Grep for any new Copilot setting or tool parameter that would let a
  customer specify an arbitrary OpenRouter model/endpoint directly —
  that would reopen the Section 7 question.

## References

- OpenRouter Terms of Service, §5.1, §7 (checked directly 2026-12-12)
- `docs/technical/copilot-agentic-architecture.md`
- CLAUDE.md § AI / Copilot provider configuration
- Master ledger, item SD-7
