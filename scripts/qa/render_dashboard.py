#!/usr/bin/env python3
"""Render a static, self-contained QA dashboard from one or more execution.json files.

Design constraints (QA Assessment §5/§6): lightweight and self-hosted — a single HTML
file with the data inlined, no server, no CDN, no database. Opens directly in a browser
or downloads as a CI artifact.

A missing or unparseable input is never silently treated as "zero tests" — it's surfaced
as an explicit error in the `load_errors` list, which the page renders as a visible
warning banner rather than hiding it inside an empty-looking table.

Usage:
    python scripts/qa/render_dashboard.py --execution execution.json --out qa-dashboard.html
    python scripts/qa/render_dashboard.py --execution-dir reports/history --out qa-dashboard.html
    python scripts/qa/render_dashboard.py --execution execution.json --defects defects.json --out qa-dashboard.html
"""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
from string import Template
from typing import Any


def esc(value: Any) -> str:
    """Escapes any value that may originate from a test name, issue title,
    evidence path, or error message before it is interpolated into HTML —
    every one of those is untrusted content (a test file, a GitHub issue
    title, a scanner's own message), never a trusted literal."""
    return html.escape(str(value))


def load_execution_files(paths: list[Path]) -> tuple[list[dict[str, Any]], list[str]]:
    runs: list[dict[str, Any]] = []
    errors: list[str] = []
    for path in paths:
        if not path.exists():
            errors.append(f"{path}: file does not exist")
            continue
        try:
            data = json.loads(path.read_text())
        except json.JSONDecodeError as exc:
            errors.append(f"{path}: invalid JSON ({exc})")
            continue
        if "totals" not in data or "suites" not in data:
            errors.append(f"{path}: missing 'totals' or 'suites' key — not a valid execution.json")
            continue
        data["_source_file"] = str(path)
        runs.append(data)
    # Oldest first, so the trend reads left-to-right chronologically. run_id is a
    # GitHub Actions run id (monotonically increasing) when present; falls back to
    # filename order for local multi-file runs that don't have one.
    runs.sort(key=lambda r: str(r.get("run_id", "")))
    return runs, errors


def load_defects(path: Path | None) -> tuple[list[dict[str, Any]], str | None]:
    if path is None:
        return [], None
    if not path.exists():
        return [], f"{path}: file does not exist"
    try:
        return json.loads(path.read_text()), None
    except json.JSONDecodeError as exc:
        return [], f"{path}: invalid JSON ({exc})"


