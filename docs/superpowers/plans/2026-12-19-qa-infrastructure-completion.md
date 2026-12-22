# QA Infrastructure Completion (Repairs + P05–P10) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (native, in-session execution, task-by-task, with checkpoints at phase boundaries — not subagent-driven) to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Repair the six named repository-level CI failures, then complete the QA infrastructure
program (P05 dashboard repair, P06 property-based verification, P07 API contract testing, P08
frontend dependency analysis, P09 defect reconciliation, P10 full validation + acceptance report)
on top of the already-open PR #201 (`engineering/qa-infrastructure`), without touching
application business logic, and without masking any scanner's own execution failures.

**Architecture:** The QA aggregator/dashboard (`scripts/qa/aggregate_execution_report.py` +
`render_dashboard.py`) and most scanners (CodeQL via GitHub default setup, Semgrep, Trivy, Ruff,
Pyright) already exist and work — this plan repairs named gaps in them rather than rebuilding.
P06–P09 are new, greenfield additions (confirmed zero prior art for Hypothesis/CrossHair/
Schemathesis/Knip in the repo) wired in using the same **validated, non-masking** report-only
pattern `static-analysis.yml`'s Pyright step and PR #201's own `ccb98bd7` commit already
established: run the tool so it never fails the build on *findings*, but capture its exit code
and validate its report's structure explicitly, and let the step fail loudly on anything else
(crash, missing binary, malformed/absent report) — `continue-on-error: true` on a scanner
invocation step is never acceptable on its own. Local runs during each task's own TDD loop are
for fast iteration only; the authoritative "this works" signal is a real GitHub Actions run,
which this plan defers to one single push near the end (P10, Task 17) per an explicit decision —
all 17 tasks land as local commits on the isolated worktree branch first.

**Tech Stack:** FastAPI/pytest (backend), Nuxt/Vitest/Playwright (frontend), GitHub Actions,
Hypothesis + CrossHair (Python property/symbolic testing), Schemathesis (API contract fuzzing),
Knip (frontend dead-code/dependency analysis).

**Spec:** the user's request (this conversation, 2026-12-19) plus the follow-up correction
message with ten binding revisions — no separate spec file; both are reproduced in full in this
conversation's history. Key source docs/scripts discovered during research: `scripts/qa/
aggregate_execution_report.py`, `scripts/qa/render_dashboard.py`, `scripts/check_docs_layout.py`,
`scripts/check_no_legacy_branding.py`, `frontend/scripts/check-npm-audit-exceptions.mjs`,
`docs/adr/0054-nuxt-pin-vulnerability-exception.md`, `.github/workflows/static-analysis.yml`
(the established validated-report-only pattern), `.github/workflows/ci.yml`'s `ccb98bd7` commit
(the established validated-SARIF pattern).

## Global Constraints

- **Isolated worktree**: all work happens in the worktree at
  `.claude/worktrees/qa-infrastructure-completion`, on local branch `engineering/qa-infrastructure`
  tracking `origin/engineering/qa-infrastructure`, reset to that branch's latest tip (`ccb98bd7`)
  before any task began. The primary checkout's uncommitted/untracked work is untouched by
  construction (a separate worktree has its own working directory) — never `cd` back into the
  primary checkout to run a mutating command.
- Do not repair application business logic — only CI/QA/test infrastructure and documentation.
- Do not access production databases.
- Do not disable tests or suppress genuine findings; new exceptions must be as narrow and
  justified as the existing ADR 0054 pattern.
- **No new vulnerability exceptions without explicit approval.** Any change to
  `ACCEPTED_PACKAGES` / `check-npm-audit-exceptions.mjs` / ADR 0054, or any other
  accepted-vulnerability-exception mechanism, must be prepared (evidence + exact diff) and then
  held for the user's explicit sign-off before it is committed. Task 6 below is gated this way.
- No new paid dependencies or duplicate QA platforms (ReportPortal stays paused per
  `docs/qa/reportportal-installation-state.md` → moved to `docs/technical/`; do not resume it).
- Do not auto-close any existing GitHub issue.
- Every workflow change must run on GitHub-hosted runners (`ubuntu-latest`), same as existing jobs.
- Coordinate with open PR #201: do not revert or duplicate its Trivy/Semgrep SARIF-validation
  changes; build on top of `origin/engineering/qa-infrastructure`. Do not merge PR #201.
- **Never mask scanner execution failures with blanket `continue-on-error: true`.** Every new or
  modified CI step that invokes a scanner/checker must follow the pattern already established by
  `static-analysis.yml`'s Pyright step and `ci.yml`'s `ccb98bd7` commit: run the tool so a
  *findings* exit code is tolerated explicitly (e.g. `|| status=$?` + a `case` allow-list, or the
  tool's own "don't fail on findings" flag), validate the report file's structure with an explicit
  assertion, and let any other exit code / missing / malformed report fail the step for real.
  Where an existing download-artifact step already carries `continue-on-error: true` for a
  **documented, legitimate** reason (an upstream suite's own report upload is itself
  non-blocking, so absence is an expected "not_executed" case the aggregator already models —
  see `ci.yml:1089`'s comment), leave that specific, already-justified case alone but add a
  structural-validation step for *present-but-corrupt* files, which the existing code does not
  check for.
- **Lockfiles and pinned versions**: every new scanner/test dependency is added at an exact
  pinned version (`==`, never `>=`/`^`), and its lockfile is regenerated and committed in the same
  commit as the dependency addition — `backend/uv.lock` via `uv lock`, `frontend/package-lock.json`
  via `npm install`.
- **Category separation**: the aggregator (`execution.json`) and dashboard must present four
  distinct, separately-labeled views — test execution statistics, security findings, type
  diagnostics, and infrastructure/harness failures (the last being a cross-cutting view: any
  suite, from any domain, whose own execution broke — not a fifth parallel domain).
- **Schemathesis isolation**: runs only against the already-isolated `db_test` service with its
  own seed, never against `db`; the bearer token and any other credential are masked in CI logs
  (`::add-mask::`) and never hardcoded in a committed file; outbound telemetry/cloud reporting is
  explicitly disabled (no `--report` flag, `SCHEMATHESIS_HYPOTHESIS_DATABASE=none` for stateful
  example storage, no external schema/API target).
- **Complete GitHub issue pagination**: any script that lists repository issues must use
  `gh api --paginate` (which follows the REST `Link` header to every page) or the GraphQL
  equivalent — never a single-shot `gh issue list --limit N`, regardless of how large N is.
- **Cloud-based final validation**: local command runs during each task's TDD loop are for fast
  iteration only. The authoritative pass/fail evidence for every new/modified workflow is a real
  GitHub Actions run after Task 17's single push — no task in Phases 0/P05–P09 claims "CI verified"
  from a local run alone; each phase-boundary report says explicitly that cloud confirmation is
  deferred to P10.
- **Approval gates** (beyond the vulnerability-exception one above): explicit approval is required
  before pushing any branch, merging any PR, or changing repository security policy (branch
  protection, rulesets, Actions permissions). Scoped commits on the local
  `engineering/qa-infrastructure` worktree branch do not require per-task approval.
- **Application defects found along the way are never a stopping condition.** Document each with
  reproduction evidence in `docs/technical/qa-known-application-defects.md` (Task 7) and continue
  the infrastructure work; remediation is explicitly a separate, deferred program.
- Run `git status` and review staged changes (`git diff --cached --stat`) after every task, before
  and after committing — confirm the diff matches exactly the task's declared `Files:` block, no
  more, no less.

## Review Focus

- A SARIF/JUnit/Pyright/CrossHair/Schemathesis/Knip report that is missing, truncated, or
  malformed must render a visible warning in the dashboard, never a silent "0 findings" — Task 9
  adds tests for this per suite type, mirroring the existing `not_executed`/`error` taxonomy.
- A test name, issue title, or SARIF finding message containing `<`, `&`, or `"` must not break
  the dashboard's HTML or inject markup — Task 9's escaping fix needs a test with exactly such a
  string.
