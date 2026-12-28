from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SUPPORTED_PYTHON = (3, 11)
DEFAULT_VENV = ROOT / ".venv"
DEFAULT_REQUIREMENTS = ROOT / "requirements_qt.txt"
DEFAULT_MCP_REQUIREMENTS = ROOT / "requirements_mcp_adapter.txt"
DEFAULT_REPORT_DIR = ROOT / "runs" / "latest" / "environment_bootstrap"

REQUIRED_IMPORTS = {
    "PySide6": "PySide6",
    "mss": "mss",
    "windows-capture": "windows_capture",
    "numpy": "numpy",
    "opencv-python": "cv2",
    "Pillow": "PIL",
    "onnxruntime": "onnxruntime",
    "pytest": "pytest",
    "pytest-xdist": "xdist",
    "jsonschema": "jsonschema",
    "websockets": "websockets",
    **({"SpoutGL": "SpoutGL"} if sys.platform == "win32" else {}),
}


def _run(command: list[str], *, cwd: Path = ROOT, capture: bool = False) -> subprocess.CompletedProcess[str]:
    print("\n> " + subprocess.list2cmdline(command))
    return subprocess.run(
        command,
        cwd=str(cwd),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=capture,
        check=False,
    )


def _python_version(executable: Path) -> tuple[int, int, int] | None:
    if not executable.is_file():
        return None
    result = _run(
        [str(executable), "-c", "import sys; print('.'.join(map(str, sys.version_info[:3])))"],
        capture=True,
    )
    if result.returncode != 0:
        return None
    try:
        parts = tuple(int(item) for item in result.stdout.strip().split("."))
    except ValueError:
        return None
    return parts if len(parts) == 3 else None


def _require_supported_base_python() -> None:
    current = sys.version_info[:2]
    if current != SUPPORTED_PYTHON:
        raise RuntimeError(
            "Automation Studio bootstrap requires Python 3.11.x; "
            f"current interpreter is {sys.version.split()[0]}."
        )


def _venv_python(venv_dir: Path) -> Path:
    return venv_dir / "Scripts" / "python.exe" if os.name == "nt" else venv_dir / "bin" / "python"


