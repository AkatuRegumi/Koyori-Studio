from __future__ import annotations

import os
from copy import deepcopy
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_v2.demo import make_blank_project
from automation_studio.blueprint_v2.models import BlueprintV2Node, Position
from automation_studio.nodes.builtin import default_registry
from automation_studio.self_authoring_ui_readiness import (
    SELF_AUTHORING_UI_READINESS_CONTRACT,
    inspect_self_authoring_ui_readiness,
)
from tests.qt_workspace_cleanup import clean_close_window


ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "examples" / "phase13d_learned_behavior_reuse_product_gate" / "environment_seed.blueprint_v2.json"


def _profile(profile_id: str = "goal.adapter.phase14a.ui") -> dict:
    return {
        "schema": "goal_adapter_profile_v0_1",
        "profile_id": profile_id,
        "adapter_mode": "schema_constrained_llm",
        "model_provider_id": "provider.ollama.local",
        "model_id": "qwen2.5:7b-instruct",
        "response_schema_id": "goal_model_candidate_v0_1",
        "provider_timeout_ms": 90_000,
        "max_candidate_count": 1,
        "require_schema_constrained_output": True,
        "allow_provider_fallback": False,
        "preferred_strategy_allowlist": ["typed_keyboard_input"],
        "allowed_locales": ["zh-CN", "en-US"],
        "intent_allowlist": ["type_text"],
        "target_kind_allowlist": ["window"],
        "side_effect_allowlist": ["SEND_INPUT"],
        "minimum_confidence": 0.60,
        "max_text_length": 512,
        "require_exact_phrase_match": False,
        "phrase_mappings": [],
    }


def _ready_seed():
    project = load_blueprint_v2(SEED)
    project.nodes.append(
        BlueprintV2Node(
            "phase14a_goal_profile",
            "resource.goal_adapter_profile",
            "Goal Adapter Profile",
            Position(-520, 420),
            _profile(),
        )
    )
    return project


def test_blank_blueprint_is_not_falsely_ready_and_inspection_is_readonly() -> None:
    project = make_blank_project()
    before = deepcopy(project.to_dict())
    readiness = inspect_self_authoring_ui_readiness(project, default_registry(), dirty=True)
    assert readiness.ready is False
    assert project.to_dict() == before
    checks = {item.check_id: item for item in readiness.checks}
    assert checks["standard_validation"].ok is False
    assert checks["self_authoring_environment_contract"].ok is False
    assert checks["single_valid_goal_adapter_profile"].ok is False
    assert checks["capability_catalog_available"].ok is True


def test_real_phase13d_environment_seed_plus_valid_profile_is_ui_ready() -> None:
    project = _ready_seed()
    readiness = inspect_self_authoring_ui_readiness(
        project,
        default_registry(),
        project_path=SEED,
        dirty=False,
    )
    assert readiness.ready is True
    assert readiness.environment_contract_id == "phase13d.learned_text_entry_window.v1"
    assert readiness.goal_adapter_profile_id == "goal.adapter.phase14a.ui"
    assert readiness.capability_descriptor_count > 0
    assert readiness.capability_catalog_revision.startswith("cap_catalog.")
    assert all(item.ok for item in readiness.checks)


def test_duplicate_goal_profiles_fail_closed_instead_of_choosing_first() -> None:
    project = _ready_seed()
    project.nodes.append(
        BlueprintV2Node(
            "phase14a_goal_profile_2",
            "resource.goal_adapter_profile",
            "Goal Adapter Profile 2",
            Position(-260, 420),
            _profile("goal.adapter.phase14a.ui.2"),
        )
    )
    readiness = inspect_self_authoring_ui_readiness(project, default_registry(), project_path=SEED)
    checks = {item.check_id: item for item in readiness.checks}
    assert readiness.ready is False
    assert checks["single_valid_goal_adapter_profile"].ok is False
    assert "count=2" in checks["single_valid_goal_adapter_profile"].detail


def test_invalid_goal_profile_stays_authoring_validation_failure() -> None:
    project = _ready_seed()
    profile_node = next(node for node in project.nodes if node.id == "phase14a_goal_profile")
    profile_node.params["max_candidate_count"] = 2
    readiness = inspect_self_authoring_ui_readiness(project, default_registry(), project_path=SEED)
    checks = {item.check_id: item for item in readiness.checks}
    assert readiness.ready is False
    assert checks["single_valid_goal_adapter_profile"].ok is False
    assert readiness.issues


