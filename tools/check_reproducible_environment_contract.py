from __future__ import annotations

import json
import importlib.metadata
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CONTRACT_PATH = ROOT / "automation_studio" / "environment_contract.json"


def _meaningful_requirement_lines(path: Path) -> list[str]:
    lines: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        lines.append(line)
    return lines


def _pinned_versions(path: Path) -> dict[str, str]:
    pins: dict[str, str] = {}
    for line in _meaningful_requirement_lines(path):
        if line.startswith("-r ") or "==" not in line:
            continue
        name, version = line.split("==", 1)
        pins[name.strip()] = version.strip()
    return pins


def _pyvenv_home(path: Path) -> Path | None:
    if not path.is_file():
        return None
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        if raw.lower().startswith("home") and "=" in raw:
            return Path(raw.split("=", 1)[1].strip())
    return None


def _exact_pins(path: Path) -> tuple[bool, list[str]]:
    bad: list[str] = []
    for line in _meaningful_requirement_lines(path):
        if line.startswith("-r "):
            continue
        if "==" not in line or any(token in line for token in (">=", "<=", "~=", "!=", ">", "<")):
            bad.append(line)
    return (not bad, bad)


def check_environment_contract(*, require_current_python: bool = True) -> dict[str, Any]:
    contract = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
    errors: list[str] = []
    checks: dict[str, bool] = {}

    supported = contract["supported_python"]
    checks["contract_python_is_3_11"] = (int(supported["major"]), int(supported["minor"])) == (3, 11)
    if require_current_python:
        checks["current_python_matches_contract"] = sys.version_info[:2] == (3, 11)
        expected_venv = (ROOT / str(supported["project_environment"])).resolve(strict=False)
        checks["current_python_is_project_venv"] = Path(sys.prefix).resolve(strict=False) == expected_venv
        pyvenv_cfg = expected_venv / "pyvenv.cfg"
        home = _pyvenv_home(pyvenv_cfg)
        checks["project_venv_config_exists"] = pyvenv_cfg.is_file()
        checks["project_venv_base_python_home_exists"] = home is not None and home.exists()
    else:
        checks["current_python_matches_contract"] = True
        checks["current_python_is_project_venv"] = True
        checks["project_venv_config_exists"] = True
        checks["project_venv_base_python_home_exists"] = True

    product_req = ROOT / str(contract["product"]["requirements"])
    checks["product_requirements_exist"] = product_req.is_file()
    exact, bad = _exact_pins(product_req) if product_req.is_file() else (False, ["missing"])
    checks["product_dependencies_exact_pinned"] = exact
    if bad:
        errors.append("moving_product_dependency_specs:" + ",".join(bad))
    installed_mismatches: list[str] = []
    if require_current_python and product_req.is_file():
        for name, expected in _pinned_versions(product_req).items():
            try:
                actual = importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError:
                actual = "MISSING"
            if actual != expected:
                installed_mismatches.append(f"{name}:expected={expected}:actual={actual}")
        checks["installed_product_dependencies_match_pins"] = not installed_mismatches
        if installed_mismatches:
            errors.append("installed_product_dependency_mismatch:" + ",".join(installed_mismatches))
    else:
        checks["installed_product_dependencies_match_pins"] = True

    optional_alias = ROOT / "requirements_qt_optional.txt"
    checks["legacy_qt_optional_aliases_authoritative_pins"] = (
        _meaningful_requirement_lines(optional_alias) == ["-r requirements_qt.txt"]
    )

    capture_expected = set(str(item) for item in contract["capture"]["required_packages"])
    product_lines = set(_meaningful_requirement_lines(product_req)) if product_req.is_file() else set()
    checks["capture_dependencies_declared_in_product_authority"] = capture_expected.issubset(product_lines)

    training_req = ROOT / str(contract["training"]["requirements"])
    checks["training_requirements_exist"] = training_req.is_file()
    training_exact, training_bad = _exact_pins(training_req) if training_req.is_file() else (False, ["missing"])
    checks["training_dependencies_exact_pinned"] = training_exact
    if training_bad:
        errors.append("moving_training_dependency_specs:" + ",".join(training_bad))
    training_lines = set(_meaningful_requirement_lines(training_req)) if training_req.is_file() else set()
    training_setup = (ROOT / str(contract["training"]["setup"])).read_text(encoding="utf-8", errors="ignore")
    checks["training_setup_matches_pinned_contract"] = all(
        line in training_setup.replace('"', "") or line.split("==", 1)[1] in training_setup
        for line in training_lines
    )

    mcp_req = ROOT / str(contract["mcp"]["requirements"])
    checks["mcp_requirements_exist"] = mcp_req.is_file()
    mcp_exact, mcp_bad = _exact_pins(mcp_req) if mcp_req.is_file() else (False, ["missing"])
    checks["mcp_dependency_exact_pinned"] = mcp_exact
    if mcp_bad:
        errors.append("moving_mcp_dependency_specs:" + ",".join(mcp_bad))

    bootstrap = (ROOT / "tools" / "bootstrap_environment.py").read_text(encoding="utf-8", errors="ignore")
    setup = (ROOT / "setup_environment_keep_open.bat").read_text(encoding="utf-8", errors="ignore")
    checks["bootstrap_python311_locked"] = "SUPPORTED_PYTHON = (3, 11)" in bootstrap
    checks["bootstrap_project_local_venv"] = 'DEFAULT_VENV = ROOT / ".venv"' in bootstrap
    checks["setup_uses_python311"] = "py -3.11" in setup
    checks["setup_uses_authoritative_requirements"] = "requirements_qt.txt" in setup

    core_req = ROOT / str(contract["core"]["requirements"])
    core_lines = _meaningful_requirement_lines(core_req) if core_req.is_file() else ["missing"]
    checks["core_requirements_remain_stdlib_only"] = not core_lines

    for name, ok in checks.items():
        if not ok:
            errors.append(name)

    return {
        "schema": "automation_studio_environment_contract_check_v0_1",
        "contract": str(contract["contract"]),
        "ok": not errors,
        "python": sys.version.split()[0],
        "require_current_python": bool(require_current_python),
        "checks": checks,
        "errors": errors,
        "product_requirements": _meaningful_requirement_lines(product_req) if product_req.is_file() else [],
        "installed_product_dependency_mismatches": installed_mismatches,
        "training_requirements": sorted(training_lines),
        "mcp_requirements": _meaningful_requirement_lines(mcp_req) if mcp_req.is_file() else [],
        "ocr_baseline_required": bool(contract["ocr"]["baseline_required"]),
        "system_python_pollution_allowed": bool(contract["system_python_pollution_allowed"]),
    }


def main() -> int:
    payload = check_environment_contract(require_current_python=True)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
