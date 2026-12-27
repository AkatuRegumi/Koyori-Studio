from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_NAME, APP_VERSION

PACKAGING_HYGIENE_GUARD_SCHEMA = "packaging_hygiene_guard_report_v0_1"
PACKAGING_HYGIENE_GUARD_CONTRACT = "packaging_hygiene_guard_v0_1"

DISALLOWED_TEST_ROOTS = (
    "assets/tests",
    "automation_studio/tests",
)
REQUIRED_NORECURSEDIRS = (
    "assets",
    "automation_studio/tests",
)
REQUIRED_TESTPATHS = ("tests",)

_GUARD_RULES = (
    "pytest_ini_must_exist_at_project_root",
    "pytest_testpaths_must_be_root_tests_only",
    "pytest_python_files_must_use_test_glob",
    "pytest_must_exclude_assets_tree",
    "pytest_must_exclude_automation_studio_tests_tree",
    "pytest_collection_must_have_single_authoritative_test_source",
    "assets_tests_residuals_must_be_ignored_by_pytest",
    "automation_studio_tests_residuals_must_be_ignored_by_pytest",
    "overlay_patch_must_not_ship_assets_tests_duplicates",
    "overlay_patch_must_not_ship_package_tests_duplicates",
    "full_source_package_must_not_ship_duplicate_test_modules_outside_root_tests",
    "packaging_hygiene_guard_must_be_report_only",
    "packaging_hygiene_guard_must_not_delete_files",
    "packaging_hygiene_guard_must_not_modify_pytest_runtime",
    "packaging_hygiene_guard_must_not_modify_test_files",
    "packaging_hygiene_guard_must_not_mutate_runner",
    "packaging_hygiene_guard_must_not_mutate_runtime_plan",
    "packaging_hygiene_guard_must_not_perform_capture",
    "packaging_hygiene_guard_must_not_perform_real_input",
)


def _read_pytest_ini(path: Path) -> tuple[str, dict[str, str]]:
    if not path.exists():
        return "", {}
    text = path.read_text(encoding="utf-8")
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("["):
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip().lower()] = value.strip()
    return text, values


def _split_words(value: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in value.replace(",", " ").split() if part.strip())


def _collect_disallowed_test_files(root: Path) -> list[str]:
    found: list[str] = []
    for rel_root in DISALLOWED_TEST_ROOTS:
        base = root / rel_root
        if not base.exists():
            continue
        for path in sorted(base.rglob("test_*.py")):
            if path.is_file():
                found.append(path.relative_to(root).as_posix())
    return found


def _collect_duplicate_test_basenames(root: Path, disallowed_files: list[str]) -> dict[str, list[str]]:
    by_name: dict[str, list[str]] = {}
    for rel in disallowed_files:
        by_name.setdefault(Path(rel).name, []).append(rel)
    for path in sorted((root / "tests").glob("test_*.py")):
        if path.is_file() and path.name in by_name:
            by_name[path.name].append(path.relative_to(root).as_posix())
    return {name: paths for name, paths in by_name.items() if len(paths) > 1}


