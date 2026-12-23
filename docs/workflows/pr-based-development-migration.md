# PR-based development: target workflow and migration plan

> **Audience:** anyone pushing to this repo — the human maintainer and every
> AI coding agent. Read this before assuming direct `git push origin main`
> is still the house style; it is, *today*, but this document is the plan
> to retire that and the record of why the cutover hasn't happened yet.

## Why this exists

Authorized 2026-12-23 (product owner, consolidated engineering-governance
mandate) as part of CI/CD enforcement. The repo's actual working pattern —
confirmed by investigation, not assumed — is several concurrent Claude Code
sessions committing directly to `main` in the same shared working directory
(`/home/jad/dev/dentalpin/dentalpin`, not separate clones) throughout the
day. A naive "require a PR, require status checks" ruleset change breaks
that pattern immediately and irreversibly for whichever session is mid-push
when it flips — this plan exists specifically to avoid repeating the mistake
already made and reverted once during this investigation (see §5).

## 1. Current state (as of 2026-12-23, this investigation)

- **Ruleset**: `main-basic-protection` (id `30331513`) — `deletion` +
  `non_fast_forward` only. No PR requirement, no required status checks, no
  CODEOWNERS enforcement. Verified via `gh api repos/.../rulesets` and a
  real push/revert test cycle.
- **Branch protection (classic API)**: none (`404` on
  `GET /repos/.../branches/main/protection`) — the ruleset above is the only
  active guard.
- **CI reliability on `main` right now is the real blocker, not the ruleset
  config.** `gh run list --branch main --workflow=ci.yml` shows the CI
  workflow has not completed fully green on `main` since **2026-12-04**
  (databaseId `47419340009`) as of this writing — every run since has had at
  least one failing job, almost always a same-day collision between two
  concurrent sessions' changes (a lint hit on a file one session just added,
  a stale generated catalog, a migration formatting nit), not a structural
  CI defect. Making checks "required" against a baseline that has not been
  green in three weeks would either block all merges immediately or force
  disabling the very checks the migration exists to make mandatory.
