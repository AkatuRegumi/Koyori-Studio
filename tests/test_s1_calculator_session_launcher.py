"""Launch helpers prepare existing product entry points; they never execute tasks."""
import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
SHARED = ROOT / "scripts" / "run_phase10d_durable_strategy_restart_product_gate_keep_open.bat"
CALCULATOR = ROOT / "scripts" / "run_s1_calculator_strategy_learning_keep_open.bat"


@pytest.mark.parametrize("launcher", [SHARED, CALCULATOR])
def test_session_launchers_remain_cmd_safe_ascii_crlf(launcher):
    data = launcher.read_bytes()
    assert data.isascii()
    assert b"\r\n" in data and b"\n" not in data.replace(b"\r\n", b"")
    assert b"chcp " not in data.lower()


@pytest.mark.skipif(os.name != "nt", reason="cmd.exe parsing requires Windows")
@pytest.mark.parametrize("launcher", [SHARED, CALCULATOR])
@pytest.mark.parametrize("argument, expected", [("--help", 0), ("invalid-action", 2)])
def test_help_and_invalid_action_exit_without_starting_a_session(launcher, argument, expected):
    completed = subprocess.run(
        ["cmd.exe", "/d", "/c", "call", str(launcher), argument],
        cwd=ROOT, capture_output=True, text=True, timeout=15,
    )
    assert completed.returncode == expected, completed.stdout + completed.stderr
    assert "Usage:" in completed.stdout
    assert "Evidence:" not in completed.stdout


def test_external_project_reuses_existing_session_owner_and_keeps_arena_default():
    shared = SHARED.read_text(encoding="ascii")
    launcher = CALCULATOR.read_text(encoding="ascii")
    assert 'set "BLUEPRINT=%~3"' in shared
    assert 'set "LAUNCH_ARENA=1"' in shared
    assert "phase10_visual_strategy_live_product_gate_v4332" in shared
    assert "if not defined LAUNCH_ARENA goto :start_resident" in shared
    assert "if not defined LAUNCH_ARENA goto :product_ui" in shared
    assert '-m automation_studio.ui_qt.app --project "%BLUEPRINT%"' in shared
    assert "automation_studio.resident_product_process" in shared
    assert "automation_studio.resident_local_control_cli" in shared
    assert 'call "%~dp0run_phase10d_durable_strategy_restart_product_gate_keep_open.bat" "%ACTION%" "%SESSION_DIR%" "%BLUEPRINT%"' in launcher
    assert 'set "SESSION_DIR=runs\\s1-calculator-live"' in launcher
    assert "calculator_strategy_learning.blueprint_v2.json" in launcher
    assert "runs\\s1-windows-live" not in launcher
    for text in (shared, launcher):
        assert "--reset" not in text and "--real-input" not in text
        assert "pyautogui" not in text and "SendKeys" not in text
