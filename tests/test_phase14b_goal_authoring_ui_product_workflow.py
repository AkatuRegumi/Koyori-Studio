from __future__ import annotations

import os
from copy import deepcopy
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import BlueprintV2Node, load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_v2.models import Position
from automation_studio.goal_model_provider_host import BoundedGoalModelProviderHost
from automation_studio.nodes.builtin import default_registry
from automation_studio.project_editing_identity import (
    assign_new_project_editing_identity,
    project_uid,
)
from automation_studio.self_authoring_ui_goal import (
    SELF_AUTHORING_UI_GOAL_CONTRACT,
    SelfAuthoringUiGoalError,
    SelfAuthoringUiGoalRequest,
    author_goal_to_new_blueprint,
)
from automation_studio.self_authoring_ui_readiness import inspect_self_authoring_ui_readiness
from automation_studio.ui_qt.documents.manager import DocumentManager
from automation_studio.workspace_project import deterministic_ephemeral_workspace


ROOT = Path(__file__).resolve().parents[1]
BASE_SEED = ROOT / "examples" / "phase13d_learned_behavior_reuse_product_gate" / "environment_seed.blueprint_v2.json"
TITLE = "Automation Studio Phase 13D Learned Behavior Surface"
TOKEN = "KOYORI_PHASE14B_UI_OK"
PHRASE = "请在目标窗口输入 Phase14B 的测试文本"


def _deterministic_profile() -> dict:
    return {
        "schema": "goal_adapter_profile_v0_1",
        "profile_id": "goal.adapter.phase14b.deterministic",
        "adapter_mode": "deterministic_phrase_map",
        "allowed_locales": ["zh-CN", "en-US"],
        "intent_allowlist": ["type_text"],
        "target_kind_allowlist": ["window"],
        "side_effect_allowlist": ["SEND_INPUT"],
        "max_text_length": 512,
        "require_exact_phrase_match": True,
        "phrase_mappings": [
            {
                "mapping_id": "mapping.phase14b.type_text",
                "phrase": PHRASE,
                "locale": "zh-CN",
                "intent": "type_text",
                "requested_state": TOKEN,
                "target": {
                    "schema": "target_descriptor_v0_1",
                    "kind": "window",
                    "title_contains": TITLE,
                },
                "side_effect_policy": "SEND_INPUT",
                "preferred_strategies": ["typed_keyboard_input"],
                "constraints": {},
            }
        ],
    }


def _llm_profile() -> dict:
    return {
        "schema": "goal_adapter_profile_v0_1",
        "profile_id": "goal.adapter.phase14b.llm",
        "adapter_mode": "schema_constrained_llm",
        "model_provider_id": "provider.not.registered",
        "model_id": "missing-model",
        "response_schema_id": "goal_model_candidate_v0_1",
        "provider_timeout_ms": 2000,
        "max_candidate_count": 1,
        "require_schema_constrained_output": True,
        "allow_provider_fallback": False,
        "preferred_strategy_allowlist": ["typed_keyboard_input"],
        "allowed_locales": ["zh-CN"],
        "intent_allowlist": ["type_text"],
        "target_kind_allowlist": ["window"],
        "side_effect_allowlist": ["SEND_INPUT"],
        "minimum_confidence": 0.6,
        "max_text_length": 512,
        "require_exact_phrase_match": False,
        "phrase_mappings": [],
    }


def _saved_seed(tmp_path: Path, profile: dict) -> Path:
    project = load_blueprint_v2(BASE_SEED)
    assign_new_project_editing_identity(project)
    project.nodes.append(
        BlueprintV2Node(
            "phase14b_goal_profile",
            "resource.goal_adapter_profile",
            "Goal Adapter Profile",
            Position(-520, 420),
            deepcopy(profile),
        )
    )
    path = tmp_path / "phase14b_environment_seed.blueprint_v2.json"
    save_blueprint_v2(project, path)
    return path