def test_readiness_contract_explicitly_has_no_authoring_or_runtime_authority() -> None:
    readiness = inspect_self_authoring_ui_readiness(_ready_seed(), default_registry(), project_path=SEED)
    payload = readiness.to_dict()
    assert payload["contract"] == SELF_AUTHORING_UI_READINESS_CONTRACT
    assert payload["authority"] == {
        "model_called": False,
        "blueprint_mutated": False,
        "runtime_plan_execution_authority": False,
        "runner_created": False,
        "input_authority": False,
        "promotion_performed": False,
        "behavior_learning_write": False,
        "strategy_memory_write": False,
    }


def test_qt_panel_renders_fact_snapshot_without_action_buttons() -> None:
    import pytest
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from automation_studio.ui_qt.panels.self_authoring_panel import SelfAuthoringPanel

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    panel = SelfAuthoringPanel()
    try:
        readiness = inspect_self_authoring_ui_readiness(_ready_seed(), default_registry(), project_path=SEED)
        panel.set_readiness(readiness)
        assert "READY_FOR_GOAL_AUTHORING" in panel.status_label.text()
        text = panel.checks_text.toPlainText()
        assert "Standard Validator" in text
        assert "Goal Adapter Profile" in text
        assert "Readiness authority: projection only" in text
        assert panel.findChildren(type(panel.refresh_button))
    finally:
        panel.close()
        app.processEvents()


def test_main_window_registers_koyori_panel_on_existing_graphcanvas_shell(tmp_path: Path) -> None:
    import pytest
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from automation_studio.ui_qt.main_window import ModularShellWindow

    # Do not let this focused UI smoke inherit the developer machine's persisted
    # document session.  ModularShellWindow(None) intentionally restores the last
    # workspace, so its active document may legitimately be a READY environment
    # seed.  This test is about the panel wiring and read-only projection, not
    # session restore; open an explicit saved blank Blueprint instead.
    blank_path = tmp_path / "phase14a_explicit_blank.blueprint_v2.json"
    save_blueprint_v2(make_blank_project(), blank_path)

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = ModularShellWindow(str(blank_path))
    try:
        shell = window.final_workbench_shell
        assert shell.graphcanvas_only is True
        assert shell.base_widget is window.document_workspace
        assert shell.panel("self_authoring") is window.self_authoring_panel
        assert "self_authoring" in shell.panel_keys()
        before = deepcopy(window.project.to_dict())
        dirty_before = window.active_document.dirty
        window.refresh_self_authoring_readiness()
        assert window.project.to_dict() == before
        assert window.active_document.dirty is dirty_before
        assert window.project_path == blank_path
        assert "NEEDS_SETUP" in window.self_authoring_panel.status_label.text()
    finally:
        clean_close_window(window, app)


def test_phase14a_source_wires_normal_panel_without_new_execution_path() -> None:
    readiness_source = (ROOT / "automation_studio" / "self_authoring_ui_readiness.py").read_text(encoding="utf-8")
    panel_source = (ROOT / "automation_studio" / "ui_qt" / "panels" / "self_authoring_panel.py").read_text(encoding="utf-8")
    main_source = (ROOT / "automation_studio" / "ui_qt" / "main_window.py").read_text(encoding="utf-8")
    assert '"self_authoring", "コヨリ", self.self_authoring_panel, side="right"' in main_source
    assert "refresh_self_authoring_readiness" in main_source
    assert "inspect_self_authoring_ui_readiness" in main_source
    assert "Goal → Adapter/Admission → Capability Discovery" in panel_source
    forbidden = (
        "runtime_plan.runner",
        "CanonicalProductRunService",
        "InputService(",
        "subprocess",
        "shell=True",
        "BehaviorPromotionService",
        "compose_self_authored_behavior(",
        "compose_reused_or_self_authored_behavior(",
    )
    assert all(token not in readiness_source for token in forbidden)


def test_phase14a_launcher_is_pinned_to_project_virtual_environment() -> None:
    launcher = (ROOT / "scripts" / "run_phase14a_self_authoring_ui_readiness_workbench_keep_open.bat").read_text(encoding="utf-8")
    assert 'set "PY=%~dp0..\\.venv\\Scripts\\python.exe"' in launcher
    assert 'if not exist "%PY%"' in launcher
    assert 'Run setup_environment_keep_open.bat first.' in launcher
    assert '"%PY%" -m pytest -q' in launcher
    assert '\npython -m pytest' not in launcher.lower()
    assert '\npython main.py architecture-guard' not in launcher.lower()