- The legacy-branding and docs-layout checks must stay *green* after this plan's own new files
  land (new `docs/technical/*` files, new `scripts/qa/*` files, new workflow files) — every task
  that adds a file is checked against both scripts before being considered done.
- A scanner that crashes for a reason unrelated to findings (bad binary, unreachable schema URL,
  auth failure) must fail its CI step loudly — distinct from finding zero violations. Tasks
  11–16 each need an explicit "harness broken" vs "ran clean, zero/some findings" test or CI-step
  check, per the Global Constraints "never mask" rule.
- Knip must not be configured so broadly that Nuxt's auto-import conventions (`#imports`,
  layer-provided composables/components) flood it with false positives — Task 15 requires running
  it once against the real repo and confirming the finding count is small and plausible before
  wiring it into CI.

---

## Phase 0 — Repository-level repairs

### Task 1: Remove the unused `connection` variable in calendar_sync tests

**Files:**
- Modify: `backend/tests/modules/calendar_sync/test_service.py:255`

**Interfaces:** none (test-only, no other task depends on this).

- [ ] **Step 1: Confirm the variable is genuinely dead**

Read `test_reconnect_reconciles_mappings_left_stale_while_disconnected` (lines 241-300) and
confirm `connection` (assigned line 255 from `await CalendarSyncService.complete_connect(...)`)
is never read again in the function body.

- [ ] **Step 2: Drop the dead assignment**

Change line 255 from `connection = await CalendarSyncService.complete_connect(` to
`await CalendarSyncService.complete_connect(` (remove the assignment only).

- [ ] **Step 3: Run the test**

Run: `uv run --project backend pytest backend/tests/modules/calendar_sync/test_service.py::test_reconnect_reconciles_mappings_left_stale_while_disconnected -v`
(against the already-running shared `db_test` container, host port per `.env`'s test DB URL — do
not bring up a second Postgres). Expected: PASS.

- [ ] **Step 4: Run ruff to confirm the lint finding is gone**

Run: `cd backend && uv run ruff check tests/modules/calendar_sync/test_service.py`
Expected: no `F841` finding on this file.

- [ ] **Step 5: Commit**

```bash
git add backend/tests/modules/calendar_sync/test_service.py
git commit -m "test(calendar_sync): drop unused connection binding in reconnect test"
```

---

### Task 2: Regenerate the module/event catalogs

**Files:**
- Modify: `docs/modules-catalog.md`, `docs/events-catalog.md` (generated output — no hand edits)

**Interfaces:** none.

- [ ] **Step 1: Run the generator from the worktree's own venv**

Run: `cd backend && uv run python scripts/generate_catalogs.py`

- [ ] **Step 2: Verify the catalog-freshness check now passes**

Run: `cd backend && uv run python scripts/generate_catalogs.py --check`
Expected: exit 0, no output.

- [ ] **Step 3: Review the diff is generator-only**

Run: `git diff docs/modules-catalog.md docs/events-catalog.md` — confirm only
manifest/event-subscription-derived rows change, nothing hand-authored.

- [ ] **Step 4: Commit**

```bash
git add docs/modules-catalog.md docs/events-catalog.md
git commit -m "docs: regenerate stale module/event catalogs"
```

---

### Task 3: Correct the `docs/qa/` directory taxonomy

**Files:**
- Move: `docs/qa/reportportal-installation-state.md` → `docs/technical/qa-reportportal-installation-state.md`
- Move: `docs/qa/open-issues-snapshot.md` → `docs/technical/qa-open-issues-snapshot.md`
- Move: `docs/qa/parallel-qa-gap-analysis.md` → `docs/technical/qa-parallel-gap-analysis.md`
- Move: `docs/qa/semgrep-baseline-investigation.md` → `docs/technical/qa-semgrep-baseline-investigation.md`
- Modify: `.github/workflows/ci.yml` (comment referencing the old path, if present)

**Interfaces:** none — confirm via repo-wide grep for `docs/qa/` that these are the only
references before moving.

- [ ] **Step 1: Grep for every reference to the old path first**

Run: `grep -rn "docs/qa/" --include="*.yml" --include="*.md" --include="*.py" --include="*.mjs" .`
Record every hit — fix all of them in Step 2, not just the one anticipated during planning.

- [ ] **Step 2: Move the four files with git mv**

```bash
git mv docs/qa/reportportal-installation-state.md docs/technical/qa-reportportal-installation-state.md
git mv docs/qa/open-issues-snapshot.md docs/technical/qa-open-issues-snapshot.md
git mv docs/qa/parallel-qa-gap-analysis.md docs/technical/qa-parallel-gap-analysis.md
git mv docs/qa/semgrep-baseline-investigation.md docs/technical/qa-semgrep-baseline-investigation.md
```

- [ ] **Step 3: Fix every cross-reference found in Step 1**

- [ ] **Step 4: Re-run the docs-layout check**