def test_readiness_requires_saved_clean_seed_before_goal_authoring(tmp_path: Path) -> None:
    project = load_blueprint_v2(BASE_SEED)
    project.nodes.append(
        BlueprintV2Node(
            "phase14b_goal_profile",
            "resource.goal_adapter_profile",
            "Goal Adapter Profile",
            Position(-520, 420),
            _deterministic_profile(),
        )
    )
    unsaved = inspect_self_authoring_ui_readiness(project, default_registry(), project_path=None, dirty=False)
    assert unsaved.ready is False
    checks = {item.check_id: item for item in unsaved.checks}
    assert checks["stable_saved_environment_seed"].ok is False

    path = tmp_path / "saved.blueprint_v2.json"
    save_blueprint_v2(project, path)
    dirty = inspect_self_authoring_ui_readiness(project, default_registry(), project_path=path, dirty=True)
    assert dirty.ready is False
    assert {item.check_id: item for item in dirty.checks}["stable_saved_environment_seed"].ok is False

    clean = inspect_self_authoring_ui_readiness(project, default_registry(), project_path=path, dirty=False)
    assert clean.ready is True
    assert clean.stable_saved_seed is True
    assert clean.goal_adapter_mode == "deterministic_phrase_map"
    assert clean.allowed_locales == ("zh-CN", "en-US")


def test_normal_ui_goal_authoring_materializes_new_saved_blueprint_without_execution(tmp_path: Path) -> None:
    seed = _saved_seed(tmp_path, _deterministic_profile())
    target = tmp_path / "authored_goal.blueprint_v2.json"
    result = author_goal_to_new_blueprint(
        SelfAuthoringUiGoalRequest(seed, target, PHRASE, "zh-CN"),
        default_registry(),
    )
    assert result.saved_path == target.resolve()
    assert result.mode == "self_authoring_fallback"
    assert result.goal_id.startswith("goal.nl.")
    assert result.adapter.ok is True
    assert result.admission.ok is True
    assert target.exists()

    authored = load_blueprint_v2(target)
    assert authored.meta.get("self_authoring_draft", {}).get("goal_id") == result.goal_id
    assert authored.meta.get("contains_goal_behavior") is True
    compiled = compile_saved_blueprint_product(target)
    assert compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan"
    assert compiled.plan.meta.get("product_path") == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"

    payload = result.to_dict()
    assert payload["contract"] == SELF_AUTHORING_UI_GOAL_CONTRACT
    assert payload["authority"] == {
        "provider_candidate_only": True,
        "blueprint_authoring": True,
        "runtime_plan_execution": False,
        "runner_created": False,
        "direct_input": False,
        "promotion_performed": False,
        "behavior_learning_write": False,
        "strategy_memory_write": False,
    }


def test_goal_authored_blueprint_has_independent_saved_project_identity_and_coexists_with_seed_workspace(tmp_path: Path) -> None:
    seed = _saved_seed(tmp_path, _deterministic_profile())
    target = tmp_path / "authored_independent_identity.blueprint_v2.json"
    result = author_goal_to_new_blueprint(
        SelfAuthoringUiGoalRequest(seed, target, PHRASE, "zh-CN"),
        default_registry(),
    )

    seed_project = load_blueprint_v2(seed)
    authored_project = load_blueprint_v2(result.saved_path)
    seed_uid = project_uid(seed_project)
    authored_uid = project_uid(authored_project)
    assert seed_uid
    assert authored_uid
    assert authored_uid != seed_uid

    manager = DocumentManager()
    seed_document = manager.add_document(seed_project, project_path=seed, dirty=False)
    authored_document = manager.add_document(
        authored_project, project_path=result.saved_path, dirty=False
    )
    workspace = deterministic_ephemeral_workspace(manager.documents)
    assert len(workspace.project_memberships) == 2
    assert {item.project_uid for item in workspace.project_memberships} == {seed_uid, authored_uid}
    assert seed_document.dirty is False
    assert authored_document.dirty is False


def test_goal_authoring_never_overwrites_seed_or_existing_target(tmp_path: Path) -> None:
    seed = _saved_seed(tmp_path, _deterministic_profile())
    with pytest.raises(SelfAuthoringUiGoalError) as same:
        SelfAuthoringUiGoalRequest(seed, seed, PHRASE, "zh-CN")
    assert same.value.code == "SELF_AUTHORING_UI_TARGET_IS_SEED"

    existing = tmp_path / "existing.blueprint_v2.json"
    existing.write_text("keep", encoding="utf-8")
    before = existing.read_bytes()
    with pytest.raises(SelfAuthoringUiGoalError) as occupied:
        SelfAuthoringUiGoalRequest(seed, existing, PHRASE, "zh-CN")
    assert occupied.value.code == "SELF_AUTHORING_UI_TARGET_ALREADY_EXISTS"
    assert existing.read_bytes() == before