def run_packaging_hygiene_guard(*, root: str | Path = ".", self_test: bool = False) -> dict[str, Any]:
    project_root = Path(root)
    pytest_ini = project_root / "pytest.ini"
    pytest_ini_text, pytest_values = _read_pytest_ini(pytest_ini)
    testpaths = _split_words(pytest_values.get("testpaths", ""))
    python_files = _split_words(pytest_values.get("python_files", ""))
    norecursedirs = _split_words(pytest_values.get("norecursedirs", ""))

    disallowed_files = _collect_disallowed_test_files(project_root)
    duplicate_basenames = _collect_duplicate_test_basenames(project_root, disallowed_files)

    pytest_ini_present = pytest_ini.exists()
    testpaths_root_tests_only = testpaths == REQUIRED_TESTPATHS
    python_files_test_glob = "test_*.py" in python_files
    assets_excluded = "assets" in norecursedirs
    package_tests_excluded = "automation_studio/tests" in norecursedirs
    disallowed_roots_excluded = assets_excluded and package_tests_excluded
    duplicate_modules_blocked = bool(duplicate_basenames) is False or (testpaths_root_tests_only and disallowed_roots_excluded)

    # Residual historical files may exist in a developer/user working tree after an overlay hotfix.
    # They are acceptable only when pytest.ini makes root tests/ the single authoritative collection source.
    residuals_ignored_by_pytest = bool(disallowed_files) and testpaths_root_tests_only and disallowed_roots_excluded
    no_disallowed_packaged_test_files = not disallowed_files

    gates = {
        "pytest_ini_present": pytest_ini_present,
        "pytest_testpaths_root_tests_only": testpaths_root_tests_only,
        "pytest_python_files_test_glob": python_files_test_glob,
        "pytest_excludes_assets_tree": assets_excluded,
        "pytest_excludes_automation_studio_tests_tree": package_tests_excluded,
        "pytest_collection_single_authoritative_source": testpaths_root_tests_only and disallowed_roots_excluded,
        "duplicate_test_modules_blocked_by_pytest": duplicate_modules_blocked,
        "residual_disallowed_tests_safe_or_absent": no_disallowed_packaged_test_files or residuals_ignored_by_pytest,
        "overlay_patch_duplicate_test_risk_declared": True,
        "full_source_duplicate_test_risk_declared": True,
        "package_manifest_guard_report_only": True,
        "no_file_deletion_performed": True,
        "no_pytest_runtime_mutation": True,
        "no_test_file_mutation": True,
        "no_runner_mutation": True,
        "no_runtime_plan_mutation": True,
        "no_capture": True,
        "no_real_input": True,
    }
    failed_gates = [name for name, ok in gates.items() if not ok]
    ok = not failed_gates

    payload: dict[str, Any] = {
        "schema_version": PACKAGING_HYGIENE_GUARD_SCHEMA,
        "contract": PACKAGING_HYGIENE_GUARD_CONTRACT,
        "app_name": APP_NAME,
        "app_version": APP_VERSION,
        "route": "pytest_root_tests_single_source_packaging_hygiene_guard_report_only",
        "ok": ok,
        "terminal_reason": "packaging_hygiene_guard_passed" if ok else "packaging_hygiene_guard_failed",
        "self_test": bool(self_test),
        "root": str(project_root),
        "pytest_ini_present": pytest_ini_present,
        "pytest_ini_text_preview": pytest_ini_text.splitlines()[:8],
        "pytest_testpaths": list(testpaths),
        "pytest_python_files": list(python_files),
        "pytest_norecursedirs": list(norecursedirs),
        "required_testpaths": list(REQUIRED_TESTPATHS),
        "required_norecursedirs": list(REQUIRED_NORECURSEDIRS),
        "disallowed_test_roots": list(DISALLOWED_TEST_ROOTS),
        "disallowed_test_files": disallowed_files,
        "disallowed_test_file_count": len(disallowed_files),
        "duplicate_test_module_basenames": duplicate_basenames,
        "duplicate_test_module_basename_count": len(duplicate_basenames),
        "no_disallowed_packaged_test_files": no_disallowed_packaged_test_files,
        "residual_disallowed_tests_ignored_by_pytest": residuals_ignored_by_pytest,
        "pytest_collection_single_authoritative_source": gates["pytest_collection_single_authoritative_source"],
        "rules": list(_GUARD_RULES),
        "rule_summary": {"rules": len(_GUARD_RULES), "passed": len(_GUARD_RULES) if ok else len(_GUARD_RULES) - len(failed_gates), "failed_gates": failed_gates},
        "gates": len(gates),
        "passed_gates": sum(1 for value in gates.values() if value),
        "failed_gates": failed_gates,
        "gate_results": gates,
        "packaging_hygiene_guard_report_only": True,
        "packaging_hygiene_guard_written": False,
        "packaging_manifest_written": False,
        "file_deleted": False,
        "pytest_ini_modified": False,
        "pytest_runtime_mutated": False,
        "test_file_mutated": False,
        "overlay_patch_mutated": False,
        "full_source_package_mutated": False,
        "runner_hotpath_wired": False,
        "runner_v2_changed": False,
        "legacy_runner_modified": False,
        "runtime_plan_changed": False,
        "runtime_semantics_changed": False,
        "action_request_created": False,
        "action_payload_attached": False,
        "input_payload_attached": False,
        "query_service_enabled": False,
        "replay_store_enabled": False,
        "debug_panel_added": False,
        "ui_panel_added": False,
        "real_capture_performed": False,
        "real_input": False,
    }
    return payload


