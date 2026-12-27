from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest

from automation_studio.koyori_desktop_shell import _parse_scope_items
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.resident_local_control import (
    CONTROL_LEARNING_AMBIENT_BEGIN,
    CONTROL_LEARNING_AMBIENT_CONSOLIDATION_STATUS,
    CONTROL_LEARNING_STATUS,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class FakeClient:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.timeout_s = 0.35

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


def _ambient_status(*, active: bool, reason: str, idle_ms: int, samples: int = 0) -> dict[str, Any]:
    return {
        "armed": True,
        "session_id": "desktop.ambient.test",
        "mode": "autonomous_ambient",
        "purpose": "product_learning",
        "state": "ACTIVE" if active else "ARMED_PAUSED",
        "eligibility": {
            "state": "ACTIVE" if active else "ARMED_PAUSED",
            "evidence_acceptance_allowed": active,
            "reason": reason,
            "foreground_process_executable": r"C:\\Games\\ambient-demo.exe",
            "user_idle_ms": idle_ms,
            "application_scope_allowed": True,
        },
        "provenance": {
            "policy": {
                "ambient_idle_threshold_ms": 60_000,
                "allowed_process_executables": ["ambient-demo.exe"],
                "excluded_process_executables": ["blocked.exe"],
                "excluded_scope_tags": ["private"],
                "automatic_application_launch": False,
                "automatic_input_dispatch": False,
            }
        },
        "orchestration": {
            "ambient_sample_count": samples,
            "last_reason": "AMBIENT_EXISTING_RESIDENT_VISUAL_EVIDENCE_SAMPLED" if active else "AMBIENT_SAMPLING_PAUSED_BY_LS1_GATE",
            "second_capture_producer": False,
            "input_dispatch_authority": False,
            "runner_authority": False,
        },
        "ambient_consolidation": {
            "stable_pattern_count": 2,
            "grounding_review_submitted_pattern_count": 1,
            "ambient_observation_only": True,
            "human_demonstration_synthesized": False,
            "runner_authority": False,
            "input_dispatch_authority": False,
        },
    }


def test_al1_begin_ambient_uses_existing_typed_resident_control_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient([_ok({"armed": True, "mode": "autonomous_ambient", "state": "ARMED_PAUSED"})])
    controller = _controller(tmp_path, client, monkeypatch)
    result = controller.begin_ambient_learning(
        session_id="desktop.ambient.test",
        allowed_process_executables=["ambient-demo.exe"],
        excluded_process_executables=["blocked.exe"],
        excluded_scope_tags=["private"],
        idle_threshold_ms=60_000,
    )
    assert result["armed"] is True
    assert client.calls == [
        (
            CONTROL_LEARNING_AMBIENT_BEGIN,
            {
                "session_id": "desktop.ambient.test",
                "allowed_process_executables": ["ambient-demo.exe"],
                "excluded_process_executables": ["blocked.exe"],
                "excluded_scope_tags": ["private"],
                "idle_threshold_ms": 60_000,
                "purpose": "product_learning",
                "policy_id": "learning.ambient.default",
            },
        )
    ]


def test_al1_begin_ambient_requires_explicit_allowlist_and_bounded_idle_threshold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller = _controller(tmp_path, FakeClient([]), monkeypatch)
    with pytest.raises(ValueError, match="KOYORI_AMBIENT_LEARNING_ALLOWLIST_REQUIRED"):
        controller.begin_ambient_learning(
            session_id="ambient.no.allowlist",
            allowed_process_executables=[],
            idle_threshold_ms=60_000,
        )
    with pytest.raises(ValueError, match="KOYORI_AMBIENT_LEARNING_IDLE_THRESHOLD_OUT_OF_RANGE"):
        controller.begin_ambient_learning(
            session_id="ambient.bad.idle",
            allowed_process_executables=["ambient-demo.exe"],
            idle_threshold_ms=59_999,
        )


def test_al1_active_ui_projection_preserves_exact_resident_reason_and_readonly_facts() -> None:
    projected = KoyoriDesktopShellController.ambient_learning_ui_state(
        _ambient_status(active=True, reason="AMBIENT_IDLE_AND_SCOPE_ALLOWED", idle_ms=75_000, samples=4)
    )
    assert projected["surface_kind"] == "ambient"
    assert projected["phase"] == "ACTIVE"
    assert projected["eligibility_reason"] == "AMBIENT_IDLE_AND_SCOPE_ALLOWED"
    assert projected["ambient_sample_count"] == 4
    assert projected["stable_pattern_count"] == 2
    assert projected["grounding_review_submitted_pattern_count"] == 1
    assert projected["allowed_process_executables"] == ["ambient-demo.exe"]
    assert projected["second_capture_producer"] is False
    assert projected["input_dispatch_authority"] is False
    assert projected["runner_authority"] is False
    assert "只读观察 ACTIVE" in projected["display"]


def test_al1_paused_ui_projection_preserves_idle_and_allowlist_pause_reasons() -> None:
    idle = KoyoriDesktopShellController.ambient_learning_ui_state(
        _ambient_status(active=False, reason="AMBIENT_IDLE_THRESHOLD_NOT_MET", idle_ms=12_000)
    )
    assert idle["phase"] == "ARMED_PAUSED"
    assert idle["eligibility_reason"] == "AMBIENT_IDLE_THRESHOLD_NOT_MET"
    assert "AMBIENT_IDLE_THRESHOLD_NOT_MET" in idle["display"]

    not_allowed = KoyoriDesktopShellController.ambient_learning_ui_state(
        _ambient_status(active=False, reason="AMBIENT_FOREGROUND_APPLICATION_NOT_ALLOWED", idle_ms=75_000)
    )
    assert not_allowed["phase"] == "ARMED_PAUSED"
    assert not_allowed["eligibility_reason"] == "AMBIENT_FOREGROUND_APPLICATION_NOT_ALLOWED"
    assert "AMBIENT_FOREGROUND_APPLICATION_NOT_ALLOWED" in not_allowed["display"]


def test_al1_generic_learning_status_dispatches_ambient_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient([_ok(_ambient_status(active=False, reason="AMBIENT_IDLE_THRESHOLD_NOT_MET", idle_ms=1_000))])
    controller = _controller(tmp_path, client, monkeypatch)
    result = controller.learning_status_for_ui(refresh=True)
    assert result["surface_kind"] == "ambient"
    assert result["mode"] == "autonomous_ambient"
    assert result["phase"] == "ARMED_PAUSED"
    assert client.calls == [(CONTROL_LEARNING_STATUS, {"refresh": True})]


def test_al1_consolidation_status_is_read_only_typed_resident_control(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient([_ok({"stable_pattern_count": 3, "ambient_observation_only": True})])
    controller = _controller(tmp_path, client, monkeypatch)
    result = controller.ambient_consolidation_status()
    assert result["stable_pattern_count"] == 3
    assert client.calls == [(CONTROL_LEARNING_AMBIENT_CONSOLIDATION_STATUS, {})]


def test_al1_scope_parser_accepts_common_delimiters_without_hidden_expansion() -> None:
    assert _parse_scope_items("game.exe, helper.exe；private.exe，game.exe") == [
        "game.exe", "helper.exe", "private.exe"
    ]


def test_al1_desktop_shell_exposes_readonly_ambient_surface_without_backend_or_execution_authority() -> None:
    shell_path = PROJECT_ROOT / "automation_studio" / "koyori_desktop_shell.py"
    controller_path = PROJECT_ROOT / "automation_studio" / "koyori_desktop_shell_controller.py"
    shell = shell_path.read_text(encoding="utf-8")
    controller = controller_path.read_text(encoding="utf-8")
    ast.parse(shell)
    ast.parse(controller)

    for token in (
        "Ambient Learning · 只读自动环境观察",
        "开始只读自动观察",
        "停止自动观察",
        "autonomous_ambient",
        "begin_ambient_learning",
        "CONTROL_LEARNING_AMBIENT_BEGIN",
        "打开学习审核中心",
    ):
        assert token in shell + controller

    # Product surface must only call authenticated Resident typed control.  It
    # does not import learning services, Capture, RuntimePlan/Runner, or input.
    forbidden_import_prefixes = (
        "automation_studio.learning_session_provenance",
        "automation_studio.resident_learning_orchestration",
        "automation_studio.resident_ambient_learning_evidence_consolidation",
        "automation_studio.runtime_plan",
        "automation_studio.runner",
        "automation_studio.canonical_application_run_service",
        "automation_studio.services.input_service",
        "automation_studio.capture",
    )
    for path in (shell_path, controller_path):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.append(node.module)
        assert not any(name.startswith(forbidden_import_prefixes) for name in imported)

    assert "automatic_application_launch = True" not in shell
    assert "input_dispatch_authority = True" not in controller
    assert "runner_authority = True" not in controller


def test_al1_desktop_shell_groups_manual_and_ambient_learning_into_compact_mode_tabs() -> None:
    shell = (PROJECT_ROOT / "automation_studio" / "koyori_desktop_shell.py").read_text(encoding="utf-8")
    assert 'self.learning_mode_tabs = QTabWidget(central)' in shell
    assert 'self.learning_mode_tabs.addTab(learning_frame, "手动学习")' in shell
    assert 'self.learning_mode_tabs.addTab(ambient_frame, "自动环境观察")' in shell
    assert 'root.addWidget(self.learning_mode_tabs)' in shell
    assert 'root.addWidget(learning_frame)' not in shell
    assert 'root.addWidget(ambient_frame)' not in shell
    assert 'self.learning_mode_tabs.setCurrentIndex(1)' in shell
