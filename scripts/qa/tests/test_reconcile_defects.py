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
    discover_backend_modules,
    extract_df_code,
    find_duplicate_groups,
    main,
    module_test_inventory,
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


def test_cross_reference_test_coverage_finds_citations_in_scripts_qa_tests(tmp_path: Path) -> None:
    """CI repair 2026-12-24 (#387 triage): scripts/qa/tests/ (this
    QA-infrastructure program's own test suite, e.g.
    test_check_script_policy.py citing "GitHub #384 §2") lives
    outside both backend/tests and frontend/tests. Omitting it
    produced a real false positive in issues_without_tests for any
    issue whose only regression coverage is QA-tooling-level rather
    than application-level — #384 already had a literal citation this
    scan was never looking for."""
    (tmp_path / "backend" / "tests").mkdir(parents=True)
    (tmp_path / "scripts" / "qa" / "tests").mkdir(parents=True)
    f = tmp_path / "scripts" / "qa" / "tests" / "test_check_script_policy.py"
    f.write_text("# GitHub #384 §2: ...")
    result = cross_reference_test_coverage([{"number": 384, "title": "x"}], tmp_path)
    assert str(f.relative_to(tmp_path)) in result[384]


def test_cross_reference_test_coverage_in_scripts_qa_tests_still_requires_exact_issue_number(
    tmp_path: Path,
) -> None:
    """The new directory must not loosen matching into a false
    positive — a citation for a different issue number in
    scripts/qa/tests/ must still not match, the same precision
    test_cross_reference_test_coverage_does_not_match_a_different_
    issue_number already proves for backend/tests."""
    (tmp_path / "backend" / "tests").mkdir(parents=True)
    (tmp_path / "scripts" / "qa" / "tests").mkdir(parents=True)
    (tmp_path / "scripts" / "qa" / "tests" / "test_other.py").write_text("# GitHub #3840: unrelated")
    result = cross_reference_test_coverage([{"number": 384, "title": "x"}], tmp_path)
    assert result[384] == []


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
    assert result["module_test_inventory"] == {}


def _make_module(repo_root: Path, name: str) -> None:
    mod_dir = repo_root / "backend" / "app" / "modules" / name
    mod_dir.mkdir(parents=True)
    (mod_dir / "__init__.py").write_text("")


def test_discover_backend_modules_reads_the_live_tree_not_a_hardcoded_list(tmp_path: Path) -> None:
    _make_module(tmp_path, "billing")
    _make_module(tmp_path, "patients")
    # A directory with no __init__.py is not a module (e.g. stray build
    # output) and must not be counted.
    (tmp_path / "backend" / "app" / "modules" / "not_a_module").mkdir(parents=True)

    assert discover_backend_modules(tmp_path) == ["billing", "patients"]


def test_module_test_inventory_counts_backend_frontend_and_e2e_files(tmp_path: Path) -> None:
    _make_module(tmp_path, "billing")
    backend_tests = tmp_path / "backend" / "tests"
    backend_tests.mkdir(parents=True)
    (backend_tests / "test_billing_basic.py").write_text(
        "from app.modules.billing.service import BillingService\n\n"
        "def test_create_invoice():\n"
        "    assert 1 == 1\n"
    )
    frontend_tests = tmp_path / "frontend" / "tests"
    (frontend_tests / "billing").mkdir(parents=True)
    (frontend_tests / "billing" / "invoice.test.ts").write_text("// app/modules/billing/x\n")
    (frontend_tests / "e2e").mkdir(parents=True)
    (frontend_tests / "e2e" / "billing-flow.spec.ts").write_text("// app/modules/billing/y\n")

    inventory = module_test_inventory(tmp_path)
    assert inventory["billing"]["B"] == 1
    assert inventory["billing"]["F"] == 1
    assert inventory["billing"]["E"] == 1


def test_module_test_inventory_counts_status_code_only_and_no_assert_functions(
    tmp_path: Path,
) -> None:
    _make_module(tmp_path, "billing")
    backend_tests = tmp_path / "backend" / "tests"
    backend_tests.mkdir(parents=True)
    (backend_tests / "test_billing_weak.py").write_text(
        "from app.modules.billing.service import BillingService\n\n"
        "def test_status_only():\n"
        "    response = call()\n"
        "    assert response.status_code == 201\n\n"
        "def test_no_direct_assert():\n"
        "    helper_that_asserts_internally()\n\n"
        "def test_real_business_assert():\n"
        "    assert invoice.total == 100\n"
    )

    inventory = module_test_inventory(tmp_path)
    assert inventory["billing"]["S"] == 1
    assert inventory["billing"]["N"] == 1


def test_module_test_inventory_ignores_asserts_inside_nested_helper_functions(
    tmp_path: Path,
) -> None:
    """A test that defines (or calls) a helper with its own assert must
    not have that helper's assert counted as the test's own direct
    assert — GitHub #383's own language is specifically about the
    test's OWN body."""
    _make_module(tmp_path, "billing")
    backend_tests = tmp_path / "backend" / "tests"
    backend_tests.mkdir(parents=True)
    (backend_tests / "test_billing_nested.py").write_text(
        "from app.modules.billing.service import BillingService\n\n"
        "def test_with_nested_helper():\n"
        "    def _inner():\n"
        "        assert 1 == 1\n"
        "    _inner()\n"
    )

    inventory = module_test_inventory(tmp_path)
    # The nested helper's assert doesn't count as a direct assert of the
    # outer test, so the outer test has zero direct asserts -> counted
    # in N, not S, and not neither.
    assert inventory["billing"]["N"] == 1
    assert inventory["billing"]["S"] == 0