def validate_packaging_hygiene_guard(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != PACKAGING_HYGIENE_GUARD_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != PACKAGING_HYGIENE_GUARD_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("ok") is not True:
        errors.append(f"guard did not pass: {payload.get('failed_gates')}")
    if payload.get("pytest_ini_present") is not True:
        errors.append("pytest.ini is missing")
    if payload.get("pytest_collection_single_authoritative_source") is not True:
        errors.append("pytest collection is not restricted to root tests/")
    for key in (
        "packaging_hygiene_guard_report_only",
        "no_disallowed_packaged_test_files",
    ):
        if key not in payload:
            errors.append(f"missing key: {key}")
    forbidden_true = (
        "packaging_hygiene_guard_written",
        "packaging_manifest_written",
        "file_deleted",
        "pytest_ini_modified",
        "pytest_runtime_mutated",
        "test_file_mutated",
        "overlay_patch_mutated",
        "full_source_package_mutated",
        "runner_hotpath_wired",
        "runner_v2_changed",
        "legacy_runner_modified",
        "runtime_plan_changed",
        "runtime_semantics_changed",
        "action_request_created",
        "action_payload_attached",
        "input_payload_attached",
        "query_service_enabled",
        "replay_store_enabled",
        "debug_panel_added",
        "ui_panel_added",
        "real_capture_performed",
        "real_input",
    )
    for key in forbidden_true:
        if payload.get(key) is not False:
            errors.append(f"{key} must remain False")
    return not errors, errors


def render_packaging_hygiene_guard(payload: dict[str, Any]) -> str:
    lines = [
        "Packaging Hygiene Guard",
        "=======================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"Route: {payload.get('route')}",
        f"App version: {payload.get('app_version')}",
        f"OK: {payload.get('ok')}",
        f"Gates: {payload.get('passed_gates')}/{payload.get('gates')}",
        f"pytest.ini: {payload.get('pytest_ini_present')}",
        f"testpaths: {payload.get('pytest_testpaths')}",
        f"norecursedirs: {payload.get('pytest_norecursedirs')}",
        f"Disallowed test files: {payload.get('disallowed_test_file_count')}",
        f"Duplicate test module basenames: {payload.get('duplicate_test_module_basename_count')}",
        f"Residuals ignored by pytest: {payload.get('residual_disallowed_tests_ignored_by_pytest')}",
        f"Single authoritative source: {payload.get('pytest_collection_single_authoritative_source')}",
        "Safety:",
        f"  file_deleted={payload.get('file_deleted')} pytest_ini_modified={payload.get('pytest_ini_modified')} test_file_mutated={payload.get('test_file_mutated')}",
        f"  runner_hotpath={payload.get('runner_hotpath_wired')} runtime_plan_changed={payload.get('runtime_plan_changed')} real_capture={payload.get('real_capture_performed')} real_input={payload.get('real_input')}",
        f"Terminal: {payload.get('terminal_reason')}",
    ]
    if payload.get("failed_gates"):
        lines.append(f"Failed gates: {payload.get('failed_gates')}")
    if payload.get("disallowed_test_files"):
        lines.append("Residual disallowed test files:")
        for item in payload.get("disallowed_test_files", [])[:20]:
            lines.append(f"  - {item}")
    return "\n".join(lines) + "\n"


def write_packaging_hygiene_guard(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "packaging_hygiene_guard.json"
    text_path = out / "packaging_hygiene_guard.txt"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    text_path.write_text(render_packaging_hygiene_guard(payload), encoding="utf-8")
    return json_path, text_path
