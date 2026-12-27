import os
from pathlib import Path
import re
import subprocess

import pytest

from automation_studio.cli.command_registry import bootstrap_command_specs


def _assert_crlf_only(path: Path) -> None:
    data = path.read_bytes()
    assert data, f"{path} is empty"
    assert b"\r\n" in data
    assert b"\n" not in data.replace(b"\r\n", b"")


def test_local_regression_bat_is_flat_and_crlf() -> None:
    root = Path(__file__).resolve().parents[1]
    path = root / "scripts" / "local_regression_latest.bat"
    _assert_crlf_only(path)
    text = path.read_text(encoding="ascii")
    assert "call :run" not in text.lower()
    assert "\n:run\n" not in text.lower()
    assert text.count("[OK] Local regression passed") == 2
    # CMD IF ERRORLEVEL 1 compares signed >= 1, so a child terminating
    # with NTSTATUS 0xC0000005 can be misreported as a successful pytest gate.
    assert "if errorlevel 1 goto FAILED" not in text
    assert 'if not "!ERRORLEVEL!"=="0" goto FAILED' in text
    assert 'if not "!ERRORLEVEL!"=="0" (' in text
    for section in (
        "=== RUNTIME_CONTRACT ===",
        "=== ARCHITECTURE_GUARD ===",
        "=== SMOKE_TEST ===",
        "=== DEBUG_RUN ===",
        "=== DEBUG_ARTIFACTS ===",
        "=== RUN_REPORT ===",
        "=== DEBUG_SURFACE_SUMMARY ===",
        "=== UI_DEBUG_SURFACE ===",
        "=== WATCHER_MONITOR_REPORT ===",
        "=== RESOURCE_AUDIT ===",
        "=== PROJECT_BUNDLE ===",
        "=== DEBUG_COVERAGE ===",
    ):
        assert section in text
    assert ":AFTER_PYTEST" in text
    assert ":QUICK_CHECKS" in text


def test_root_regression_bats_only_invoke_registered_main_cli_commands() -> None:
    root = Path(__file__).resolve().parents[1]
    registered = {spec.name for spec in bootstrap_command_specs()}
    for bat_name in ("local_regression_latest.bat", "run_all_debug_to_log.bat", "local_torture_test.bat"):
        text = (root / "scripts" / bat_name).read_text(encoding="utf-8", errors="ignore")
        invoked = set(re.findall(r"main\.py\s+([a-z0-9-]+)", text))
        missing = sorted(cmd for cmd in invoked if cmd not in registered)
        assert not missing, f"{bat_name} invokes unregistered main.py commands: {missing}"
    torture_bat = (root / "scripts" / "local_torture_test.bat").read_text(encoding="utf-8", errors="ignore")
    assert "-m automation_studio.torture_suite" in torture_bat


def test_keep_open_bat_is_crlf_and_wrapper_only() -> None:
    root = Path(__file__).resolve().parents[1]
    path = root / "scripts" / "local_regression_latest_keep_open.bat"
    _assert_crlf_only(path)
    text = path.read_text(encoding="ascii")
    assert "local_regression_latest.bat" in text
    assert "pause >nul" in text


@pytest.mark.skipif(os.name != "nt", reason="Windows cmd signed NTSTATUS semantics")
def test_local_regression_exit_gate_detects_native_negative_exit(tmp_path: Path) -> None:
    # Use the exact same command predicate as the product regression BAT.
    # A process's 0xC0000005 exit appears negative in cmd's signed ERRORLEVEL.
    script = tmp_path / "signed_child_exit.cmd"
    script.write_bytes(
        b"@echo off\r\n"
        b"setlocal EnableDelayedExpansion\r\n"
        b"cmd.exe /d /c exit /b -1073741819\r\n"
        b'if not "!ERRORLEVEL!"=="0" (exit /b 87)\r\n'
        b"exit /b 0\r\n"
    )
    result = subprocess.run(["cmd.exe", "/d", "/c", str(script)], check=False)
    assert result.returncode == 87
