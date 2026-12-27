from pathlib import Path


def test_lwx6_section_closure_launcher_is_windows_cmd_safe() -> None:
    path = Path("scripts/run_v4340_lwx6_learning_workflow_section_closure_keep_open.bat")
    raw = path.read_bytes()
    assert raw.startswith(b"@echo off\r\n")
    assert b"\n" not in raw.replace(b"\r\n", b"")
    text = raw.decode("ascii")
    assert "chcp 65001 >nul" in text
    assert 'set "PYTHONUTF8=1"' in text
    assert 'set "PYTHONIOENCODING=utf-8"' in text
    assert 'cd /d "%~dp0.."' in text
    assert 'set "PY=.venv\\Scripts\\python.exe"' in text
    assert 'tools\\learning_workflow_ux_isolated_session.py --project-root "%CD%"' in text
    assert "Learning Workflow" in text
    assert "Learning Workflow Section Closure / Normal-user Acceptance" in text


def test_lwx6_section_closure_launcher_has_no_non_ascii_bytes() -> None:
    raw = Path("scripts/run_v4340_lwx6_learning_workflow_section_closure_keep_open.bat").read_bytes()
    raw.decode("ascii")