Run: `python3 scripts/check_docs_layout.py`
Expected: no `docs/qa/` violation line (8 pre-existing `docs/portal/.vitepress/dist/assets/*.png`
violations are unrelated build output, out of scope — confirm they're the only remaining lines).

- [ ] **Step 5: Confirm `docs/qa/` is gone**

Run: `ls docs/qa 2>&1` — expect `No such file or directory`.

- [ ] **Step 6: Commit**

```bash
git add -A docs/qa docs/technical/qa-*.md .github/workflows/ci.yml
git commit -m "docs: move docs/qa/* into the docs/technical/ taxonomy"
```

---

### Task 4: Fix the VitePress build failure on the reconciliation report

**Files:**
- Modify: `docs/technical/DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md:5837`

**Interfaces:** none.

- [ ] **Step 1: Reproduce the failure**

Run: `cd docs/portal && npx vitepress build`
Expected (before fix): `[vite:vue] ... DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md
(8267:124): Error parsing JavaScript expression`.

- [ ] **Step 2: Move the offending inline span into a fenced code block**

Line 5837 has an inline single-backtick span containing a literal Go-template string
(`` `{{.State.OOMKilled}}` ``) that VitePress's markdown-it→Vue-SFC pipeline treats as a Vue
mustache interpolation (fenced triple-backtick blocks are auto-escaped; inline spans are not).
Rewrite so the full `docker inspect ... --format '{{.State.OOMKilled}}'` command sits inside its
own ` ```bash ``` ` fence instead of an inline span — formatting-only, no content change (the
legacy-branding allowlist for this file's evidentiary quotes is unaffected).

- [ ] **Step 3: Rebuild to confirm the fix**

Run: `cd docs/portal && npx vitepress build` — expect a clean build, no error on this file.

- [ ] **Step 4: Confirm the legacy-branding whole-file exemption still applies**

Run: `python3 scripts/check_no_legacy_branding.py` — expect no new hit on this file.

- [ ] **Step 5: Commit**

```bash
git add docs/technical/DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md
git commit -m "docs: escape a Go-template code span so the docs portal builds clean"
```

---

### Task 5: Allowlist the two legitimate legacy-branding hits

**Files:**
- Modify: `scripts/check_no_legacy_branding.py`

**Interfaces:** none.

- [ ] **Step 1: Confirm the current failure**

Run: `python3 scripts/check_no_legacy_branding.py`
Expected (before fix): exit 1, 6 hits — `.github/workflows/ci.yml:48,51,57,67` (docker image tags
`dentalpin-backend:ci`/`dentalpin-frontend:ci`) and `CLAUDE.md:1056,1061` (quoting real `docker
inspect`/`docker logs` output naming container `dentalpin-db_test-1`).

- [ ] **Step 2: Add a `LINE_EXCEPTIONS` entry for `.github/workflows/ci.yml`**

```python
".github/workflows/ci.yml": (
    # These name the actual current repo/compose-project ("dentalpin"),
    # not the deprecated "DentalPin" product brand — a literal-string
    # collision, not a legacy-branding reference.
    "dentalpin-backend:ci",
    "dentalpin-frontend:ci",
),
```

- [ ] **Step 3: Add a `LINE_EXCEPTIONS` entry for `CLAUDE.md`**

```python
"CLAUDE.md": (
    # Evidentiary quote of real docker inspect/logs output from a past
    # investigation — the container name is the actual repo/compose
    # project name, not the deprecated brand. Never retroactively edited.
    "dentalpin-db_test-1",
),
```

- [ ] **Step 4: Re-run the check**

Run: `python3 scripts/check_no_legacy_branding.py` — expect exit 0.

- [ ] **Step 5: Commit**

```bash
git add scripts/check_no_legacy_branding.py
git commit -m "ci: allowlist two legitimate dentalpin-repo-name false positives"
```

---

### Task 6: [APPROVAL REQUIRED] npm-audit exception for `@vitest/coverage-v8`

**Files:**
- Modify: `frontend/scripts/check-npm-audit-exceptions.mjs`
- Modify: `docs/adr/0054-nuxt-pin-vulnerability-exception.md`

**Interfaces:** none.

**This task adds a new entry to an accepted-vulnerability-exception list. Per Global Constraints,
this requires the user's explicit approval before the commit step — steps 1-2 (investigate/
confirm) run now; step 3 (present for approval) stops and waits; steps 4-6 (apply + commit) only
run if approved.**

- [ ] **Step 1: Confirm the current failure and that it's the same already-accepted root cause**

Run: `cd frontend && node scripts/check-npm-audit-exceptions.mjs` — expect
`BLOCKING: @vitest/coverage-v8 — no exception on record`, exit 1.
Run: `cd frontend && npm audit --json | python3 -c "import json,sys; print(json.load(sys.stdin)['vulnerabilities']['@vitest/coverage-v8'])"`
— confirm `via: ['vitest']`, `fixAvailable.isSemVerMajor: true` — same vitest-major-blocked-by-
`nuxt@4.4.2`'s-`@nuxt/kit`-floor family already covering `vitest`/`@vitest/mocker`/`tinypool`/
`@nuxt/test-utils` in `ACCEPTED_PACKAGES`.

- [ ] **Step 2: Prepare the exact diff without committing it**

Draft (do not apply yet): add `'@vitest/coverage-v8',` to `ACCEPTED_PACKAGES` next to
`'vitest'`/`'@vitest/mocker'`/`'tinypool'`; update ADR 0054's package-count sentence from 4 to 5
with a one-clause dated note.

- [ ] **Step 3: STOP — present the evidence and exact diff to the user; wait for explicit approval**

Do not proceed to Step 4 without an explicit yes. If not yet approved by the Phase 0 checkpoint,
report this task as "prepared, pending approval" in the phase report and move on to Phase P05
regardless — no later task depends on this one.

- [ ] **Step 4 (gated): Apply the diff**

- [ ] **Step 5 (gated): Re-run the check**

Run: `cd frontend && node scripts/check-npm-audit-exceptions.mjs` — expect exit 0.

- [ ] **Step 6 (gated): Commit**

```bash
git add frontend/scripts/check-npm-audit-exceptions.mjs docs/adr/0054-nuxt-pin-vulnerability-exception.md
git commit -m "ci: extend ADR 0054's nuxt-pin exception to @vitest/coverage-v8"
```

---

### Task 7: Record the `useCurrency.ts:61` TypeScript defect (do not fix)

**Files:**
- Create: `docs/technical/qa-known-application-defects.md`

**Interfaces:** Task 17 (final acceptance report) reads and appends to this file's list — it is
also where Task 17 Step 4 appends any further application defects found during P10's full run.

- [ ] **Step 1: Write the record**

Create `docs/technical/qa-known-application-defects.md` with a header explaining its purpose
(defects found *during* the QA-infrastructure program that are explicitly out of scope to fix —
business-logic remediation is a separate, deferred program) and one entry:

> **`frontend/app/composables/useCurrency.ts:61`** — `decimals()` declares return type `number`,
> but `Intl.NumberFormat(...).resolvedOptions().maximumFractionDigits` is typed
> `number | undefined` by TypeScript's own `lib.es5.d.ts`. Confirmed as a genuine `TS2322`
> mismatch via an isolated `tsc --strict` reproduction. Not caught by this repo's current
> `vue-tsc --noEmit`/`typecheck:layers` invocations (a tooling gap, not evidence the bug is
> fake). Likely fix, once authorized: `?? 2` on the return, matching the function's own existing
> catch-all fallback.

- [ ] **Step 2: Commit**

```bash
git add docs/technical/qa-known-application-defects.md
git commit -m "docs: record the useCurrency.ts:61 TS defect found during QA-infra work"
```

---

## Phase 0 checkpoint

Report: tasks completed, commits made, Task 6's approval status, any local-verification evidence
(cloud confirmation is deferred to Task 17), outstanding items, and confirmation to proceed to P05.

---

## Phase P05 — QA aggregator/dashboard repair

### Task 8: Ingest security, type-checking, and accessibility results into the aggregator, with category separation

**Files:**
- Modify: `scripts/qa/aggregate_execution_report.py`
- Modify: `scripts/qa/tests/test_aggregate_execution_report.py` (confirm exact filename via
  `ls scripts/qa/tests/`)

**Interfaces:**
- Produces: `parse_sarif(path: Path) -> list[dict[str, Any]]` — one dict per SARIF `result`:
  `{"name": f"{rule_id} @ {uri}:{line}", "status": "failed" if level == "error" else "skipped", "duration_s": 0.0}`.
- Produces: `parse_pyright(path: Path) -> list[dict[str, Any]]` — one dict per
  `generalDiagnostics` entry: `{"name": f"{d.get('rule', d.get('severity'))} @ {d['file']}:{d['range']['start']['line'] + 1}", "status": "failed" if d["severity"] == "error" else "skipped", "duration_s": 0.0}`.
- Produces: `SUITE_CATEGORY: dict[str, str]` mapping every suite name to one of
  `"test"` / `"security"` / `"typecheck"`:
  `{"backend_pytest": "test", "frontend_vitest": "test", "frontend_playwright": "test",
  "frontend_playwright_a11y": "test", "security_semgrep": "security", "security_trivy": "security",
  "typecheck_pyright": "typecheck"}` — accessibility is pass/fail test data (a11y assertions via
  Playwright/axe-core), so it belongs in the `"test"` category, not a separate one; "infrastructure
  failure" is not a fifth entry here, it is derived cross-cuttingly in Task 9 from any suite whose
  own `status` is `not_executed`/`error`, regardless of its `SUITE_CATEGORY`.
- Modifies: `EXPECTED_SUITES` grows from 3 to 7 entries (the same 7 keys as `SUITE_CATEGORY`
  above, in that order).
- Modifies: `summarize()`'s per-suite output dict gains a `"category": SUITE_CATEGORY[name]` key.
- Modifies: `main()` gains CLI args `--playwright-a11y`, `--semgrep`, `--trivy` (repeatable),
  `--pyright`; each wired through `build_simple_suite`. `--trivy`'s two files (backend + frontend)
  are concatenated into one `security_trivy` suite.

- [ ] **Step 1: Write the failing tests**

```python
def test_parse_sarif_maps_error_results_to_failed(tmp_path):
    sarif = {"runs": [{"results": [
        {"ruleId": "R1", "level": "error",
         "locations": [{"physicalLocation": {"artifactLocation": {"uri": "a.py"},
                                              "region": {"startLine": 10}}}]},
        {"ruleId": "R2", "level": "note",
         "locations": [{"physicalLocation": {"artifactLocation": {"uri": "b.py"},
                                              "region": {"startLine": 5}}}]},
    ]}]}
    path = tmp_path / "x.sarif"
    path.write_text(json.dumps(sarif))
    tests = parse_sarif(path)
    assert tests[0] == {"name": "R1 @ a.py:10", "status": "failed", "duration_s": 0.0}
    assert tests[1]["status"] == "skipped"

def test_parse_pyright_maps_error_severity_to_failed(tmp_path):
    report = {"generalDiagnostics": [
        {"rule": "reportGeneralTypeIssues", "severity": "error", "file": "x.py",
         "range": {"start": {"line": 9}}},
    ], "summary": {"errorCount": 1}}
    path = tmp_path / "pyright.json"
    path.write_text(json.dumps(report))
    tests = parse_pyright(path)
    assert tests[0]["status"] == "failed"
    assert tests[0]["name"] == "reportGeneralTypeIssues @ x.py:10"

def test_expected_suites_now_includes_security_and_typecheck_and_a11y():
    assert EXPECTED_SUITES == (
        "backend_pytest", "frontend_vitest", "frontend_playwright",
        "frontend_playwright_a11y", "security_semgrep", "security_trivy",
        "typecheck_pyright",
    )

def test_every_suite_carries_its_category():
    report = main_with_args(["--out", "-"])  # or call summarize()/main() per the file's own test convention
    for name, category in SUITE_CATEGORY.items():
        assert report["suites"][name]["category"] == category

def test_main_wires_new_suites_as_not_executed_when_absent(tmp_path):
    out = tmp_path / "execution.json"
    main_with_args(["--out", str(out)])
    report = json.loads(out.read_text())
    for name in ("frontend_playwright_a11y", "security_semgrep", "security_trivy", "typecheck_pyright"):
        assert report["suites"][name]["status"] == "not_executed"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run --project backend pytest scripts/qa/tests/ -v -k "sarif or pyright or expected_suites or category or wires_new_suites"`
Expected: FAIL.

- [ ] **Step 3: Implement `parse_sarif`, `parse_pyright`, `SUITE_CATEGORY`, extend `EXPECTED_SUITES` and `main()`**

Reuse `build_simple_suite`/`summarize`/`not_executed`/`errored` unchanged.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --project backend pytest scripts/qa/tests/ -v` — expect all PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/qa/aggregate_execution_report.py scripts/qa/tests/
git commit -m "feat(qa): ingest security/typecheck/a11y reports with explicit category tagging"
```

---

### Task 9: Escape HTML, render four separated category sections, and fix the defects-fetch gaps with real pagination

**Files:**
- Modify: `scripts/qa/render_dashboard.py`
- Create: `scripts/qa/fetch_all_issues.py`
- Create: `scripts/qa/tests/test_fetch_all_issues.py`
- Modify: `.github/workflows/ci.yml` (qa-report job)

**Interfaces:**
- Consumes: Task 8's `category` key on every suite.
- Produces (render_dashboard.py): four rendering functions —
  `render_test_section(suites: dict) -> str`, `render_security_section(suites: dict) -> str`,
  `render_typecheck_section(suites: dict) -> str`, `render_infra_failures_section(suites: dict) -> str`
  (the last filters `status in ("not_executed", "error")` across *all* suites regardless of
  category) — each built from the existing `render_suite_card` with `html.escape(str(x))` wrapped
  around every untrusted interpolation (test name, issue title/label, integrity-warning string,
  error message).
- Produces (`fetch_all_issues.py`): `fetch_all_issues(repo: str) -> list[dict]` — calls
  `gh api --paginate repos/{repo}/issues?state=all&per_page=100` (via `subprocess.run`, capturing
  stdout as NDJSON-per-page or using `--jq` to flatten), returns every issue (open + closed),
  with `pull_request` entries filtered out (the Issues REST endpoint includes PRs; this script's
  consumers want issues only). `main()` writes the full list to a `--out` JSON path. A failure of
  the underlying `gh api` call (non-zero exit) propagates as a real, loud failure — this script
  never silently returns an empty list on an execution error (only a genuinely empty repo returns
  `[]`, and only after the call itself succeeded).

- [ ] **Step 1: Write the failing tests**

```python
def test_render_suite_card_escapes_test_names():
    suite = {"status": "ok", "category": "test", "total": 1, "passed": 0, "failed": 1, "skipped": 0,
             "tests": [{"name": "<script>alert(1)</script>", "status": "failed", "duration_s": 0.1}]}
    html_out = render_suite_card("evil", suite)
    assert "<script>alert(1)</script>" not in html_out
    assert "&lt;script&gt;" in html_out

def test_render_defects_section_escapes_issue_titles():
    defects = [{"number": 1, "title": "<b>pwned</b>", "state": "open", "labels": []}]
    html_out = render_defects_section(defects, None)
    assert "<b>pwned</b>" not in html_out
    assert "&lt;b&gt;" in html_out

def test_render_infra_failures_section_pulls_from_every_category():
    suites = {
        "backend_pytest": {"status": "ok", "category": "test"},
        "security_semgrep": {"status": "error", "category": "security"},
        "typecheck_pyright": {"status": "not_executed", "category": "typecheck"},
    }
    html_out = render_infra_failures_section(suites)
    assert "security_semgrep" in html_out
    assert "typecheck_pyright" in html_out
    assert "backend_pytest" not in html_out

def test_fetch_all_issues_follows_pagination(monkeypatch):
    # Simulate gh api --paginate's NDJSON-per-object output across what
    # would be 3 pages at per_page=100 by stubbing subprocess.run — assert
    # fetch_all_issues returns every item, not just the first page's worth,
    # and that pull_request entries are filtered out.
    ...

def test_fetch_all_issues_raises_loudly_on_gh_failure(monkeypatch):
    # Stub subprocess.run to return a non-zero exit code; assert
    # fetch_all_issues raises (CalledProcessError or equivalent) rather
    # than returning [] — an execution failure must never look identical
    # to "this repo genuinely has zero issues."
    ...
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run --project backend pytest scripts/qa/tests/ -v -k "escapes or infra_failures or fetch_all_issues"`
Expected: FAIL.

- [ ] **Step 3: Add `import html` and wrap every untrusted interpolation in `render_dashboard.py`**

- [ ] **Step 4: Implement the four category-section render functions**

Each existing suite card keeps its current per-suite rendering (`render_suite_card`) but is now
grouped under one of four `<section>` headings ("Test Execution", "Security Findings", "Type
Diagnostics", "Infrastructure Failures") instead of one flat list.

- [ ] **Step 5: Implement `fetch_all_issues.py`**

- [ ] **Step 6: Run tests to verify they pass**

Run: `uv run --project backend pytest scripts/qa/tests/ -v` — expect all PASS.

- [ ] **Step 7: Replace the single-shot `gh issue list --limit 200` with the paginated script**

In the "Fetch DF defect backlog" step, replace:
```yaml
      - name: Fetch DF defect backlog
        continue-on-error: true
        env:
          GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: |
          gh issue list --state all --limit 200 \
            --json number,title,state,labels > defects.json
```
with a validated, non-masking equivalent calling the new script:
```yaml
      - name: Fetch complete DF defect backlog (paginated)
        env:
          GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: |
          python scripts/qa/fetch_all_issues.py --repo "${{ github.repository }}" --out defects.json
          python -c 'import json; data=json.load(open("defects.json")); assert isinstance(data, list)'
```
(No `continue-on-error` — per the Global Constraints "never mask" rule, a real fetch failure
(auth, rate-limit, API error) must fail this step loudly. `render_dashboard.py`'s own
"defects.json missing" banner remains the fallback for the separate, legitimate case of this step
never having run at all, e.g. a `workflow_dispatch` without `issues: read`.)

- [ ] **Step 8: Always pass `--defects` to the renderer**

Replace the `if [ -f defects.json ]; then ... else ... fi` conditional in "Render QA dashboard"
with an unconditional call — `render_dashboard.py`'s own `load_defects` already renders a clear
"file does not exist" banner when the fetch step failed before this task; now that the fetch step
itself fails the job loudly on error, this conditional was only ever masking that, not adding
value.

- [ ] **Step 9: Commit**

```bash
git add scripts/qa/render_dashboard.py scripts/qa/fetch_all_issues.py scripts/qa/tests/ .github/workflows/ci.yml
git commit -m "fix(qa): escape dashboard HTML, separate into 4 category sections, paginate defect fetch"
```

---

### Task 10: Wire the new report inputs into the qa-report CI job

**Files:**
- Modify: `.github/workflows/ci.yml` (qa-report job)

**Interfaces:**
- Consumes: Task 8's new `--semgrep`/`--trivy`/`--pyright`/`--playwright-a11y` flags.

- [ ] **Step 1: Grant the `qa-report` job permission to read other workflow runs**

Add `actions: read` to the job's `permissions:` block (needed for Step 3's cross-workflow lookup).

- [ ] **Step 2: Add `semgrep`/`trivy` to `needs:` and download their artifacts**

Add them to `needs: [backend-test-shards, frontend-test, e2e, semgrep, trivy]` and add two
`actions/download-artifact` steps pulling `semgrep-sarif`/`trivy-sarif` into `reports/`. These
keep `continue-on-error: true` for the documented, pre-existing reason (an upstream suite's own
report upload is itself non-blocking — same rationale already on the junit/vitest/playwright
downloads at `ci.yml:1108,1116,1123`) — but add one follow-up validation step after all five
downloads that checks every report file *that does exist* is non-empty and parses as valid
JSON/XML/SARIF, failing the job if a present-but-corrupt file is found (the one gap the existing
"missing is OK" rationale doesn't cover):
```yaml
      - name: Validate structure of any downloaded report that is present
        run: python scripts/qa/validate_present_reports.py reports/
```
(New tiny script: for each known filename pattern in `reports/`, if it exists, assert it parses;
if it doesn't exist, skip silently — missing is handled by the aggregator's `not_executed`, only
corruption is a hard failure here.)

- [ ] **Step 3: Fetch Pyright's report from the separate `static-analysis.yml` workflow**

Add a best-effort lookup step (this one case legitimately needs tolerance for "the other
workflow's run for this exact commit hasn't finished or never ran" — not an execution failure of
*this* job):
```yaml
      - name: Download Pyright report from static-analysis workflow (best-effort)
        env:
          GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: |
          run_id=$(gh run list --workflow static-analysis.yml --branch "${{ github.head_ref || github.ref_name }}" \
            --json databaseId,headSha --jq ".[] | select(.headSha==\"${{ github.sha }}\") | .databaseId" | head -1)
          if [ -n "$run_id" ]; then
            gh run download "$run_id" -n static-analysis-reports -D reports/
          else
            echo "No static-analysis run found for this commit yet — pyright will report not_executed"
          fi
```
(No blanket `continue-on-error` — the `if [ -n "$run_id" ]` branch is the explicit, legitimate
"not found yet" tolerance; a `gh` auth/API failure inside either branch still fails the step.)

- [ ] **Step 4: Pass the new flags to `aggregate_execution_report.py`**

Extend the aggregate step's command with
`--playwright-a11y reports/playwright-report-a11y.json --semgrep reports/semgrep.sarif
--trivy reports/trivy-backend.sarif --trivy reports/trivy-frontend.sarif --pyright reports/pyright.json`.

- [ ] **Step 5: Verify locally with synthetic inputs**

Run: `uv run --project backend python scripts/qa/aggregate_execution_report.py --playwright-a11y <fixture> --out /tmp/execution.json && cat /tmp/execution.json`
— confirm no crash and the new keys appear.

- [ ] **Step 6: Commit**

```bash
git add .github/workflows/ci.yml scripts/qa/validate_present_reports.py
git commit -m "ci(qa): feed security/typecheck/a11y reports into qa-report, validate presence"
```

---

## Phase P05 checkpoint

Report: tasks completed, commits, local-verification evidence (synthetic-input runs only — real
CI confirmation deferred to Task 17), outstanding items, confirmation to proceed to P06.

---

## Phase P06 — Hypothesis + CrossHair verification

### Task 11: Hypothesis property tests for currency and VAT-rate invariants

**Files:**
- Modify: `backend/pyproject.toml` (`[project.optional-dependencies].dev`)
- Create: `backend/tests/property/__init__.py`
- Create: `backend/tests/property/test_currency_invariants.py`
- Create: `backend/tests/property/test_vat_rate_invariants.py`

**Interfaces:**
- Consumes: `app.core.utils.currency.minor_unit(currency: str) -> Decimal` (existing,
  unmodified), `app.modules.catalog.schemas.VatTypeCreate` (existing, unmodified).

- [ ] **Step 1: Add `hypothesis` to backend dev dependencies, exact-pinned**

In `backend/pyproject.toml`'s `dev` list, add `"hypothesis==6.123.0",` (confirm the latest stable
release at implementation time and pin that exact version — do not use `>=`).

- [ ] **Step 2: Update the lockfile**

Run: `cd backend && uv lock` — commit the resulting `uv.lock` diff alongside `pyproject.toml`.

- [ ] **Step 3: Write the failing currency property test**

```python
from decimal import Decimal
from hypothesis import given, strategies as st
from app.core.utils.currency import minor_unit

KNOWN_CURRENCIES = ("USD", "EUR", "LBP", "KWD", "BHD", "OMR", "JPY")

@given(currency=st.sampled_from(KNOWN_CURRENCIES))
def test_minor_unit_is_always_a_positive_power_of_ten_fraction(currency):
    unit = minor_unit(currency)
    assert unit > 0
    n, scaled = 0, unit
    while scaled != scaled.to_integral_value() and n < 10:
        scaled *= 10
        n += 1
    assert scaled == 1
```

- [ ] **Step 4: Run to verify it currently passes**

Run: `uv run --project backend pytest backend/tests/property/test_currency_invariants.py -v`
Expected: PASS (this locks in an invariant that already holds; if it fails, STOP and report the
finding rather than touching `minor_unit` — that would violate the no-business-logic-repair rule).

- [ ] **Step 5: Write the VAT-rate property test**

```python
from decimal import Decimal
from hypothesis import given, strategies as st
from app.modules.catalog.schemas import VatTypeCreate

three_dp_rates = st.decimals(min_value=0, max_value=100, places=3, allow_nan=False, allow_infinity=False)

@given(rate=three_dp_rates)
def test_vat_rate_accepts_full_0_to_100_range_at_3_decimal_places(rate):
    assert VatTypeCreate(rate=rate).rate == rate

def test_vat_rate_boundary_100_is_accepted():
    assert VatTypeCreate(rate=Decimal("100")).rate == Decimal("100")

def test_vat_rate_boundary_0_is_accepted():
    assert VatTypeCreate(rate=Decimal("0")).rate == Decimal("0")
```

- [ ] **Step 6: Run to verify it passes**

Run: `uv run --project backend pytest backend/tests/property/test_vat_rate_invariants.py -v`
Expected: PASS (FIN-14's `Numeric(6,3)`/`max_digits=6` widening already fixed this boundary).

- [ ] **Step 7: Commit**

```bash
git add backend/pyproject.toml backend/uv.lock backend/tests/property/
git commit -m "test(property): lock in currency minor-unit and VAT-rate boundary invariants"
```

---

### Task 12: Hypothesis stateful test for the treatment reversal state machine (desired-behavior xfail)

**Files:**
- Create: `backend/tests/property/test_treatment_status_machine.py`

**Interfaces:**
- Consumes: `app.modules.odontogram.service.TreatmentService.{perform, reverse, delete}`
  (existing, unmodified), `app.modules.odontogram.models.Treatment.status` (existing values —
  confirm the exact enum/string values by reading the column definition before writing the test).

- [ ] **Step 1: Write the stateful test**

Using `hypothesis.stateful.RuleBasedStateMachine`, model one `Treatment` row through
`planned → performed → reversed`, with rules calling `perform`/`reverse`/`delete` and invariants:
- `reverse()` only ever succeeds when the current status is `performed`.
- `delete()` only ever succeeds when the current status is `planned`.
- `TreatmentReversal` row count for the treatment is always 0 or 1, never more.

- [ ] **Step 2: Write the xfail as the DESIRED behavior, not the current buggy one**

The documented gap is that `perform()` has no guard against being called on an already-`reversed`
treatment, and will silently flip it back to `performed`. The test must assert the **desired**
contract — that calling `perform()` on a `reversed` treatment either raises or leaves the status
unchanged at `reversed` — and mark it `xfail(strict=True)` because that desired assertion
currently fails (the real, current behavior wrongly lets the flip happen). This is the opposite of
asserting the current buggy value: an assertion of the current behavior would simply *pass*,
making `xfail` nonsensical (an `XPASS`, which `strict=True` turns into a hard failure for the
wrong reason). Written correctly:

```python
@pytest.mark.xfail(
    strict=True,
    reason="documented gap, odontogram/CLAUDE.md 'Known gap, not fixed here': "
           "perform() has no guard against being called on an already-reversed "
           "treatment — it currently flips status back to 'performed', which is "
           "undesired. This test asserts the DESIRED contract (status should stay "
           "'reversed', or perform() should raise) and is expected to fail against "
           "today's code; it must start passing, and only then be un-xfailed, once "
           "the gap is actually fixed (a separate, deferred business-logic change).",
)
async def test_perform_is_rejected_or_noop_after_reverse(db_session, test_clinic, ...):
    treatment = await _perform_and_reverse_a_treatment(db_session, test_clinic)
    with pytest.raises(Exception):  # narrow to the real exception type TreatmentService raises elsewhere, once confirmed by reading the module
        await TreatmentService.perform(db_session, treatment.id)
    await db_session.refresh(treatment)
    assert treatment.status == "reversed"
```

- [ ] **Step 3: Run the stateful test**

Run: `uv run --project backend pytest backend/tests/property/test_treatment_status_machine.py -v -k "not perform_is_rejected"`
Expected: PASS.

- [ ] **Step 4: Run the xfail reproduction**

Run: `uv run --project backend pytest backend/tests/property/test_treatment_status_machine.py -v -k perform_is_rejected`
Expected: `XFAIL` (strict — if it unexpectedly passes, the gap was fixed elsewhere and this
marker should be removed, not silenced).

- [ ] **Step 5: Mark the state-machine test as opt-in slow**

Add a `hypothesis_slow` marker (same shape as the existing `alembic_roundtrip` one in
`backend/pyproject.toml`) and apply it to the `RuleBasedStateMachine` test class. Leave it running
by default in CI for now — Task 17 can revisit if P10's full run shows it's too slow.

- [ ] **Step 6: Commit**

```bash
git add backend/tests/property/test_treatment_status_machine.py backend/pyproject.toml
git commit -m "test(property): stateful treatment-reversal invariants + desired-behavior xfail for the perform()-after-reverse gap"
```

---

### Task 13: CrossHair symbolic-execution check for the currency minor-unit function

**Files:**
- Create: `backend/tests/property/crosshair_contracts.py`
- Modify: `.github/workflows/static-analysis.yml` (new step in the existing `scan` job)

**Interfaces:**
- Consumes: `app.core.utils.currency.minor_unit` (existing, unmodified — contracts live in a
  separate wrapper file so `currency.py` itself is never touched).

- [ ] **Step 1: Write the contract wrapper**

```python
"""CrossHair contract wrappers — kept separate from app.core.utils.currency
so the QA-infrastructure program's "no business-logic repair" constraint
holds literally: the function under test is called, never edited."""

from decimal import Decimal

from app.core.utils.currency import minor_unit

_KNOWN = ("USD", "EUR", "LBP", "KWD", "BHD", "OMR", "JPY")


def minor_unit_contract(currency: str) -> Decimal:
    """
    pre: currency in _KNOWN
    post: __return__ > 0
    """
    return minor_unit(currency)
```

- [ ] **Step 2: Add CrossHair to backend dev dependencies, exact-pinned, and update the lockfile**

Add `"crosshair-tool==0.0.90",` (confirm the latest stable release and pin exactly) to
`backend/pyproject.toml`'s `dev` list; run `cd backend && uv lock`; commit both together later.

- [ ] **Step 3: Run CrossHair locally to confirm it passes**

Run: `cd backend && uv run crosshair check tests/property/crosshair_contracts.py --per_condition_timeout=30`
Expected: no counterexample found.

- [ ] **Step 4: Add a validated, non-masking report-only CrossHair step to `static-analysis.yml`**

Mirror the Pyright step's exact pattern (pinned version, capture exit code, `case` allow-list,
validate report structure) rather than `continue-on-error: true`:
```yaml
      - name: Install CrossHair
        run: python -m pip install crosshair-tool==0.0.90
      - name: Run CrossHair contract checks (report-only, execution-failures still fail the step)
        working-directory: backend
        run: |
          status=0
          crosshair check tests/property/crosshair_contracts.py \
            --per_condition_timeout=30 --report_all > ../static-reports/crosshair.txt || status=$?
          echo "CrossHair exit: $status" >> "$GITHUB_STEP_SUMMARY"
          test -s ../static-reports/crosshair.txt
          case "$status" in
            0|1) ;;  # 0 = no counterexamples, 1 = counterexamples found (a finding, not a crash)
            *) exit "$status" ;;  # anything else (bad import, timeout crash, etc.) is a real failure
          esac
```

- [ ] **Step 5: Commit**

```bash
git add backend/tests/property/crosshair_contracts.py backend/pyproject.toml backend/uv.lock .github/workflows/static-analysis.yml
git commit -m "ci: add a validated, non-masking report-only CrossHair check for currency minor_unit's contract"
```

---

## Phase P06 checkpoint

Report: tasks completed, commits, local-verification evidence, the xfail test's correctness
(desired-behavior assertion, confirmed XFAIL not XPASS), outstanding items, confirmation to
proceed to P07.

---

## Phase P07 — Schemathesis API contract testing

### Task 14: Schemathesis contract-fuzzing job against an isolated, masked, offline test backend

**Files:**
- Create: `.github/workflows/api-contract.yml`
- Create: `backend/scripts/qa/schemathesis_auth.py`

**Interfaces:**
- Consumes: the backend's own `/openapi.json` and a dedicated test-only seeded admin account
  against the already-isolated `db_test` service — never `db`.

- [ ] **Step 1: Write the auth-token helper, with masking**

```python
"""Logs into a dedicated test-only seeded admin on db_test and prints a bearer
token for Schemathesis's -H flag. Exits non-zero (loud failure) if login fails —
distinct from "the API under test has a real bug". Never prints the password."""
import sys
import httpx

def get_token(base_url: str, email: str, password: str) -> str:
    resp = httpx.post(f"{base_url}/api/v1/auth/login", json={"email": email, "password": password})
    resp.raise_for_status()
    return resp.json()["access_token"]

if __name__ == "__main__":
    token = get_token(sys.argv[1], sys.argv[2], sys.argv[3])
    print(token)
```
(Confirm the exact login request/response shape against `backend/app/core/auth/router.py` before
finalizing.)

- [ ] **Step 2: Write the new workflow — isolated DB, masked credentials, telemetry disabled**

Model the "bring up backend against `db_test`, seed demo data" steps on the `e2e` job's existing
equivalent (reuse `./scripts/reset-db.sh`/`./scripts/seed-demo.sh` or their CI-equivalent steps —
do not duplicate that logic differently). After the backend is up and seeded against `db_test`:
```yaml
      - name: Install Schemathesis (pinned)
        run: python -m pip install schemathesis==3.39.9
      - name: Get auth token and mask it
        id: auth
        env:
          TEST_ADMIN_EMAIL: ${{ secrets.SCHEMATHESIS_TEST_ADMIN_EMAIL }}
          TEST_ADMIN_PASSWORD: ${{ secrets.SCHEMATHESIS_TEST_ADMIN_PASSWORD }}
        run: |
          token=$(python backend/scripts/qa/schemathesis_auth.py http://localhost:8000 "$TEST_ADMIN_EMAIL" "$TEST_ADMIN_PASSWORD")
          echo "::add-mask::$token"
          echo "token=$token" >> "$GITHUB_OUTPUT"
      - name: Run Schemathesis (report-only findings, execution failures still fail the step)
        env:
          SCHEMATHESIS_HYPOTHESIS_DATABASE: "none"
        run: |
          status=0
          schemathesis run http://localhost:8000/openapi.json \
            -H "Authorization: Bearer ${{ steps.auth.outputs.token }}" \
            --checks not_a_server_error --checks status_code_conformance --checks response_schema_conformance \
            --hypothesis-max-examples=20 \
            --junit-xml=schemathesis-report.xml || status=$?
          test -s schemathesis-report.xml
          python -c 'import xml.etree.ElementTree as ET; ET.parse("schemathesis-report.xml")'
          case "$status" in
            0|1) ;;  # 1 = checks found violations, a finding not a crash
            *) exit "$status" ;;
          esac
      - uses: actions/upload-artifact@v5
        if: always()
        with:
          name: schemathesis-report
          path: schemathesis-report.xml
          retention-days: 14
```
No `--report` flag anywhere (would upload results to Schemathesis.io's cloud service — explicitly
disallowed by the isolation requirement). `SCHEMATHESIS_HYPOTHESIS_DATABASE=none` disables
Schemathesis's local example-replay database so no state leaks between runs. Credentials come
from dedicated `SCHEMATHESIS_TEST_ADMIN_*` repository secrets (a test-only account, not the shared
demo admin), never hardcoded, and the derived bearer token is explicitly masked before it can
appear in any log line.
Triggers: same `pull_request`/`push` shape as `static-analysis.yml`, scoped to `paths: ['backend/**']`.

- [ ] **Step 3: Confirm the workflow's DB connection env vars target `db_test`**

Review against `ci.yml`'s `backend-test` job's own `db_test` connection pattern — must not be the
`db` service.

- [ ] **Step 4: Note the dedicated test secrets as a setup requirement, not create them**

Creating/rotating repository secrets is a repository-security action requiring the user's
approval (Global Constraints) — this task adds the workflow referencing
`SCHEMATHESIS_TEST_ADMIN_EMAIL`/`SCHEMATHESIS_TEST_ADMIN_PASSWORD`, and Task 17's P10 checkpoint
flags their creation as an explicit action required from the repository owner before this
workflow can run successfully in the cloud.

- [ ] **Step 5: Commit**

```bash
git add .github/workflows/api-contract.yml backend/scripts/qa/schemathesis_auth.py
git commit -m "ci: add report-only Schemathesis API contract testing, isolated/masked/offline"
```

---

## Phase P07 checkpoint

Report: task completed, commit, the new-secrets requirement flagged for the repository owner,
outstanding items, confirmation to proceed to P08.

---

## Phase P08 — Knip frontend dependency analysis

### Task 15: Nuxt-aware Knip configuration + validated report-only CI job

**Files:**
- Create: `frontend/knip.json`
- Modify: `frontend/package.json`, `frontend/package-lock.json` (add pinned `knip` devDependency)
- Create: `.github/workflows/frontend-unused-code.yml`

**Interfaces:** none (report-only, no other task depends on its output).

- [ ] **Step 1: Install Knip at an exact pinned version and run it unconfigured first**

Run: `cd frontend && npm install --save-dev --save-exact knip@5.* ` (resolve and pin the exact
patch version npm installs; do not leave a caret range) `&& npx knip`
Expected: a large, noisy finding list dominated by Nuxt auto-import false positives.

- [ ] **Step 2: Write `frontend/knip.json` using Knip's built-in Nuxt plugin**

Configure `entry`/`project` globs covering `app/**` plus every `module_layers/*` directory (read
the existing modules-manifest glob first to mirror exactly which directories count as layers).
Rely on Knip's Nuxt plugin to recognize `#imports`/auto-registered composables/components.

- [ ] **Step 3: Re-run and confirm the finding count is small and plausible**

Run: `cd frontend && npx knip` — spot-check 2-3 reported "unused" items by hand. If still noisy,
adjust `knip.json` before proceeding.

- [ ] **Step 4: Add the `"knip"` npm script**

In `frontend/package.json`'s `scripts`, add `"knip": "knip"`.

- [ ] **Step 5: Add a validated, non-masking report-only CI job**

```yaml
      - name: Run Knip (report-only findings, execution failures still fail the step)
        run: |
          status=0
          npx knip --reporter json > knip-report.json || status=$?
          python3 -c 'import json; data=json.load(open("knip-report.json")); assert isinstance(data, dict)'
          case "$status" in
            0|1) ;;  # 1 = knip found unused code, a finding not a crash
            *) exit "$status" ;;
          esac
```
New `.github/workflows/frontend-unused-code.yml`, triggers on `paths: ['frontend/**']`, uploads
`knip-report.json` as an artifact.

- [ ] **Step 6: Commit**

```bash
git add frontend/knip.json frontend/package.json frontend/package-lock.json .github/workflows/frontend-unused-code.yml
git commit -m "ci: add Nuxt-aware Knip dependency/dead-code analysis, pinned and validated"
```

---

## Phase P08 checkpoint

Report: task completed, commit, Knip finding-count sanity check results, outstanding items,
confirmation to proceed to P09.

---

## Phase P09 — GitHub defect reconciliation

### Task 16: Defect reconciliation script — duplicate detection + evidence-based test-coverage cross-reference

**Files:**
- Create: `scripts/qa/reconcile_defects.py`
- Create: `scripts/qa/tests/test_reconcile_defects.py`
- Modify: `.github/workflows/ci.yml` (qa-report job)

**Interfaces:**
- Consumes: `fetch_all_issues.py`'s (Task 9) full, paginated issue list — extend its `--json`-
  equivalent field coverage to include `body` (needed for DF-code extraction), by adding a
  `--include-body` flag to `fetch_all_issues.py` reused here, not a second fetch mechanism.
- Produces: `extract_df_code(title: str) -> str | None`.
- Produces: `find_duplicate_groups(issues: list[dict]) -> list[list[int]]`.
- Produces: `cross_reference_test_coverage(issues: list[dict], repo_root: Path) -> dict[int, list[str]]`
  — greps `backend/tests/` and `frontend/tests/` for the literal string `GitHub #<number>`; an
  empty list means "no regression test found referencing this issue yet" — this is the
  evidence-based reconciliation the spec asks for: every duplicate-group and every
  no-test-found claim must be traceable back to the literal grep match or DF-code match that
  produced it, never inferred.
- Produces: `main()` writes `defect-reconciliation.json` with
  `{"duplicate_groups": [...], "issues_without_tests": [...], "evidence": {...}}` — the `evidence`
  key records, per duplicate group and per no-test-found issue, exactly which strings/files
  justified the classification.

- [ ] **Step 1: Write the failing tests**

```python
def test_extract_df_code_matches_the_real_title_convention():
    assert extract_df_code("[DF-09 · CUR-DB] Payment storage is limited to two decimals") == "DF-09"
    assert extract_df_code("A title with no DF code") is None

def test_find_duplicate_groups_groups_by_shared_df_code():
    issues = [
        {"number": 1, "title": "[DF-09 · X] a"},
        {"number": 2, "title": "[DF-09 · X] a, reopened"},
        {"number": 3, "title": "[DF-10 · Y] b"},
    ]
    groups = find_duplicate_groups(issues)
    assert [1, 2] in groups or [2, 1] in groups
    assert [3] not in [g for g in groups if len(g) > 1]

def test_cross_reference_test_coverage_finds_a_real_match_with_evidence(tmp_path):
    (tmp_path / "backend" / "tests").mkdir(parents=True)
    f = tmp_path / "backend" / "tests" / "test_x.py"
    f.write_text("# GitHub #107 (DF-106): ...")
    result = cross_reference_test_coverage([{"number": 107, "title": "x"}], tmp_path)
    assert str(f.relative_to(tmp_path)) in result[107]

def test_cross_reference_test_coverage_reports_empty_list_when_no_test_found(tmp_path):
    (tmp_path / "backend" / "tests").mkdir(parents=True)
    result = cross_reference_test_coverage([{"number": 999999, "title": "x"}], tmp_path)
    assert result[999999] == []

def test_main_output_includes_evidence_for_every_duplicate_group(tmp_path):
    # Write a small defects.json fixture with one duplicate pair, run
    # main(), assert defect-reconciliation.json's "evidence" key names the
    # shared DF-code that justified grouping issues 1 and 2.
    ...
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run --project backend pytest scripts/qa/tests/test_reconcile_defects.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement the four functions and `main()` per the Interfaces block above**

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --project backend pytest scripts/qa/tests/test_reconcile_defects.py -v` — PASS.

- [ ] **Step 5: Wire into the qa-report job**

```yaml
      - name: Reconcile defects (duplicates + evidence-based test-coverage cross-reference)
        run: |
          python scripts/qa/fetch_all_issues.py --repo "${{ github.repository }}" --include-body --out defects-with-body.json
          python scripts/qa/reconcile_defects.py --defects defects-with-body.json --repo-root . --out defect-reconciliation.json
          python -c 'import json; d=json.load(open("defect-reconciliation.json")); assert "evidence" in d'
      - uses: actions/upload-artifact@v5
        if: always()
        with:
          name: defect-reconciliation
          path: defect-reconciliation.json
          retention-days: 90
```
(No `continue-on-error` — both scripts already raise loudly on genuine execution failure per
their own designs; a real fetch/reconcile failure must fail this step.)

- [ ] **Step 6: Commit**

```bash
git add scripts/qa/reconcile_defects.py scripts/qa/tests/test_reconcile_defects.py scripts/qa/fetch_all_issues.py .github/workflows/ci.yml
git commit -m "feat(qa): evidence-based defect duplicate-detection and test-coverage cross-reference"
```

---

## Phase P09 checkpoint

Report: task completed, commit, a sample of the evidence-based reconciliation output against the
real current issue backlog (local run), outstanding items, confirmation to proceed to P10.

---

## Phase P10 — Full execution, cloud validation, repository-governance verification, and final acceptance report

### Task 17: Push, watch every workflow run, verify repository governance, classify every remaining failure, and write the acceptance report

**Files:**
- Create: `docs/technical/2026-12-19-qa-infrastructure-acceptance-report.md`
- Modify: `docs/technical/qa-known-application-defects.md` (append any further findings)

**Interfaces:** consumes every artifact produced by Tasks 1-16.

- [ ] **Step 1: STOP — request explicit approval to push**

Per the "accumulate, push once at the end" decision and the Global Constraints approval gate,
present the full commit list (`git log --oneline origin/engineering/qa-infrastructure..HEAD`) and
wait for explicit approval before pushing anything.

- [ ] **Step 2 (gated): Push the branch**

`git push origin engineering/qa-infrastructure` — fast-forward only, this extends PR #201, does
not merge it.

- [ ] **Step 3: Watch every workflow run to completion**

Run: `gh pr checks 201 --watch` (or `gh run watch` per run) until every job in `ci.yml`,
`static-analysis.yml`, `api-contract.yml`, and `frontend-unused-code.yml` has finished.

- [ ] **Step 4: Download and inspect every artifact**

For each: `qa-dashboard`, `execution-report`, `defect-reconciliation`, `static-analysis-reports`
(now including `crosshair.txt`), `schemathesis-report` (note if it never ran due to the Task 14
secrets gap — see Step 7), `frontend-unused-code`'s knip report — download via `gh run download`
and open the dashboard HTML directly to confirm the four category sections render correctly and
no raw `<`/`&` leaks through.

- [ ] **Step 5: Classify every remaining backend/frontend/e2e failure**

For any test still red after all of the above, classify each as **application defect** / **test
defect** / **dependency problem** / **infra failure**, reproducing directly and reading the actual
failing assertion — never assuming. Per the "never stop on an application defect" rule: append
each application defect to `docs/technical/qa-known-application-defects.md` with evidence and
keep going; fix test-defect/infra-defect findings directly in this same task (both are in-scope
QA-infra work) following TDD (failing-reproduction commit, then fix, then green).

- [ ] **Step 6: Verify repository governance — branch protection, rulesets, workflow permissions, release gates, third-party integrations**

Read-only verification, report findings (do not change any of these without separate explicit
approval, per Global Constraints):
```bash
gh api repos/jadh1/dentalsystem/branches/main/protection 2>&1
gh api repos/jadh1/dentalsystem/rulesets 2>&1
gh api repos/jadh1/dentalsystem/actions/permissions 2>&1
gh api repos/jadh1/dentalsystem/actions/permissions/workflow 2>&1
gh api repos/jadh1/dentalsystem/hooks 2>&1
gh api repos/jadh1/dentalsystem/installations 2>&1 || true   # may 404 depending on token scope — note, don't treat as a hard failure
```
Review `.github/workflows/release.yml`'s own gating conditions (what must be true before a release
job runs) against what's actually enforced. Record findings in the acceptance report's "actions
required from the repository owner" section — e.g. if branch protection doesn't require the new
`qa-report`/`api-contract`/`frontend-unused-code` jobs as required status checks, that's a
recommendation for the owner to add, not something this task changes unilaterally.

