from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest

from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.resident_local_control import CONTROL_LEARNING_MANUAL_BEGIN, CONTROL_LEARNING_STATUS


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


def test_manual_learning_ui_state_distinguishes_stopped_armed_and_recording() -> None:
    stopped = KoyoriDesktopShellController.manual_learning_ui_state({"armed": False})
    assert stopped["phase"] == "STOPPED"
    assert "未开始" in stopped["display"]

    armed = KoyoriDesktopShellController.manual_learning_ui_state(
        {
            "armed": True,
            "mode": "manual_supervised",
            "state": "ARMED_PAUSED",
            "session_id": "manual.live.1",
            "provenance": {"target_window_identity": {"hwnd": 4242}},
            "eligibility": {
                "target_foreground_match": False,
                "evidence_acceptance_allowed": False,
                "reason": "MANUAL_TARGET_NOT_FOREGROUND",
            },
            "orchestration": {"manual_recording_owned": False},
        }
    )
    assert armed["phase"] == "ARMED_PAUSED"
    assert armed["armed"] is True
    assert armed["session_id"] == "manual.live.1"
    assert armed["target_hwnd"] == 4242
    assert "已武装" in armed["display"]

    recording = KoyoriDesktopShellController.manual_learning_ui_state(
        {
            "armed": True,
            "mode": "manual_supervised",
            "state": "ARMED_ACTIVE",
            "session_id": "manual.live.2",
            "provenance": {"target_window_identity": {"hwnd": 5252}},
            "eligibility": {
                "target_foreground_match": True,
                "evidence_acceptance_allowed": True,
                "reason": "MANUAL_EXACT_TARGET_FOREGROUND",
            },
            "orchestration": {
                "manual_recording_owned": True,
                "human_demonstration_recording": {
                    "active": True,
                    "input_event_count": 3,
                    "scene_anchor_count": 2,
                },
            },
        }
    )
    assert recording["phase"] == "RECORDING"
    assert recording["recording_active"] is True
    assert "正在录制" in recording["display"]
    assert "3" in recording["display"]


def test_learning_status_for_ui_uses_live_typed_control(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = FakeClient(
        [
            _ok(
                {
                    "armed": True,
                    "mode": "manual_supervised",
                    "state": "ARMED_PAUSED",
                    "session_id": "manual.live.3",
                    "provenance": {"target_window_identity": {"hwnd": 6161}},
                    "eligibility": {"reason": "MANUAL_TARGET_NOT_FOREGROUND"},
                    "orchestration": {},
                }
            )
        ]
    )
    controller = _controller(tmp_path, client, monkeypatch)
    ui = controller.learning_status_for_ui(refresh=True)
    assert ui["armed"] is True
    assert ui["session_id"] == "manual.live.3"
    assert client.calls == [(CONTROL_LEARNING_STATUS, {"refresh": True})]


def test_begin_manual_learning_refuses_unconfirmed_arm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = FakeClient([_ok({"armed": False, "state": "STOPPED"})])
    controller = _controller(tmp_path, client, monkeypatch)
    with pytest.raises(RuntimeError, match="KOYORI_MANUAL_LEARNING_ARM_NOT_CONFIRMED"):
        controller.begin_manual_learning(session_id="manual.fail", target={"hwnd": 7171})
    assert client.calls[0][0] == CONTROL_LEARNING_MANUAL_BEGIN


def test_shell_ui_has_persistent_learning_feedback_and_no_silent_missing_target_return() -> None:
    shell_path = PROJECT_ROOT / "automation_studio" / "koyori_desktop_shell.py"
    source = shell_path.read_text(encoding="utf-8")
    ast.parse(source)
    assert "self.learning_state_value" in source
    assert "self.learning_detail_value" in source
    assert "正在武装手动学习" in source
    assert "已武装" in source
    assert "正在录制" in source
    assert "还没有选择学习目标" in source
    assert "KOYORI_MANUAL_LEARNING_ARM_LOST_IMMEDIATELY" in source
    assert "确认学习面板显示‘已武装’或‘正在录制’" in source