def _backup_invalid_venv(venv_dir: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = venv_dir.with_name(f"{venv_dir.name}.invalid-{stamp}")
    index = 1
    while backup.exists():
        backup = venv_dir.with_name(f"{venv_dir.name}.invalid-{stamp}-{index}")
        index += 1
    venv_dir.rename(backup)
    return backup


def _ensure_venv(venv_dir: Path, *, recreate_invalid: bool) -> Path:
    python = _venv_python(venv_dir)
    version = _python_version(python)
    if version and version[:2] == SUPPORTED_PYTHON:
        print(f"[OK] Reusing project environment: {venv_dir} (Python {'.'.join(map(str, version))})")
        return python

    if venv_dir.exists():
        if not recreate_invalid:
            raise RuntimeError(
                f"Existing environment is missing or incompatible: {venv_dir}. "
                "Run with --recreate-invalid to preserve it as a timestamped backup and create a clean environment."
            )
        backup = _backup_invalid_venv(venv_dir)
        print(f"[WARN] Preserved incompatible environment as: {backup}")

    result = _run([sys.executable, "-m", "venv", str(venv_dir)])
    if result.returncode != 0:
        raise RuntimeError("Failed to create project .venv")
    python = _venv_python(venv_dir)
    version = _python_version(python)
    if not version or version[:2] != SUPPORTED_PYTHON:
        raise RuntimeError("Created .venv does not use Python 3.11.x")
    print(f"[OK] Created project environment: {venv_dir}")
    return python


def _install(venv_python: Path, requirements: Path, *, upgrade_pip: bool) -> None:
    if not requirements.is_file():
        raise RuntimeError(f"Requirements file not found: {requirements}")
    if upgrade_pip:
        result = _run([str(venv_python), "-m", "pip", "install", "--upgrade", "pip"])
        if result.returncode != 0:
            raise RuntimeError("pip upgrade failed")
    result = _run([str(venv_python), "-m", "pip", "install", "--requirement", str(requirements)])
    if result.returncode != 0:
        raise RuntimeError("Dependency installation failed")


def _verify(venv_python: Path) -> dict[str, Any]:
    report: dict[str, Any] = {
        "schema": "automation_studio_environment_bootstrap_v0_1",
        "contract": "project_local_python311_pinned_dependencies_verified_v0_1",
        "ok": False,
        "root": str(ROOT),
        "venv_python": str(venv_python),
        "python_version": "",
        "pip_check": "",
        "imports": {},
        "app_version": "",
        "errors": [],
    }

    version = _python_version(venv_python)
    report["python_version"] = ".".join(map(str, version)) if version else ""
    if not version or version[:2] != SUPPORTED_PYTHON:
        report["errors"].append("project_venv_python_not_3_11")

    pip_check = _run([str(venv_python), "-m", "pip", "check"], capture=True)
    report["pip_check"] = (pip_check.stdout + pip_check.stderr).strip()
    if pip_check.returncode != 0:
        report["errors"].append("pip_check_failed")

    probe = (
        "import importlib, json\n"
        f"mods = {json.dumps(REQUIRED_IMPORTS, ensure_ascii=True)}\n"
        "out = {}\n"
        "for package, module in mods.items():\n"
        "    try:\n"
        "        imported = importlib.import_module(module)\n"
        "        out[package] = {'ok': True, 'module': module, 'version': str(getattr(imported, '__version__', ''))}\n"
        "    except Exception as exc:\n"
        "        out[package] = {'ok': False, 'module': module, 'error': f'{type(exc).__name__}: {exc}'}\n"
        "print(json.dumps(out, ensure_ascii=False))\n"
    )
    imports = _run([str(venv_python), "-c", probe], capture=True)
    try:
        report["imports"] = json.loads(imports.stdout.strip())
    except json.JSONDecodeError:
        report["imports"] = {"probe": {"ok": False, "error": imports.stderr.strip() or imports.stdout.strip()}}
    if imports.returncode != 0 or not all(item.get("ok") for item in report["imports"].values()):
        report["errors"].append("required_import_probe_failed")

    app = _run([str(venv_python), "main.py", "version"], capture=True)
    report["app_version"] = app.stdout.strip()
    if app.returncode != 0 or not report["app_version"].startswith("V"):
        report["errors"].append("main_version_command_failed")

    report["ok"] = not report["errors"]
    return report


def _write_report(report: dict[str, Any], report_dir: Path) -> None:
    report_dir.mkdir(parents=True, exist_ok=True)
    json_path = report_dir / "environment_bootstrap.json"
    text_path = report_dir / "environment_bootstrap.txt"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = [
        "Automation Studio Environment Bootstrap",
        "=======================================",
        f"Schema: {report['schema']}",
        f"Contract: {report['contract']}",
        f"OK: {report['ok']}",
        f"Python: {report['python_version']}",
        f"Venv: {report['venv_python']}",
        f"APP_VERSION: {report['app_version']}",
        f"pip check: {report['pip_check']}",
        "Imports:",
    ]
    for package, item in sorted(report["imports"].items()):
        lines.append(f"  - {package}: {'OK' if item.get('ok') else 'FAILED'} {item.get('version', item.get('error', ''))}")
    if report["errors"]:
        lines.append("Errors:")
        lines.extend(f"  - {item}" for item in report["errors"])
    text_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[INFO] Report: {json_path}")
    print(f"[INFO] Report: {text_path}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Create and verify the project-local Automation Studio environment.")
    parser.add_argument("--venv", default=str(DEFAULT_VENV))
    parser.add_argument("--requirements", default=str(DEFAULT_REQUIREMENTS))
    parser.add_argument("--report-dir", default=str(DEFAULT_REPORT_DIR))
    parser.add_argument("--recreate-invalid", action="store_true")
    parser.add_argument("--no-pip-upgrade", action="store_true")
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--with-mcp", action="store_true", help="Also install optional requirements_mcp_adapter.txt.")
    args = parser.parse_args()

    try:
        _require_supported_base_python()
        venv_dir = Path(args.venv).resolve()
        requirements = Path(args.requirements).resolve()
        report_dir = Path(args.report_dir).resolve()
        venv_python = _ensure_venv(venv_dir, recreate_invalid=args.recreate_invalid)
        if not args.verify_only:
            _install(venv_python, requirements, upgrade_pip=not args.no_pip_upgrade)
            if args.with_mcp:
                _install(venv_python, DEFAULT_MCP_REQUIREMENTS, upgrade_pip=False)
        report = _verify(venv_python)
        _write_report(report, report_dir)
        if not report["ok"]:
            print("[ERROR] Environment verification failed. See report above.")
            return 1
        print("\n[OK] Automation Studio project environment is ready.")
        print("     Start Koyori Home: start_koyori.bat (or start_koyori_as_admin.bat)")
        print("     Check environment: check_environment.bat")
        print("     Optional MCP adapter: .venv\\Scripts\\python.exe -m pip install -r requirements_mcp_adapter.txt")
        print("     Optional OCR: setup_ocr_environment.bat")
        print("     Full regression: scripts\\run_local_regression_parallel_experimental.bat 24")
        return 0
    except Exception as exc:
        print(f"\n[ERROR] {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
