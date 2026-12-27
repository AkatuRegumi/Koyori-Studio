from __future__ import annotations

import ast
from pathlib import Path

import automation_studio.resident_local_control as control


ROOT = Path(__file__).resolve().parents[1]


def test_active_resident_run_safety_helper_uses_only_existing_projection_and_run_command(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []

    class Client:
        def __init__(self, state_dir, *, timeout_s=0.0):
            assert str(state_dir)
            assert timeout_s == 1.5

        def request(self, operation: str, payload=None, *, request_id=None):
            body = dict(payload or {})
            calls.append((operation, body))
            if operation == control.CONTROL_STATE_PROJECTION:
                return {
                    "ok": True,
                    "reason": control.CONTROL_OK,
                    "result": {"active_run_id": "resident.run.current"},
                }
            if operation == control.CONTROL_RUN_COMMAND:
                assert body == {
                    "run_id": "resident.run.current",
                    "command": "stop",
                    "reason": "conversation safety",
                }
                return {
                    "ok": True,
                    "reason": control.CONTROL_OK,
                    "result": {
                        "accepted": True,
                        "run_id": "resident.run.current",
                        "command": "stop",
                    },
                }
            raise AssertionError(operation)

    monkeypatch.setattr(control, "ResidentLocalControlClient", Client)
    result = control.request_active_resident_run_command(
        ROOT / "runs" / "resident",
        command="stop",
        reason="conversation safety",
        timeout_s=1.5,
    )

    assert result["ok"] is True
    assert result["active_run_found"] is True
    assert result["active_run_id"] == "resident.run.current"
    assert result["command"] == "stop"
    assert result["frontend_safety_route_only"] is True
    assert result["direct_runner_authority"] is False
    assert result["direct_input_authority"] is False
    assert [item[0] for item in calls] == [
        control.CONTROL_STATE_PROJECTION,
        control.CONTROL_RUN_COMMAND,
    ]


def test_active_resident_run_safety_helper_noops_when_there_is_no_active_run(monkeypatch) -> None:
    calls: list[str] = []

    class Client:
        def __init__(self, state_dir, *, timeout_s=0.0):
            pass

        def request(self, operation: str, payload=None, *, request_id=None):
            calls.append(operation)
            assert operation == control.CONTROL_STATE_PROJECTION
            return {
                "ok": True,
                "reason": control.CONTROL_OK,
                "result": {"active_run_id": ""},
            }

    monkeypatch.setattr(control, "ResidentLocalControlClient", Client)
    result = control.request_active_resident_run_command(
        ROOT / "runs" / "resident",
        command="cancel",
    )

    assert result["ok"] is True
    assert result["active_run_found"] is False
    assert result["reason"] == "NO_ACTIVE_RESIDENT_RUN"
    assert calls == [control.CONTROL_STATE_PROJECTION]


def test_standalone_conversation_exposes_resident_stop_cancel_without_direct_runtime_authority() -> None:
    source = (
        ROOT / "automation_studio" / "resident_conversation_window.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)

    assert 'stop_reply = QPushButton("停止回复", central)' in source
    assert 'runtime_stop = QPushButton("停止当前运行", central)' in source
    assert 'runtime_cancel = QPushButton("取消当前运行", central)' in source
    assert "request_active_resident_run_command(" in source
    assert 'binding.action_id in {"runtime.stop", "runtime.cancel"}' in source
    assert "RuntimeHotkeyPreferenceStore().load()" in source
    assert "GlobalRuntimeHotkeyManager(" in source
    assert "runtime_hotkey_manager.close()" in source
    assert "CONTROL_STATE_PROJECTION" in source

    # The Conversation surface never sends run_command itself and never imports
    # Runner/Input implementations.  Its safety helper remains the sole route.
    assert "CONTROL_RUN_COMMAND" not in source
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert "automation_studio.runtime_plan.runner" not in imported
    assert "automation_studio.input_service" not in imported


def test_studio_global_stop_cancel_falls_back_to_same_resident_safety_route_when_no_local_worker() -> None:
    source = (
        ROOT / "automation_studio" / "ui_qt" / "main_window.py"
    ).read_text(encoding="utf-8")
    ast.parse(source)

    assert 'action_id in {"runtime.stop", "runtime.cancel"}' in source
    assert "and not self._runtime_worker_is_running()" in source
    assert "request_active_resident_run_command(" in source
    assert 'command=("cancel" if action_id == "runtime.cancel" else "stop")' in source

    # Existing Studio-local routes remain intact; Resident is only a fallback
    # when there is no local Runtime Worker to own the same configured hotkey.
    assert '"runtime.stop": self.request_runtime_worker_stop' in source
    assert '"runtime.cancel": self.request_runtime_worker_cancel' in source