- [ ] **Step 7: Write the final acceptance report**

`docs/technical/2026-12-19-qa-infrastructure-acceptance-report.md`, covering:
- Every implemented component, linked to its task above.
- Execution evidence: the real workflow run URLs from Step 3, artifact links from Step 4.
- The four-category breakdown (test/security/typecheck/infra-failures) as it actually rendered.
- Remaining application defects (`qa-known-application-defects.md`'s full list).
- External authorization blockers: Task 6's npm-audit-exception approval status; Task 14's
  `SCHEMATHESIS_TEST_ADMIN_*` secrets (not yet created — owner action required); any branch-
  protection/ruleset gaps from Step 6 (owner decision, not auto-applied); PR #201/this branch's
  merge itself (explicitly not done by this plan).
- Actions required from the repository owner, as a concrete checklist.

- [ ] **Step 8: Commit**

```bash
git add docs/technical/2026-12-19-qa-infrastructure-acceptance-report.md docs/technical/qa-known-application-defects.md
git commit -m "docs: QA infrastructure completion acceptance report"
```

- [ ] **Step 9 (gated, only if Step 8 added new commits): push again, with approval**

---

## Phase P10 / final checkpoint

Report: push status, every workflow's real pass/fail result with run URLs, the governance-
verification findings, the complete application-defect list, and the full checklist of actions
required from the repository owner. This is the plan's final deliverable.
