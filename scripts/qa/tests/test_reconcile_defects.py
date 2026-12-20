"""Regression tests for scripts/qa/reconcile_defects.py.

Run with: python -m pytest scripts/qa/tests/test_reconcile_defects.py -v
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reconcile_defects import (  # noqa: E402
    cross_reference_test_coverage,
    extract_df_code,
    find_duplicate_groups,
    main,
)


def test_extract_df_code_matches_the_real_title_convention() -> None:
    assert extract_df_code("[DF-09 · CUR-DB] Payment storage is limited to two decimals") == "DF-09"
    assert extract_df_code("A title with no DF code") is None


def test_find_duplicate_groups_groups_by_shared_df_code() -> None:
    issues = [
        {"number": 1, "title": "[DF-09 · X] a"},
        {"number": 2, "title": "[DF-09 · X] a, reopened"},
        {"number": 3, "title": "[DF-10 · Y] b"},
    ]
    groups = find_duplicate_groups(issues)
    assert [1, 2] in groups or [2, 1] in groups
    assert [3] not in [g for g in groups if len(g) > 1]
    assert len(groups) == 1


def test_find_duplicate_groups_ignores_issues_with_no_df_code() -> None:
    issues = [
        {"number": 1, "title": "no code here"},
        {"number": 2, "title": "also no code"},
    ]
    assert find_duplicate_groups(issues) == []


def test_cross_reference_test_coverage_finds_a_real_match_with_evidence(tmp_path: Path) -> None:
    (tmp_path / "backend" / "tests").mkdir(parents=True)
    f = tmp_path / "backend" / "tests" / "test_x.py"
    f.write_text("# GitHub #107 (DF-106): ...")
    result = cross_reference_test_coverage([{"number": 107, "title": "x"}], tmp_path)
    assert str(f.relative_to(tmp_path)) in result[107]


def test_cross_reference_test_coverage_reports_empty_list_when_no_test_found(tmp_path: Path) -> None:
    (tmp_path / "backend" / "tests").mkdir(parents=True)
    result = cross_reference_test_coverage([{"number": 999999, "title": "x"}], tmp_path)
    assert result[999999] == []


def test_cross_reference_test_coverage_does_not_match_a_different_issue_number(tmp_path: Path) -> None:
    (tmp_path / "backend" / "tests").mkdir(parents=True)
    f = tmp_path / "backend" / "tests" / "test_x.py"
    f.write_text("# GitHub #1070: unrelated")
    result = cross_reference_test_coverage([{"number": 107, "title": "x"}], tmp_path)
    assert result[107] == []


def test_main_output_includes_evidence_for_every_duplicate_group(tmp_path: Path) -> None:
    (tmp_path / "backend" / "tests").mkdir(parents=True)
    (tmp_path / "backend" / "tests" / "test_dup.py").write_text("# GitHub #1: covered")

    defects = tmp_path / "defects.json"
    defects.write_text(
        json.dumps(
            [
                {"number": 1, "title": "[DF-09 · X] a"},
                {"number": 2, "title": "[DF-09 · X] a, reopened"},
                {"number": 3, "title": "[DF-10 · Y] uncovered"},
            ]
        )
    )
    out = tmp_path / "defect-reconciliation.json"

    sys.argv = [
        "reconcile_defects.py",
        "--defects",
        str(defects),
        "--repo-root",
        str(tmp_path),
        "--out",
        str(out),
    ]
    main()

    result = json.loads(out.read_text())
    assert sorted(result["duplicate_groups"][0]) == [1, 2]
    assert result["issues_without_tests"] == [2, 3]
    group_key = "duplicate_group:1,2"
    assert group_key in result["evidence"]
    assert result["evidence"][group_key]["shared_df_code"] == "DF-09"
    assert "issue:3" in result["evidence"]