PAGE_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>DentisFlow QA Dashboard</title>
<style>
  :root {
    --bg: #f3f5f1; --surface: #ffffff; --surface-2: #eaede7; --line: #d4d9d0;
    --ink: #1a211d; --ink-soft: #4d5750; --ink-faint: #76817a;
    --accent: #1c6e8c; --good: #2f7a3d; --good-soft: #e3efe2;
    --warn: #9a6b17; --warn-soft: #f3ead2; --crit: #ab3a2e; --crit-soft: #f6e2de;
    --mute: #6b6f68; --mute-soft: #eceeea;
  }
  @media (prefers-color-scheme: dark) {
    :root:not([data-theme="light"]) {
      --bg: #121613; --surface: #191f1b; --surface-2: #1f261f; --line: #2c342c;
      --ink: #e8ece6; --ink-soft: #b7bfb6; --ink-faint: #868f85;
      --accent: #5fb0cf; --good: #6fbd77; --good-soft: #152419;
      --warn: #d8b25c; --warn-soft: #2a2213; --crit: #e2847a; --crit-soft: #2a1715;
      --mute: #9aa298; --mute-soft: #1e231e;
    }
  }
  :root[data-theme="dark"] {
    --bg: #121613; --surface: #191f1b; --surface-2: #1f261f; --line: #2c342c;
    --ink: #e8ece6; --ink-soft: #b7bfb6; --ink-faint: #868f85;
    --accent: #5fb0cf; --good: #6fbd77; --good-soft: #152419;
    --warn: #d8b25c; --warn-soft: #2a2213; --crit: #e2847a; --crit-soft: #2a1715;
    --mute: #9aa298; --mute-soft: #1e231e;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; background: var(--bg); color: var(--ink);
    font-family: -apple-system, "Segoe UI", Helvetica, Arial, sans-serif;
    font-size: 15px; line-height: 1.5;
  }
  main { max-width: 1100px; margin: 0 auto; padding: 32px 24px 80px; }
  h1 { font-size: 1.6rem; margin: 0 0 4px; }
  .meta { color: var(--ink-faint); font-size: 0.85rem; margin-bottom: 24px; }
  .banner {
    background: var(--warn-soft); color: var(--warn); border: 1px solid var(--warn);
    border-radius: 8px; padding: 12px 16px; margin-bottom: 20px; font-size: 0.88rem;
  }
  .banner.crit { background: var(--crit-soft); color: var(--crit); border-color: var(--crit); }
  .summary { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin-bottom: 28px; }
  .tile {
    background: var(--surface); border: 1px solid var(--line); border-radius: 10px;
    padding: 14px 16px;
  }
  .tile .n { font-family: ui-monospace, monospace; font-size: 1.6rem; font-weight: 700; display: block; }
  .tile .l { font-size: 0.72rem; color: var(--ink-faint); text-transform: uppercase; letter-spacing: 0.4px; }
  .tile.pass .n { color: var(--good); }
  .tile.fail .n { color: var(--crit); }
  .tile.skip .n { color: var(--warn); }
  h2 { font-size: 1.15rem; margin: 32px 0 12px; }
  .suite-card {
    background: var(--surface); border: 1px solid var(--line); border-radius: 10px;
    margin-bottom: 16px; overflow: hidden;
  }
  .suite-head {
    display: flex; justify-content: space-between; align-items: center;
    padding: 12px 16px; background: var(--surface-2); cursor: pointer;
  }
  .suite-head h3 { margin: 0; font-size: 0.95rem; }
  .chip {
    display: inline-flex; align-items: center; gap: 5px; font-size: 0.72rem;
    font-weight: 600; padding: 2px 9px; border-radius: 999px; text-transform: uppercase;
  }
  .chip.good { background: var(--good-soft); color: var(--good); }
  .chip.crit { background: var(--crit-soft); color: var(--crit); }
  .chip.mute { background: var(--mute-soft); color: var(--mute); }
  .chip.warn { background: var(--warn-soft); color: var(--warn); }
  table { border-collapse: collapse; width: 100%; font-size: 0.85rem; }
  thead th {
    text-align: left; padding: 8px 16px; font-size: 0.7rem; text-transform: uppercase;
    color: var(--ink-faint); border-bottom: 1px solid var(--line);
  }
  tbody td { padding: 7px 16px; border-bottom: 1px solid var(--line); }
  tbody tr:last-child td { border-bottom: none; }
  .status-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 6px; }
  .status-dot.passed { background: var(--good); }
  .status-dot.failed { background: var(--crit); }
  .status-dot.skipped { background: var(--warn); }
  .evidence { font-size: 0.78rem; color: var(--ink-faint); font-family: ui-monospace, monospace; }
  .empty-state { padding: 24px; text-align: center; color: var(--ink-faint); }
  .trend-table td, .trend-table th { text-align: center; }
  .trend-table td:first-child, .trend-table th:first-child { text-align: left; }
  details > summary { list-style: none; cursor: pointer; }
  details > summary::-webkit-details-marker { display: none; }
