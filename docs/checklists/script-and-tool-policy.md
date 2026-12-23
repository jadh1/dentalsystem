# Script, tool and change-scope policy (GitHub #384)

What's enforced, where, and what each layer actually guarantees. Written to answer #384 §2's
explicit requirement to "document what is advisory, locally enforced or server-enforced" — do
not assume any layer below does more than what it says here.

## Advisory only (no enforcement at all)

- Root `CLAUDE.md`'s "Modular architecture" hard rules, the "Engineering standard" section
  (GitHub #204), and this document itself. These are read by a human or an agent before editing,
  but nothing currently blocks a commit or a PR merge if they're ignored, except where a specific
  CI job below happens to catch the resulting symptom (e.g. a cross-module FK without `depends`
  fails `manifest-consistency`, not because anyone read this file).
- Any Claude Code settings/hooks a contributor configures locally (personal `.claude/settings*`,
  shell aliases, editor config). **No tracked `.claude` policy file exists in this repository as
  of this writing** — confirmed by direct inspection, not assumed. A local hook cannot protect
  `main`; only the CI jobs and branch-protection settings below can.

## CI-enforced (a required GitHub Actions check, blocks merge once required)

- **`script-policy` job, `.github/workflows/ci.yml`** — GitHub #384 §2's core ask: rejects any
  PR that adds a new script/tool file (under `scripts/`, `backend/scripts/`, `frontend/scripts/`),
  flips a file's executable bit, adds a new CI workflow file, or adds a new `package.json`
  lifecycle command, unless that exact path is already present in
  `scripts/qa/script_policy_allowlist.json` **as it exists on the PR's base commit** — never as
  it exists on the PR's own branch. This is the decisive design point: a PR cannot self-approve
  its own new script by editing the allowlist in the same diff, because the checker
  (`scripts/qa/check_script_policy.py`) only ever reads the baseline via `--baseline-ref` (the
  base SHA), which by definition is already-merged, already-reviewed content. Proven in
  `scripts/qa/tests/test_check_script_policy.py::test_baseline_is_read_from_the_trusted_ref_
  not_the_candidates_own_edit` — a worked "attack" (same commit adds the script and edits the
  allowlist) that still fails, plus the matching positive case (a separately-merged allowlist
  update does approve the script in a later PR).
- **`manifest-consistency`** — cross-module FKs/imports require the target module in
  `manifest.depends` (root `CLAUDE.md`'s own hard rule, already enforced before #384).
- **`docs-layout`**, **`legacy-branding-check`** — existing, unrelated CI-enforced checks, listed
  here only to show the pattern `script-policy` follows (a small Python script under `scripts/`,
  one job, one clear pass/fail).
- **`verify-release-candidate`, `.github/workflows/release.yml`** (GitHub #203) — blocks `build`
  unless the exact release-candidate commit has a `success`-concluded "CI" workflow run. This
  doesn't review *content*, only confirms every required CI check already passed for this exact
  commit before packaging it.

All of the above are "required to be green before merge" only in the sense that the jobs exist
and fail loudly — whether a failing job actually *blocks* the merge button depends on branch
protection (next section). As of this writing, **branch protection on `main` reports
`protected=false`** (confirmed via the GitHub API, GitHub #384's own "Verified recovery point"
note) — so none of these CI jobs currently block a merge by themselves; they only block if a human
reviewer declines to merge on red, or once branch protection is turned on.

## Server-enforced (a GitHub repository setting, not git-trackable, not yet enabled)

These require the product owner's explicit confirmation before being turned on — each is a live,
immediate change to repository settings, held per this program's standing policy on sensitive
permission changes:

- **Required status checks on `main`** — would make the CI jobs above actually block a merge
  button, not just report red. Not yet enabled.
- **Require review from Code Owners** — `.github/CODEOWNERS` (added alongside this document)
  names `@jadh1` (the only identifiable repository owner at the time of writing) as the required
  reviewer for `scripts/`, `.github/workflows/`, migrations, and dependency-lifecycle files. The
  file does nothing on its own until this setting is enabled for the repository. If the product
  owner designates a dedicated review team instead of one individual, update `CODEOWNERS`
  first — through a reviewed PR, same as any other change to it.
- **Required PR review count / dismiss-stale-reviews / linear history** — not proposed or
  configured; would need its own explicit decision.

## Secrets handling

- **Detection — CI-enforced, informational.** The `semgrep` job (`.github/workflows/ci.yml`)
  runs with `--config=p/secrets` as one of its four rulesets, on every PR. It never blocks a
  merge (same informational design as the dependency-license job below) — findings are
  surfaced in the uploaded `semgrep-sarif` artifact for a human to read, not auto-rejected.
  Baseline (2026-12-18): 12 findings across all four rulesets combined, each individually
  investigated and documented as a false positive — see the job's own comment in `ci.yml` and
  `docs/technical/qa-semgrep-baseline-investigation.md`.
- **Prevention — advisory only, by convention.** `.env.example` is the committed template; real
  secrets live only in untracked `.env`/CI repository secrets (<code v-pre>${{ secrets.* }}</code> in workflow
  files), never in source. Nothing currently scans **git history** for a secret that was
  committed and later removed, and nothing blocks a commit at write-time — a human (or an
  agent following CLAUDE.md's own "keep secrets out of logs, fixtures, prompts and commits"
  line) is the only thing enforcing this today. Treat a secret appearing in a diff as a stop-ship
  finding regardless of what semgrep reports; it is not tuned to catch every credential shape.

## MCP / skill integration review

- **Current inventory: zero.** Confirmed by direct inspection, not assumed — no `.mcp.json` at
  any path in this repository, no `.claude/settings*` file, no `mcpServers` key in any tracked
  JSON file. There is nothing to review because nothing is integrated.
- **Process for the first one proposed**: before enabling any MCP server or skill in this
  repository, record here (as an addition to this section) its provenance (publisher, source
  repo), license, a pinned version (never a floating `latest`), the exact permissions/data it
  can access, what data flows to/from it, a removal plan, and get independent review — same bar
  as a new script under "CI-enforced" above, just not currently automatable in CI since there is
  no integration yet to write a checker against.

## Dependency license / provenance checks

- **CI-enforced, informational.** The `dependency-license-audit` job (`.github/workflows/ci.yml`)
  runs both halves of the SD-6/E8 audit — `backend/scripts/audit_licenses.py` (via `uv run`,
  scanning the locked backend venv) and `frontend/scripts/audit-licenses.mjs` (fed from
  `license-checker` over installed `node_modules`) — on every PR. Both scripts flag
  copyleft/weak-copyleft licenses (GPL/LGPL/AGPL/MPL/EPL/CDDL/CPL/OSL/EUPL/SSPL families) and
  always exit `0`: classification is engineering input, final sign-off on any flagged package is
  a legal/product-owner decision, not something CI can approve on its own.
- **Baseline (2026-12-22)**: 8 flagged packages on each side. Backend: `certifi`, `hypothesis`,
  `psycopg`/`psycopg-binary`/`psycopg-pool` (LGPL-3.0), `py-vapid`, `pyphen`, `pywebpush`.
  Frontend: `dompurify`, `lightningcss` (+ its platform binaries), `node-forge`. All are used as
  unmodified libraries (no static linking, no source redistribution of a modified copy) — the
  normal case this license family's obligations don't reach — but that reading is engineering's,
  not legal's; re-review if any of these is ever vendored, forked, or statically linked instead of
  used as an ordinary dependency.
- Both scripts existed before this (SD-6/E8) but had never been wired into CI — they only ever
  ran ad hoc, on whichever machine someone happened to invoke them on. This closes that gap: the
  same audit now runs, and is visible in the CI log, on every PR.

## What this does not cover

- This policy only catches *additions* (new scripts, new executables, new workflows, new lifecycle
  commands). It does not currently flag *behavioral* changes to an already-approved script's
  contents — that's covered by ordinary code review, not this mechanism.
- Git-history secret scanning (a secret committed and later removed) is not covered by anything
  in this repository today — see "Secrets handling" above.
