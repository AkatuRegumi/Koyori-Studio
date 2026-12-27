from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_offline_status_is_safe_and_has_no_execution_authority(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller = KoyoriDesktopShellController(project_root=PROJECT_ROOT, state_dir=tmp_path / "resident_state")
    monkeypatch.setattr(controller, "_control_connected", lambda: False)
    status = controller.status()
    payload = status.to_dict()
    assert status.connected is False
    assert status.process_state == "OFFLINE"
    assert payload["direct_runner_authority"] is False
    assert payload["runtime_plan_generation_authority"] is False
    assert payload["capture_authority"] is False
    assert payload["input_authority"] is False
    assert payload["registry_mutation_authority"] is False
    assert payload["model_authority"] is False


def test_running_status_projects_learning_session_without_becoming_authority(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state_dir = tmp_path / "resident_state"
    _write_json(
        state_dir / "koyori_resident_status.json",
        {
            "process_state": "RUNNING",
            "process_id": 731,
            "started_at_ms": 1000,
            "updated_at_ms": 2000,
            "context": {"observation_mode": "LOW_FREQUENCY"},
            "host": {},
            "learning_orchestration": {
                "learning_session": {
                    "state": "ARMED_PAUSED",
                    "mode": "manual_supervised",
                    "session_id": "manual-1",
                    "provenance": {"target_window_identity": {"hwnd": 4242}},
                }
            },
        },
    )
    _write_json(state_dir / "koyori_resident.lock.owner.json", {"process_id": 731, "started_at_ms": 1000})
    controller = KoyoriDesktopShellController(project_root=PROJECT_ROOT, state_dir=state_dir)
    monkeypatch.setattr(controller, "_control_connected", lambda: True)
    status = controller.status()
    assert status.connected is True
    assert status.process_state == "RUNNING"
    assert status.process_id == 731
    assert status.learning_state == "ARMED_PAUSED"
    assert status.learning_mode == "manual_supervised"
    assert status.learning_session_id == "manual-1"
    assert status.learning_target_hwnd == 4242
    assert status.observation_state == "LOW_FREQUENCY"


def test_resident_launch_command_reuses_existing_product_process_and_context_blueprint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project_root = tmp_path / "project"
    blueprint = project_root / "examples" / "koyori_resident_virtual_desktop_context.blueprint_v2.json"
    blueprint.parent.mkdir(parents=True)
    blueprint.write_text("{}", encoding="utf-8")
    controller = KoyoriDesktopShellController(project_root=project_root, state_dir=project_root / "resident_state")
    monkeypatch.setattr(controller, "_python_for_child", lambda **_: Path("pythonw.exe"))
    command = controller.resident_launch_command()
    assert command[:3] == ("pythonw.exe", "-m", "automation_studio.resident_product_process")
    assert "LOW_FREQUENCY" in command
    assert str(blueprint) in command
    joined = " ".join(command).lower()
    assert "runtime_plan.runner" not in joined
    assert "canonical_application_run_service" not in joined


def test_ensure_running_does_not_launch_second_resident_when_already_connected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller = KoyoriDesktopShellController(project_root=PROJECT_ROOT, state_dir=tmp_path / "resident_state")
    connected = SimpleNamespace(connected=True)
    monkeypatch.setattr(controller, "status", lambda: connected)
    monkeypatch.setattr(controller, "resident_launch_command", lambda: (_ for _ in ()).throw(AssertionError("must not launch")))
    assert controller.ensure_resident_running() is connected


def test_surface_launchers_reuse_existing_modules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    controller = KoyoriDesktopShellController(project_root=PROJECT_ROOT, state_dir=tmp_path / "resident_state")
    seen: list[str] = []

    def fake_launch(module: str, args=()):
        seen.append(module)
        return SimpleNamespace(pid=1)

    monkeypatch.setattr(controller, "_launch_module", fake_launch)
    controller.launch_blueprint_studio()
    controller.launch_conversation()
    controller.launch_status_hud()
    assert seen == [
        "automation_studio.ui_qt.app",
        "automation_studio.resident_conversation_window",
        "automation_studio.resident_status_hud",
    ]


def test_shell_modules_have_no_execution_core_imports() -> None:
    forbidden_prefixes = (
        "automation_studio.runtime_plan",
        "automation_studio.runner",
        "automation_studio.runtime_plan.runner",
        "automation_studio.canonical_product_run_service",
        "automation_studio.capture",
        "automation_studio.input",
        "automation_studio.learned_capability_registry",
        "automation_studio.learned_capability_semantic_index",
    )
    for relative in (
        "automation_studio/koyori_desktop_shell_controller.py",
        "automation_studio/koyori_desktop_shell.py",
    ):
        tree = ast.parse((PROJECT_ROOT / relative).read_text(encoding="utf-8"))
        imports: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imports.append(node.module or "")
        assert not [name for name in imports if name.startswith(forbidden_prefixes)], (relative, imports)


def test_unified_start_bat_launches_desktop_shell_without_chaining_legacy_bats() -> None:
    text = (PROJECT_ROOT / "start_koyori.bat").read_text(encoding="utf-8").lower()
    assert "automation_studio.koyori_desktop_shell" in text
    assert "run_qt_shell_keep_open.bat" not in text
    assert "start_koyori_resident_background.bat" not in text
    assert "pythonw.exe" in text


def test_shell_is_detachable_addition_without_modifying_legacy_qt_entry_contract() -> None:
    app_text = (PROJECT_ROOT / "automation_studio" / "ui_qt" / "app.py").read_text(encoding="utf-8")
    assert "ModularShellWindow" in app_text
    assert "koyori_desktop_shell" not in app_text