def test_missing_schema_constrained_provider_fails_closed_before_blueprint_creation(tmp_path: Path) -> None:
    seed = _saved_seed(tmp_path, _llm_profile())
    target = tmp_path / "must_not_exist.blueprint_v2.json"
    with pytest.raises(SelfAuthoringUiGoalError) as caught:
        author_goal_to_new_blueprint(
            SelfAuthoringUiGoalRequest(seed, target, "输入测试文本", "zh-CN"),
            default_registry(),
            provider_host=BoundedGoalModelProviderHost(project_root=ROOT),
        )
    assert caught.value.code == "SELF_AUTHORING_UI_PROVIDER_NOT_REGISTERED"
    assert target.exists() is False


def test_qt_panel_exposes_goal_authoring_only_after_ready_snapshot(tmp_path: Path) -> None:
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from automation_studio.ui_qt.panels.self_authoring_panel import SelfAuthoringPanel

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    panel = SelfAuthoringPanel()
    emitted: list[tuple[str, str]] = []
    panel.goal_authoring_requested.connect(lambda text, locale: emitted.append((text, locale)))
    try:
        panel.goal_text.setPlainText(PHRASE)
        assert panel.author_button.isEnabled() is False
        seed = _saved_seed(tmp_path, _deterministic_profile())
        readiness = inspect_self_authoring_ui_readiness(load_blueprint_v2(seed), default_registry(), project_path=seed)
        panel.set_readiness(readiness)
        assert panel.author_button.isEnabled() is True
        assert panel.locale_combo.count() == 2
        panel.author_button.click()
        assert emitted == [(PHRASE, "zh-CN")]
        panel.set_authoring_busy(True)
        assert panel.author_button.isEnabled() is False
        assert panel.goal_text.isReadOnly() is True
    finally:
        panel.close()
        app.processEvents()


def test_qt_worker_is_thin_authoring_wrapper_and_returns_normal_result(tmp_path: Path) -> None:
    pytest.importorskip("PySide6.QtCore")
    from automation_studio.ui_qt.self_authoring_goal_worker import (
        SelfAuthoringGoalWorker,
        SelfAuthoringGoalWorkerRequest,
    )

    seed = _saved_seed(tmp_path, _deterministic_profile())
    target = tmp_path / "worker_authored.blueprint_v2.json"
    worker = SelfAuthoringGoalWorker(
        SelfAuthoringGoalWorkerRequest(seed, target, PHRASE, "zh-CN", project_root=ROOT)
    )
    succeeded: list[object] = []
    failed: list[str] = []
    worker.succeeded.connect(succeeded.append)
    worker.failed.connect(failed.append)
    worker.run()
    assert failed == []
    assert len(succeeded) == 1
    assert target.exists()
    assert Path(succeeded[0].saved_path) == target.resolve()


def test_main_window_wires_goal_authoring_to_new_normal_document_without_new_runner() -> None:
    main = (ROOT / "automation_studio" / "ui_qt" / "main_window.py").read_text(encoding="utf-8")
    panel = (ROOT / "automation_studio" / "ui_qt" / "panels" / "self_authoring_panel.py").read_text(encoding="utf-8")
    worker = (ROOT / "automation_studio" / "ui_qt" / "self_authoring_goal_worker.py").read_text(encoding="utf-8")
    service = (ROOT / "automation_studio" / "self_authoring_ui_goal.py").read_text(encoding="utf-8")
    assert "goal_authoring_requested.connect" in main
    assert "start_self_authoring_goal_authoring" in main
    assert "SelfAuthoringGoalWorkerRequest" in main
    assert "self.load_project(saved_path, activate=True)" in main
    assert "生成新的 Blueprint" in panel
    assert "author_goal_to_new_blueprint" in worker
    for token in (
        "runtime_plan.runner",
        "CanonicalProductRunService",
        "InputService(",
        "BehaviorPromotionService",
        "request_canonical_application_command",
        "reserve_canonical_application_run",
        "shell=True",
    ):
        assert token not in service
        assert token not in worker


def test_phase14b_launcher_stays_on_project_venv() -> None:
    launcher = (ROOT / "scripts" / "run_phase14b_goal_authoring_ui_product_workflow_keep_open.bat").read_text(encoding="utf-8")
    assert 'set "PY=%~dp0..\\.venv\\Scripts\\python.exe"' in launcher
    assert 'if not exist "%PY%"' in launcher
    assert '"%PY%" -m pytest -q' in launcher
    assert "test_phase14b_goal_authoring_ui_product_workflow.py" in launcher
    assert "python -m pytest" not in launcher.lower().replace('"%py%" -m pytest', "")