- **CODEOWNERS**: does not exist yet. Deferred — see §4.
- **Release workflow** (`.github/workflows/release.yml`): already gated,
  independently of this document's own Phase 1-4 plan — confirmed by
  reading the file directly. A `verify-release-candidate` job (added via
  GitHub issue #203, commit `5af64c38` on `engineering/qa-infrastructure`)
  resolves the release tag/dispatch input to its exact commit SHA via the
  GitHub API and requires the `CI` workflow's most recent *completed* run
  for that exact SHA to have concluded `success` — missing, in-progress,
  cancelled, and failed all block identically. `build` depends on it
  (`needs: verify-release-candidate`, line 102), and `merge`/`release`
  transitively depend on `build` — so nothing in the release pipeline can
  bypass this check once it blocks. Negative controls already proven on
  real commits (see #203's own comments); a positive control (a real
  green-CI commit flowing through to a release) is blocked on the same
  green-baseline gap as Phase 3 below, not on anything missing from the
  release workflow itself.

## 2. Target end-state

1. **All changes to `main` land via pull request** — human or agent,
   no exceptions once Phase 2 (below) activates.
2. **A fixed, named set of required status checks** must pass on a PR's
   current head commit before it can merge — the exact job names, sourced
   from real successful runs, never guessed (see §3).
3. **No mandatory human-approval review** for now — the product owner is
   the sole primary developer and explicitly declined this step; automated
   checks are the quality gate. This can be revisited later as its own,
   separate decision — it is not blocked on anything in this plan.
4. **Direct pushes to `main` are rejected** once Phase 2 is active — every
   contributor (human and agent) pushes a feature branch and opens a PR.
5. **Force-push and branch-deletion protection on `main` are preserved**
   exactly as `main-basic-protection` already provides — Phase 2 adds to
   this ruleset, it does not replace it.
6. **Release/deployment workflows cannot bypass the same gate** — anything
   that currently tags or deploys off of a raw push to `main` needs the same
   PR-merge precondition as everything else (see §6, open item).
7. **A documented, narrow emergency-bypass mechanism** exists for the one
   case that must never be blocked on CI: a production incident that needs
   a hotfix merged before CI finishes. See §5 "Emergency bypass."

## 3. Determining the real required-check list (do not guess)

The `CI` workflow (`.github/workflows/ci.yml`) currently defines these jobs
(confirmed by reading the workflow file directly, 2026-12-23):

`backend-lint`, `trivy`, `semgrep`, `typecheck-pyright`,
`python-lock-freshness`, `python-dependency-audit`,
`backend-test-shards` (matrix: `shard: [0, 1]` → two check contexts,
`backend-test-shards (0)` / `backend-test-shards (1)`),
`backend-test-migrations`, `backend-test`, `backend-test-east-of-utc`,
`manifest-consistency`, `modules-json-freshness`, `route-catalog-freshness`,
`node-image-freshness`, `catalog-freshness`, `docs-layout`,
`legacy-branding-check`, `script-policy`, `docs-portal-build`,
`frontend-lint`, `frontend-dependency-audit`, `dependency-license-audit`,
`frontend-typecheck`, `frontend-test`, `e2e`, `qa-report`.

**Before Phase 2 can activate, this list must be reduced to jobs that are
reliably green**, using evidence from real runs, not the full list above
verbatim:

- `script-policy` is observed `skipped` (not `success`/`failure`) on recent
  runs — a `required_status_checks` rule historically has had inconsistent
  behavior with `skipped` contexts across GitHub's rollout of this feature;
  confirm its actual trigger condition before including it, or exclude it
  explicitly with a documented reason.
- `qa-report` is a report-only aggregation job (confirmed by name and by
  this investigation's reading of its step list) — candidate for exclusion
  from the required set, same reasoning as the separate report-only
  workflows (`Static analysis`, `Frontend unused code (Knip)`,
  `API contract testing (Schemathesis)`) never being on this list at all.
- Every other job above has been observed passing on its own in isolation
  during this investigation's CI-break repair work (2026-12-23 commits
  `0944b50a`, `caa24305`, `d4da9742`) — but "observed passing once" is not
  the bar; the bar is "the job is green on `main` for a sustained run of
  commits with no same-day collision excuse." Re-pull the job list from
  `gh run view <run-id> --json jobs` on the *first* fully green run after
  this document's own Phase 1 work lands, and use that run's exact set of
  `success` job names — not this list — as the literal input to the
  ruleset's `required_status_checks` rule.
- `backend-test-shards (0)` / `(1)` — the ruleset's `context` field must
  match the exact matrix-expanded check name GitHub reports, including the
  parenthesized index. Confirmed by inspecting a real run's job list
  (`gh api .../jobs`) rather than assumed from the workflow YAML's job key
  alone.

## 4. What this migration deliberately does NOT do yet

- **No CODEOWNERS file.** With one primary human developer and several AI
  agents in the same working tree, a CODEOWNERS-driven required-reviewer
  rule has no clear owner to assign and no second reviewer to assign it to
  — adding one now would either name the same one person for everything
  (no real review benefit) or block merges on a reviewer who doesn't exist
  for a given path. Revisit if/when a second human maintainer joins.
- **No mandatory human PR approval.** Per the product owner's explicit
  instruction (§2.3) — automated checks are the gate, not a person clicking
  approve on every PR.
- **No change to the release workflow's own trigger conditions** — covered
  as an explicit open item (§6), not silently rolled into this phase.
- **No activation of required status checks** — Phase 1 (this document +
  the already-applied minimal ruleset) is complete; Phase 2 (below) is
  gated on a real green baseline and explicit coordinated cutover.

## 5. Rollout phases

**Phase 0 — investigation (done).** Confirmed the shared-working-directory
topology, the existing ruleset/branch-protection state, and — critically —
that a `required_status_checks` ruleset rule blocks *any* push of a new
commit outright (checks can only run after a push reaches GitHub), making
it structurally incompatible with direct-push-to-main. Learned this by
creating a test ruleset (`main-required-checks`, id `30331301`) and
observing it immediately reject a legitimate concurrent session's own
pending commit; deleted it the same session once the problem was clear.

**Phase 1 — minimal protection + this document (done, 2026-12-23).**
`main-basic-protection` ruleset active (force-push + deletion protection
only, verified safe via a real push/revert test). This document establishes
the target workflow and the real-check-list methodology. CLAUDE.md gains a
pointer to this document (see the companion CLAUDE.md edit in the same
commit as this file).

**Phase 2 — voluntary feature-branch + PR adoption, no enforcement yet
(next, not yet started).** Contributors (human and agent) start opening
PRs for non-trivial, non-time-critical work *now*, voluntarily, so the
habit and the branch-naming convention are established before enforcement
makes it mandatory. Routine, urgent CI-break repairs made by an agent in
direct response to a red `main` (the pattern used throughout this same
investigation) continue going straight to `main` during this phase —
opening a PR with no required checks and no auto-merge configured yet would
be pure ceremony with no safety benefit, and would slow down exactly the
repairs this mandate asked for without stopping to re-request approval.
This is a deliberate, documented judgment call, not an oversight.

**Phase 3 — determine the real required-check list (blocked on a green
run).** Per §3, re-derive the check list from an actual fully-green `main`
run, once one exists. Until `main`'s CI is reliably green for a sustained
period, this phase cannot start — chasing a moving target would just
produce a required-check list that's already stale by the time it's
configured.

**Phase 4 — coordinated cutover (blocked on explicit approval).** Per the
product owner's own instruction: do not activate `required_status_checks`
while concurrent sessions are actively pushing directly to `main`. Before
flipping it on:
1. Announce the cutover window here and in the governance ticket (§6).
2. Confirm no session has uncommitted or unpushed work in the shared
   working directory (`git status`, every known worktree).
3. Flip `main-basic-protection` → add `required_status_checks` (the
   Phase 3 list) and `pull_request` (require a PR before merging).
4. Verify, in order, on real test commits: a direct push to `main` is
   rejected; a feature-branch push succeeds; a PR with a failing/pending
   check cannot merge; a PR with all required checks green can merge;
   force-push/delete protection on `main` still holds.
5. Update this document's §1 "Current state" the same day, so it never
   goes stale the way a plan document silently can.

**Emergency bypass (designed now, used only after Phase 4 activates).**
A repository admin (currently: the product owner, as the only human with
admin rights) can temporarily disable `required_status_checks` on the
ruleset, merge or push the fix, then immediately re-enable it — the same
bypass mechanism GitHub rulesets already expose to admins, not a new
mechanism to build. Document every use of this bypass in the governance
ticket (§6) with: what broke, why CI couldn't be waited on, and the
immediate follow-up commit/PR that restores the normal gate. This is
intentionally the *only* bypass — no separate service account, no
`--no-verify`-equivalent flag baked into CI itself.

## 6. Governance ticket

Tracked in **GitHub issue #203** ("Require successful checks before merging
to main and publishing the release commit") — this is the pre-existing
ticket this whole mandate traces back to, not a new one; updated with a
consolidated status comment as part of this same investigation rather than
duplicated into a second issue. Open items not yet closed:
- Re-derive and publish the Phase 3 required-check list once a green
  baseline run exists (§3) — the release-side gate (§1) is already done;
  this is specifically the `main`-push-side gate.
- Confirm with the product owner whether a second human maintainer is
  anticipated (would reopen the CODEOWNERS decision in §4).
- The two items #203's own comments already flag as still open: the
  Pillow CVE sign-off, and a from-scratch investigation of `e2e`'s
  pre-existing failing specs (separate from the single flaky
  `whatsapp-kapso-settings.spec.ts` timeout this session observed and
  attributed to test flakiness, not a regression — confirm whether that's
  one of the same specs or a new one before conflating the two).

## 7. For AI coding agents specifically

- Until Phase 4 activates, direct pushes to `main` remain technically
  possible and are still the practical mode for routine, same-day CI-break
  repairs — this document does not retroactively make every commit in this
  repo's history non-compliant, and does not require opening a PR for a
  one-line lint fix today.
- Prefer a feature branch + PR for new features, multi-file refactors, or
  anything not urgently un-breaking a shared CI run — start building the
  habit now, per Phase 2.
- Never attempt to enable `required_status_checks` or the `pull_request`
  rule on the `main-basic-protection` ruleset (or create a new ruleset that
  does) without the explicit, coordinated Phase 4 process above — doing so
  outside that process is exactly the mistake Phase 0 already made and
  reverted once.
- If you are an agent working in this shared working directory and you
  have uncommitted work when a cutover is announced, commit or stash it
  and say so — don't let it become the "lost work" this plan exists to
  prevent.
