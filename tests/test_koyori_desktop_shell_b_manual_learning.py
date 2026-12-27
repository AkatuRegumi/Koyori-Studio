from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.resident_local_control import (
    CONTROL_FOREGROUND_CONTEXT,
    CONTROL_LEARNING_MANUAL_BEGIN,
    CONTROL_LEARNING_STATUS,
    CONTROL_LEARNING_STOP,
    CONTROL_REGISTER_AUX_SURFACE,
    CONTROL_UNREGISTER_AUX_SURFACE,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class FakeClient:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def request(self, operation: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append((operation, dict(payload or {})))
        if not self.responses:
            raise AssertionError(f"unexpected request: {operation}")
        return self.responses.pop(0)


def _ok(result: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "reason": "CONTROL_OK", "result": result}


def _controller(tmp_path: Path, client: FakeClient, monkeypatch: pytest.MonkeyPatch) -> KoyoriDesktopShellController:
    controller = KoyoriDesktopShellController(project_root=PROJECT_ROOT, state_dir=tmp_path / "resident_state")
    monkeypatch.setattr(controller, "_client", lambda: client)
    return controller


def test_shell_controller_registers_auxiliary_surface_and_reads_recent_external_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient(
        [
            _ok({"surface": {"surface_id": "koyori.desktop_shell.main", "hwnd": 101}}),
            _ok({"target": {"hwnd": 4242, "title": "External Target", "process_id": 88}}),
            _ok({"removed": True}),
        ]
    )
    controller = _controller(tmp_path, client, monkeypatch)
    controller.register_auxiliary_surface(
        surface_id="koyori.desktop_shell.main", hwnd=101, process_id=77, role="desktop_shell"
    )
    context = controller.foreground_context(refresh=True)
    controller.unregister_auxiliary_surface("koyori.desktop_shell.main")
    assert context["target"]["hwnd"] == 4242
    assert client.calls == [
        (
            CONTROL_REGISTER_AUX_SURFACE,
            {"surface_id": "koyori.desktop_shell.main", "hwnd": 101, "process_id": 77, "role": "desktop_shell"},
        ),
        (CONTROL_FOREGROUND_CONTEXT, {"refresh": True}),
        (CONTROL_UNREGISTER_AUX_SURFACE, {"surface_id": "koyori.desktop_shell.main"}),
    ]


def test_begin_manual_learning_uses_existing_typed_resident_control_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient([_ok({"armed": True, "state": "ARMED_PAUSED"})])
    controller = _controller(tmp_path, client, monkeypatch)
    result = controller.begin_manual_learning(
        session_id="manual.test.1",
        target={
            "hwnd": 4242,
            "process_id": 88,
            "process_executable": r"C:\\Games\\target.exe",
            "window_binding_ref": "window:target",
        },
        demonstration_intent="open_panel",
    )
    assert result["armed"] is True
    operation, payload = client.calls[0]
    assert operation == CONTROL_LEARNING_MANUAL_BEGIN
    assert payload == {
        "session_id": "manual.test.1",
        "target_hwnd": 4242,
        "target_process_id": 88,
        "target_process_executable": r"C:\\Games\\target.exe",
        "window_binding_ref": "window:target",
        "demonstration_intent": "open_panel",
        "purpose": "product_learning",
        "policy_id": "learning.manual.default",
    }


def test_foreground_safe_completion_fails_closed_before_stop_when_target_is_not_foreground(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient(
        [
            _ok(
                {
                    "armed": True,
                    "mode": "manual_supervised",
                    "eligibility": {
                        "target_foreground_match": False,
                        "evidence_acceptance_allowed": False,
                        "reason": "MANUAL_TARGET_NOT_FOREGROUND",
                    },
                    "orchestration": {},
                }
            )
        ]
    )
    controller = _controller(tmp_path, client, monkeypatch)
    with pytest.raises(RuntimeError, match="KOYORI_MANUAL_LEARNING_TARGET_NOT_FOREGROUND"):
        controller.complete_manual_learning_foreground_safe()
    assert client.calls == [(CONTROL_LEARNING_STATUS, {"refresh": True})]


def test_foreground_safe_completion_requires_active_owned_recording(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient(
        [
            _ok(
                {
                    "armed": True,
                    "mode": "manual_supervised",
                    "eligibility": {
                        "target_foreground_match": True,
                        "evidence_acceptance_allowed": True,
                        "reason": "MANUAL_EXACT_TARGET_FOREGROUND",
                    },
                    "orchestration": {
                        "manual_recording_owned": False,
                        "human_demonstration_recording": {"active": False},
                    },
                }
            )
        ]
    )
    controller = _controller(tmp_path, client, monkeypatch)
    with pytest.raises(RuntimeError, match="KOYORI_MANUAL_RECORDING_NOT_ACTIVE"):
        controller.complete_manual_learning_foreground_safe()
    assert client.calls == [(CONTROL_LEARNING_STATUS, {"refresh": True})]


def test_foreground_safe_completion_commits_only_through_existing_learning_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient(
        [
            _ok(
                {
                    "armed": True,
                    "mode": "manual_supervised",
                    "eligibility": {
                        "target_foreground_match": True,
                        "evidence_acceptance_allowed": True,
                        "reason": "MANUAL_EXACT_TARGET_FOREGROUND",
                    },
                    "orchestration": {
                        "manual_recording_owned": True,
                        "human_demonstration_recording": {"active": True},
                    },
                }
            ),
            _ok(
                {
                    "stopped": True,
                    "orchestration_stop": {
                        "manual_recording_owned": True,
                        "manual_recording_terminal_action": "committed",
                    },
                }
            ),
        ]
    )
    controller = _controller(tmp_path, client, monkeypatch)
    result = controller.complete_manual_learning_foreground_safe()
    assert result["stopped"] is True
    assert client.calls == [
        (CONTROL_LEARNING_STATUS, {"refresh": True}),
        (CONTROL_LEARNING_STOP, {"reason": "desktop_shell_foreground_hotkey_complete"}),
    ]


def test_foreground_safe_completion_rejects_any_noncommitted_terminal_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient(
        [
            _ok(
                {
                    "armed": True,
                    "mode": "manual_supervised",
                    "eligibility": {
                        "target_foreground_match": True,
                        "evidence_acceptance_allowed": True,
                    },
                    "orchestration": {
                        "manual_recording_owned": True,
                        "human_demonstration_recording": {"active": True},
                    },
                }
            ),
            _ok(
                {
                    "stopped": True,
                    "orchestration_stop": {
                        "manual_recording_terminal_action": "aborted_out_of_scope_final_boundary_forbidden"
                    },
                }
            ),
        ]
    )
    controller = _controller(tmp_path, client, monkeypatch)
    with pytest.raises(RuntimeError, match="KOYORI_MANUAL_LEARNING_NOT_COMMITTED"):
        controller.complete_manual_learning_foreground_safe()


def test_shell_b_reuses_register_hotkey_and_does_not_create_second_input_observer() -> None:
    shell = (PROJECT_ROOT / "automation_studio" / "koyori_desktop_shell.py").read_text(encoding="utf-8")
    controller = (PROJECT_ROOT / "automation_studio" / "koyori_desktop_shell_controller.py").read_text(encoding="utf-8")
    control_input = (PROJECT_ROOT / "automation_studio" / "manual_learning_control_input.py").read_text(encoding="utf-8")
    ast.parse(shell)
    ast.parse(controller)
    ast.parse(control_input)
    assert "from automation_studio.manual_learning_control_input import MANUAL_LEARNING_COMPLETE_HOTKEY" in shell
    assert 'MANUAL_LEARNING_COMPLETE_HOTKEY = "Ctrl+Alt+Shift+F10"' in control_input
    assert "演示意图（产品学习必填，例如 open_panel）" in shell
    assert "未开始 · 产品学习需要演示意图" in shell
    assert "当前 Desktop Shell 的手动学习会进入产品学习 / recurrence 归组链" in shell
    assert "GlobalRuntimeHotkeyManager" in shell
    assert 'action_id="learning.complete_manual"' in shell
    assert "complete_manual_learning_foreground_safe" in controller
    assert "CONTROL_LEARNING_STOP" in controller
    assert "HumanDemonstrationRecordingSessionService" not in controller
    assert "WindowService" not in controller
    assert "second_input_observer" not in controller

    forbidden_prefixes = (
        "automation_studio.runtime_plan",
        "automation_studio.runner",
        "automation_studio.canonical_application_run_service",
        "automation_studio.services.input_service",
        "automation_studio.human_demonstration_recording_session",
        "automation_studio.learned_capability_registry",
        "automation_studio.learned_capability_semantic_index",
    )
    for relative in (
        "automation_studio/koyori_desktop_shell.py",
        "automation_studio/koyori_desktop_shell_controller.py",
    ):
        tree = ast.parse((PROJECT_ROOT / relative).read_text(encoding="utf-8"))
        imports: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imports.append(node.module or "")
        assert not [name for name in imports if name.startswith(forbidden_prefixes)], (relative, imports)


def test_learning_stop_uses_terminal_control_timeout_without_widening_normal_shell_controls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient([_ok({"stopped": True, "orchestration_stop": {"manual_recording_terminal_action": "committed"}})])
    client.timeout_s = 0.35  # type: ignore[attr-defined]
    controller = KoyoriDesktopShellController(
        project_root=PROJECT_ROOT,
        state_dir=tmp_path / "resident_state",
        control_timeout_s=0.35,
        terminal_control_timeout_s=6.0,
    )
    monkeypatch.setattr(controller, "_client", lambda: client)

    result = controller.stop_learning(reason="test_terminal_timeout")

    assert result["stopped"] is True
    assert client.calls == [(CONTROL_LEARNING_STOP, {"reason": "test_terminal_timeout"})]
    assert client.timeout_s == 6.0  # type: ignore[attr-defined]
    assert controller.control_timeout_s == 0.35


def test_cancel_learning_uses_live_learning_control_truth_not_lifecycle_status_file() -> None:
    shell = (PROJECT_ROOT / "automation_studio" / "koyori_desktop_shell.py").read_text(encoding="utf-8")
    start = shell.index("        def cancel_manual_learning(self) -> None:")
    end = shell.index("        def set_hotkey_status", start)
    block = shell[start:end]

    assert "controller.learning_status_for_ui(refresh=True)" in block
    assert "controller.stop_learning(reason=\"desktop_shell_explicit_cancel\")" in block
    assert "controller.status()" not in block
    assert "snapshot.learning_session_id" not in block
    assert "finally:" in block
    assert "self._apply_learning_ui(live)" in block
