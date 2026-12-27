from __future__ import annotations

from pathlib import Path

from automation_studio.packaging_hygiene_guard import (
    PACKAGING_HYGIENE_GUARD_CONTRACT,
    PACKAGING_HYGIENE_GUARD_SCHEMA,
    run_packaging_hygiene_guard,
    validate_packaging_hygiene_guard,
)


def test_packaging_hygiene_guard_current_tree_passes() -> None:
    payload = run_packaging_hygiene_guard(root=".", self_test=True)
    ok, errors = validate_packaging_hygiene_guard(payload)
    assert ok, errors
    assert payload["schema_version"] == PACKAGING_HYGIENE_GUARD_SCHEMA
    assert payload["contract"] == PACKAGING_HYGIENE_GUARD_CONTRACT
    assert payload["ok"] is True
    assert payload["passed_gates"] == payload["gates"]
    assert payload["pytest_testpaths"] == ["tests"]
    assert payload["pytest_collection_single_authoritative_source"] is True
    # User/developer trees may retain historical overlay leftovers under assets/tests
    # or automation_studio/tests. The guard must pass when pytest.ini makes root
    # tests/ the single authoritative source; package zip smoke tests enforce that
    # newly generated packages do not ship those duplicate test files again.
    assert (
        payload["no_disallowed_packaged_test_files"] is True
        or payload["residual_disallowed_tests_ignored_by_pytest"] is True
    )
    assert payload["file_deleted"] is False
    assert payload["pytest_runtime_mutated"] is False
    assert payload["runner_hotpath_wired"] is False
    assert payload["runtime_plan_changed"] is False
    assert payload["real_input"] is False


def test_packaging_hygiene_guard_accepts_residuals_only_when_pytest_excludes_them(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_example.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    (tmp_path / "assets" / "tests").mkdir(parents=True)
    (tmp_path / "assets" / "tests" / "test_example.py").write_text("def test_old():\n    assert True\n", encoding="utf-8")
    (tmp_path / "automation_studio" / "tests").mkdir(parents=True)
    (tmp_path / "automation_studio" / "tests" / "test_example.py").write_text("def test_old2():\n    assert True\n", encoding="utf-8")
    (tmp_path / "pytest.ini").write_text(
        "[pytest]\n"
        "testpaths = tests\n"
        "python_files = test_*.py\n"
        "norecursedirs = assets automation_studio/tests .venv venv build dist runs __pycache__\n",
        encoding="utf-8",
    )
    payload = run_packaging_hygiene_guard(root=tmp_path, self_test=True)
    ok, errors = validate_packaging_hygiene_guard(payload)
    assert ok, errors
    assert payload["disallowed_test_file_count"] == 2
    assert payload["duplicate_test_module_basename_count"] == 1
    assert payload["residual_disallowed_tests_ignored_by_pytest"] is True
    assert payload["no_disallowed_packaged_test_files"] is False


def test_packaging_hygiene_guard_fails_when_pytest_ini_is_missing(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_example.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    payload = run_packaging_hygiene_guard(root=tmp_path, self_test=True)
    ok, errors = validate_packaging_hygiene_guard(payload)
    assert not ok
    assert errors
    assert payload["pytest_ini_present"] is False
    assert payload["ok"] is False