</style>
</head>
<body>
<main>
  <h1>DentisFlow QA Dashboard</h1>
  <p class="meta">Generated from $num_runs execution report(s). Latest: commit <code>$commit</code>, branch <code>$branch</code>, run <code>$run_id</code>, environment <code>$environment</code>, recorded <code>$timestamp</code>.</p>

  $error_banner
  $integrity_banner

  <div class="summary">
    <div class="tile"><span class="n">$total</span><span class="l">Total tests</span></div>
    <div class="tile pass"><span class="n">$passed</span><span class="l">Passed</span></div>
    <div class="tile fail"><span class="n">$failed</span><span class="l">Failed</span></div>
    <div class="tile skip"><span class="n">$skipped</span><span class="l">Skipped</span></div>
  </div>

  $test_section
  $security_section
  $typecheck_section
  $infra_failures_section

  <h2>Execution history ($num_runs run$plural)</h2>
  $history_table

  $defects_section
</main>
</body>
</html>
"""


def render_suite_card(name: str, suite: dict[str, Any]) -> str:
    status = suite.get("status", "ok" if suite.get("total", 0) else "empty")

    # A suite that never ran, or whose report couldn't be read, is never
    # rendered as if it passed — each gets its own unmistakable state,
    # never folded into the passing-tests count or a green chip.
    if status == "not_executed":
        return f"""
        <details class="suite-card">
          <summary class="suite-head">
            <h3>{esc(name)} &mdash; NOT EXECUTED</h3>
            <span class="chip mute">not executed</span>
          </summary>
          <div class="empty-state">No report was provided for this suite in this run — it did not run, or its job failed before producing one. This is not the same as zero failures.</div>
        </details>
        """
    if status == "error":
        return f"""
        <details class="suite-card" open>
          <summary class="suite-head">
            <h3>{esc(name)} &mdash; REPORT UNREADABLE</h3>
            <span class="chip crit">error</span>
          </summary>
          <div class="empty-state">{esc(suite.get("error", "unknown error"))}</div>
        </details>
        """

    total, passed, failed, skipped = (
        suite.get("total", 0),
        suite.get("passed", 0),
        suite.get("failed", 0),
        suite.get("skipped", 0),
    )

    if status == "empty":
        return f"""
        <details class="suite-card">
          <summary class="suite-head">
            <h3>{esc(name)} &mdash; ran, 0 tests recorded</h3>
            <span class="chip mute">empty</span>
          </summary>
          <div class="empty-state">The suite's report was found and parsed successfully but contained no test records.</div>
        </details>
        """

    # GitHub #134 (DF-130): a runner-level error (a crashed Vitest file, an
    # interrupted Playwright run, a global setup failure) is reported
    # alongside whatever real per-test results the suite still has — never
    # silently absorbed into a plain "passing" chip just because no
    # individual test recorded it. This chip takes priority over "failing"
    # too: an incomplete run is a distinct, worse signal than "something I
    # can fully see failed."
    errors = suite.get("errors") or []
    if status == "incomplete":
        chip = '<span class="chip warn">incomplete</span>'
    elif failed:
        chip = '<span class="chip crit">failing</span>'
    else:
        chip = '<span class="chip good">passing</span>'
    errors_banner = ""
    if errors:
        items = "".join(f"<li>{esc(e)}</li>" for e in errors)
        errors_banner = (
            f'<div class="banner crit"><b>{len(errors)} runner-level error(s)</b> — '
            f"outside any individual test; the counts above only reflect tests that "
            f"actually ran:<ul>{items}</ul></div>"
        )
    rows = []
    for t in suite.get("tests", []):
        evidence = t.get("evidence") or []
        evidence_html = (
            "".join(f'<div class="evidence">{esc(e)}</div>' for e in evidence)
            if evidence
            else "&mdash;"
        )
        retries = t.get("retries", 0)
        retry_note = f' <span class="chip mute">retried {retries}x</span>' if retries else ""
        rows.append(
            f'<tr><td><span class="status-dot {esc(t["status"])}"></span>{esc(t["name"])}{retry_note}</td>'
            f'<td>{esc(t["status"])}</td><td>{t.get("duration_s", 0):.2f}s</td>'
            f"<td>{evidence_html}</td></tr>"
        )
    table = (
        '<table><thead><tr><th>Test</th><th>Status</th><th>Duration</th><th>Evidence</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table>"
        if rows
        else '<div class="empty-state">No individual test records in this report.</div>'
    )
    return f"""
    <details class="suite-card" open>
      <summary class="suite-head">
        <h3>{esc(name)} &mdash; {passed}/{total} passed, {failed} failed, {skipped} skipped</h3>
        {chip}
      </summary>
      {errors_banner}
      {table}
    </details>
    """


def render_test_section(suites: dict[str, Any]) -> str:
    """Suites in the "test" domain — pass/fail execution statistics,
    including axe-core a11y (still a pass/fail test assertion via
    Playwright, not a fourth parallel domain)."""
    cards = "".join(
        render_suite_card(name, suite) for name, suite in suites.items() if suite.get("category") == "test"
    )
    if not cards:
        return ""
    return f"<h2>Test Execution</h2>{cards}"


def render_security_section(suites: dict[str, Any]) -> str:
    """Suites in the "security" domain — SARIF findings (Semgrep, Trivy)."""
    cards = "".join(
        render_suite_card(name, suite)
        for name, suite in suites.items()
        if suite.get("category") == "security"
    )
    if not cards:
        return ""
    return f"<h2>Security Findings</h2>{cards}"


def render_typecheck_section(suites: dict[str, Any]) -> str:
    """Suites in the "typecheck" domain — Pyright diagnostics."""
    cards = "".join(
        render_suite_card(name, suite)
        for name, suite in suites.items()
        if suite.get("category") == "typecheck"
    )
    if not cards:
        return ""
    return f"<h2>Type Diagnostics</h2>{cards}"


def render_infra_failures_section(suites: dict[str, Any]) -> str:
    """Cross-cutting view: any suite, from any domain, whose own execution
    broke (`not_executed`/`error`) — not a fifth parallel domain, a filter
    across the other three. A successful dashboard build must never be
    read as proof the underlying tests passed: this section exists so a
    suite that silently never ran, or whose report was unreadable, stays
    visible even if a reader only skims the three domain sections above."""
    broken = {
        name: suite for name, suite in suites.items() if suite.get("status") in ("not_executed", "error")
    }
    if not broken:
        return ""
    rows = []
    for name, suite in broken.items():
        status = suite.get("status")
        detail = esc(suite.get("error", "")) if status == "error" else "no report was produced"
        rows.append(
            f"<tr><td>{esc(name)}</td><td>{esc(suite.get('category', '?'))}</td>"
            f"<td>{esc(status)}</td><td>{detail}</td></tr>"
        )
    return (
        "<h2>Infrastructure Failures</h2>"
        '<div class="banner crit">These suites never produced usable results this run — '
        "absence here is not the same as a clean pass.</div>"
        '<table><thead><tr><th>Suite</th><th>Category</th><th>Status</th><th>Detail</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def render_history_table(runs: list[dict[str, Any]]) -> str:
    if not runs:
        return '<div class="empty-state">No execution history available — this is the first recorded run, or no valid execution.json files were found.</div>'
    rows = []
    for r in runs:
        t = r["totals"]
        rows.append(
            f"<tr><td>{esc(r.get('run_id', '?'))}</td><td><code>{esc(str(r.get('commit', '?'))[:10])}</code></td>"
            f"<td>{t.get('total', 0)}</td><td>{t.get('passed', 0)}</td>"
            f"<td>{t.get('failed', 0)}</td><td>{t.get('skipped', 0)}</td></tr>"
        )
    return (
        '<table class="trend-table"><thead><tr><th>Run</th><th>Commit</th><th>Total</th>'
        f"<th>Passed</th><th>Failed</th><th>Skipped</th></tr></thead><tbody>{''.join(rows)}</tbody></table>"
    )


def render_defects_section(defects: list[dict[str, Any]], defects_error: str | None) -> str:
    if defects_error:
        return f'<h2>Defects</h2><div class="banner crit">Could not load defects: {esc(defects_error)}</div>'
    if not defects:
        return ""
    rows = []
    for d in defects:
        labels = ", ".join(esc(l.get("name", "")) for l in d.get("labels", []))
        rows.append(
            f"<tr><td>#{esc(d.get('number'))}</td><td>{esc(d.get('title', ''))}</td>"
            f"<td>{esc(d.get('state', ''))}</td><td>{labels}</td></tr>"
        )
    return (
        "<h2>Defects (DF backlog)</h2>"
        '<table><thead><tr><th>#</th><th>Title</th><th>State</th><th>Labels</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execution", action="append", default=[], help="execution.json path (repeatable)")
    parser.add_argument("--execution-dir", help="directory of execution*.json files (history)")
    parser.add_argument("--defects", help="JSON file from `gh issue list --json number,title,state,labels`")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    paths = [Path(p) for p in args.execution]
    if args.execution_dir:
        paths.extend(sorted(Path(args.execution_dir).glob("execution*.json")))

    if not paths:
        raise SystemExit("No --execution or --execution-dir given — nothing to render.")

    runs, load_errors = load_execution_files(paths)
    defects, defects_error = load_defects(Path(args.defects) if args.defects else None)

    if not runs:
        error_banner = (
            '<div class="banner crit">No valid execution report could be loaded. '
            + " ".join(esc(e) for e in load_errors)
            + "</div>"
        )
        html = Template(PAGE_TEMPLATE).substitute(
            num_runs=0,
            commit="n/a",
            branch="n/a",
            run_id="n/a",
            environment="n/a",
            timestamp="n/a",
            error_banner=error_banner,
            integrity_banner="",
            total=0,
            passed=0,
            failed=0,
            skipped=0,
            test_section='<div class="empty-state">No data.</div>',
            security_section="",
            typecheck_section="",
            infra_failures_section="",
            history_table="",
            plural="s",
            defects_section="",
        )
        Path(args.out).write_text(html)
        print(f"wrote {args.out} (no valid runs — see warnings: {load_errors})")
        return

    latest = runs[-1]
    error_banner = ""
    if load_errors:
        error_banner = (
            '<div class="banner">Some inputs could not be loaded and are excluded below: '
            + "; ".join(esc(e) for e in load_errors)
            + "</div>"
        )

    integrity_warnings = latest.get("integrity_warnings", [])
    integrity_banner = ""
    if integrity_warnings:
        items = "".join(f"<li>{esc(w)}</li>" for w in integrity_warnings)
        integrity_banner = (
            f'<div class="banner crit"><b>{len(integrity_warnings)} data-integrity warning(s)</b> '
            f"— the totals below already account for these (each duplicate counted once), "
            f"but the underlying report generation should be fixed:<ul>{items}</ul></div>"
        )

    suites = latest.get("suites", {})
    test_section = render_test_section(suites)
    security_section = render_security_section(suites)
    typecheck_section = render_typecheck_section(suites)
    infra_failures_section = render_infra_failures_section(suites)
    if not (test_section or security_section or typecheck_section):
        test_section = '<div class="empty-state">The latest run recorded no suites.</div>'

    totals = latest["totals"]
    html = Template(PAGE_TEMPLATE).substitute(
        num_runs=len(runs),
        commit=latest.get("commit", "?"),
        branch=latest.get("branch", "?"),
        run_id=latest.get("run_id", "?"),
        environment=latest.get("environment", "?"),
        timestamp=latest.get("timestamp", "?"),
        error_banner=error_banner,
        integrity_banner=integrity_banner,
        total=totals.get("total", 0),
        passed=totals.get("passed", 0),
        failed=totals.get("failed", 0),
        skipped=totals.get("skipped", 0),
        test_section=test_section,
        security_section=security_section,
        typecheck_section=typecheck_section,
        infra_failures_section=infra_failures_section,
        history_table=render_history_table(runs),
        plural="" if len(runs) == 1 else "s",
        defects_section=render_defects_section(defects, defects_error),
    )
    Path(args.out).write_text(html)
    print(f"wrote {args.out}: {len(runs)} run(s), latest totals {totals}")


if __name__ == "__main__":
    main()
