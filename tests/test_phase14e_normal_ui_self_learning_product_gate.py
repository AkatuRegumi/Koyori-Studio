from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.nodes.builtin import default_registry
from automation_studio.phase14e_normal_ui_self_learning_product_gate import (
    CONTRACT,
    EXPECTED_TEXT,
    PREPARATION_SCHEMA,
    RAW_GOAL_TEXT,
    TITLE,
    fixture_seed_path,
    manual_instructions,
    prepare,
    preparation_path,
    reuse_path,
    training_path,
    working_seed_path,
)
from automation_studio.self_authoring_ui_readiness import inspect_self_authoring_ui_readiness
from automation_studio.project_editing_identity import has_explicit_project_editing_identity
from tests.qt_workspace_cleanup import clean_close_window


ROOT = Path(__file__).resolve().parents[1]


def test_phase14e_fixture_is_ready_normal_environment_seed_and_requires_capture_transport() -> None:
    path = fixture_seed_path(ROOT)
    project = load_blueprint_v2(path)
    registry = default_registry()
    validation = validate_blueprint_v2(project, registry, source_path=path)
    compiled = compile_saved_blueprint_product(path)
    readiness = inspect_self_authoring_ui_readiness(project, registry, project_path=path, dirty=False)

    assert validation.ok is True
    assert compiled.plan.meta["compiler"] == "blueprint_v2_to_runtime_plan"
    assert compiled.plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    assert readiness.ready is True
    assert has_explicit_project_editing_identity(project) is True
    assert "capture_transport" in readiness.required_resource_types
    assert readiness.missing_resource_types == ()
    assert project.meta["contains_goal_behavior"] is False
    assert project.meta["self_authoring_environment_seed_only"] is True
    assert any(node.spec == "resource.goal_adapter_profile" for node in project.nodes)



def test_phase14e_normal_qt_open_keeps_prepared_seed_clean_and_goal_ready() -> None:
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from automation_studio.ui_qt.main_window import ModularShellWindow

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = ModularShellWindow(str(fixture_seed_path(ROOT)))
    try:
        assert window.active_document.dirty is False
        readiness = inspect_self_authoring_ui_readiness(
            window.project,
            window.registry,
            project_path=window.project_path,
            dirty=window.active_document.dirty,
        )
        assert readiness.ready is True
        assert readiness.missing_resource_types == ()
    finally:
        clean_close_window(window, app)

def test_phase14e_fixture_targets_independent_surface_and_exact_verification_scene() -> None:
    project = load_blueprint_v2(fixture_seed_path(ROOT))
    window = next(item for item in project.resources if item.resource_type == "window_binding")
    observer = next(item for item in project.resources if item.resource_type == "observer_profile")
    contract = project.meta["self_authoring_environment_contract"]

    assert window.value["title_match"] == {"mode": "exact", "value": TITLE}
    assert contract["verification"]["scene_path"] == "measurements.phase14e_success.value"
    assert contract["verification"]["operator"] == ">="
    assert contract["verification"]["expected"] == 0.35
    assert observer.value["observers"][0]["output"]["scene_path"] == "measurements.phase14e_success"
    assert EXPECTED_TEXT in RAW_GOAL_TEXT
    assert TITLE in RAW_GOAL_TEXT


def test_phase14e_prepare_only_copies_seed_and_records_manual_ui_authority_fence(tmp_path: Path) -> None:
    # Prepare against a minimal temporary project root that contains only the fixture.
    fixture = fixture_seed_path(ROOT)
    target_fixture = tmp_path / "examples" / "phase14e_normal_ui_self_learning_product_gate" / fixture.name
    target_fixture.parent.mkdir(parents=True, exist_ok=True)
    target_fixture.write_bytes(fixture.read_bytes())

    payload = prepare(tmp_path)
    work = working_seed_path(tmp_path)
    assert work.is_file()
    assert work.read_bytes() == target_fixture.read_bytes()
    assert not training_path(tmp_path).exists()
    assert not reuse_path(tmp_path).exists()
    assert payload["schema"] == PREPARATION_SCHEMA
    assert payload["contract"] == CONTRACT
    assert payload["manual_product_ui_required"] is True
    assert payload["authority"] == {
        "gate_authors_goal_behavior": False,
        "gate_promotes_behavior": False,
        "gate_composes_reuse_parent": False,
        "gate_executes_runtime_plan": False,
        "gate_creates_runner": False,
        "gate_dispatches_input": False,
    }
    assert preparation_path(tmp_path).is_file()

    with pytest.raises(RuntimeError):
        prepare(tmp_path)


def test_phase14e_gate_helper_contains_no_authoring_promotion_or_runtime_route() -> None:
    source = (ROOT / "automation_studio" / "phase14e_normal_ui_self_learning_product_gate.py").read_text(encoding="utf-8")
    for forbidden in (
        "author_goal_to_new_blueprint(",
        "BehaviorPromotionService(",
        "promote_current_self_authored_behavior_to_library(",
        "compose_reused_or_self_authored_behavior(",
        "CanonicalProductRunService(",
        "RuntimePlanRunner(",
        "InputService(",
        "pyautogui",
        "shell=True",
    ):
        assert forbidden not in source
    assert '"gate_authors_goal_behavior": False' in source
    assert '"gate_promotes_behavior": False' in source
    assert '"gate_dispatches_input": False' in source


def test_phase14e_qt_panel_exposes_capture_transport_for_blank_seed_completion() -> None:
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from automation_studio.ui_qt.panels.self_authoring_panel import SelfAuthoringPanel

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    panel = SelfAuthoringPanel()
    events: list[str] = []
    panel.setup_resource_requested.connect(events.append)
    try:
        panel.capture_transport_button.click()
        assert events == ["capture_transport"]
        panel.set_authoring_busy(True)
        assert panel.capture_transport_button.isEnabled() is False
    finally:
        panel.close()
        app.processEvents()


def test_phase14e_bats_pin_project_venv_and_isolated_learning_state() -> None:
    run_path = ROOT / "scripts" / "run_phase14e_normal_ui_self_learning_product_gate_keep_open.bat"
    verify_path = ROOT / "scripts" / "verify_phase14e_normal_ui_self_learning_product_gate_keep_open.bat"
    run_bytes = run_path.read_bytes()
    verify_bytes = verify_path.read_bytes()
    for payload in (run_bytes, verify_bytes):
        assert payload.isascii()
        assert b"\r\n" in payload
        assert b"\n" not in payload.replace(b"\r\n", b"")
    run_bat = run_bytes.decode("ascii")
    verify_bat = verify_bytes.decode("ascii")
    for text in (run_bat, verify_bat):
        assert '.venv\\Scripts\\python.exe' in text
        assert 'AUTOMATION_STUDIO_BEHAVIOR_LEARNING_ROOT' in text
        assert 'AUTOMATION_STUDIO_LEARNED_BEHAVIOR_LIBRARY_ROOT' in text
        assert 'python -m pytest' not in text
    assert '--prepare' in run_bat
    assert '--manual' in run_bat
    assert 'phase14e_ui_self_authored_training.blueprint_v2.json' in run_bat
    assert 'phase14e_ui_learned_reuse_parent.blueprint_v2.json' in run_bat
    assert '--verify' in verify_bat


def test_phase14e_manual_instructions_keep_unicode_out_of_cmd_launcher(tmp_path: Path) -> None:
    text = manual_instructions(tmp_path)
    assert RAW_GOAL_TEXT in text
    assert 'コヨリ · 自写 / 学习' in text
    assert '显式晋升到 Learned Library' in text
    assert str(training_path(tmp_path)) in text
    assert str(reuse_path(tmp_path)) in text
    assert 'verify_phase14e_normal_ui_self_learning_product_gate_keep_open.bat' in text


def test_phase14e_verifier_discovers_ui_suggested_training_and_reuse_paths_without_weakening_identity(tmp_path: Path) -> None:
    from automation_studio.behavior_learning import BehaviorLearningEvidenceStore
    from automation_studio.behavior_promotion import BehaviorPromotionRequest, BehaviorPromotionService
    from automation_studio.behavior_reliability import BehaviorReliabilityEvaluator
    from automation_studio.behavior_reuse import compose_reused_or_self_authored_behavior
    from automation_studio.capability_discovery import build_capability_catalog_snapshot
    from automation_studio.environment_goal_contract import (
        ENVIRONMENT_GOAL_REQUEST_SCHEMA,
        TARGET_DESCRIPTOR_SCHEMA,
        canonicalize_environment_goal_request,
        semantic_goal_id,
    )
    from automation_studio.phase14e_normal_ui_self_learning_product_gate import (
        _resolve_reuse_blueprint_for_verification,
        _resolve_training_blueprint_for_verification,
    )
    from automation_studio.self_authoring_behavior import compose_self_authored_behavior

    registry = default_registry()
    runs = tmp_path / "runs" / "latest"
    runs.mkdir(parents=True)
    training = runs / "phase14e_ui_environment_seed.koyori_goal_20260809_010101.blueprint_v2.json"
    raw = {
        "schema": ENVIRONMENT_GOAL_REQUEST_SCHEMA,
        "goal_id": "",
        "intent": "type_text",
        "requested_state": EXPECTED_TEXT,
        "target": {
            "schema": TARGET_DESCRIPTOR_SCHEMA,
            "kind": "window",
            "binding_key": "",
            "resource_key": "",
            "application_id": "",
            "process_name": "",
            "title_contains": TITLE,
            "expected_identity": "",
            "metadata": {},
        },
        "side_effect_policy": "SEND_INPUT",
        "preferred_strategies": ["typed_keyboard_input"],
        "constraints": {},
        "metadata": {},
    }
    raw["goal_id"] = semantic_goal_id(raw)
    goal = canonicalize_environment_goal_request(raw)
    compose_self_authored_behavior(
        goal,
        registry,
        seed_blueprint_path=fixture_seed_path(ROOT),
        target_path=training,
    )

    from tests.ic5_fixtures import owned_run, with_effect_boundary
    from automation_studio.blueprint_v2 import save_blueprint_v2
    save_blueprint_v2(with_effect_boundary(load_blueprint_v2(training)), training)
    store = BehaviorLearningEvidenceStore()
    for index in range(3):
        owner, outcome = owned_run(training, f"phase14e-discovery-{index}")
        assert store.observe_terminal_receipt(training, outcome.receipt, application_run_owner=owner).committed is True
    evidence = store.evidence()[0]
    prep = {"prepared_at_epoch_ms": 0}
    resolved_training, training_mode = _resolve_training_blueprint_for_verification(tmp_path, prep, store)
    assert resolved_training == training.resolve(strict=False)
    assert training_mode == "bounded_runs_latest_semantics_plus_verified_evidence"

    evaluator = BehaviorReliabilityEvaluator(store)
    catalog_revision = build_capability_catalog_snapshot(registry).catalog_revision
    assessment = evaluator.assess_revision(
        evidence.behavior_revision_id,
        current_catalog_revision=catalog_revision,
        verify_source_integrity=True,
    )
    assert assessment.promotion_eligible is True
    promoted = tmp_path / "learned" / "learned.blueprint_v2.json"
    promotion = BehaviorPromotionService(evaluator, registry).promote(
        BehaviorPromotionRequest(
            behavior_revision_id=evidence.behavior_revision_id,
            destination_path=promoted,
            explicit_promotion_requested=True,
            request_id="phase14e.discovery.promotion",
        ),
        current_catalog_revision=catalog_revision,
    )
    assert Path(promotion.promoted_asset_path).resolve(strict=False) == promoted.resolve(strict=False)

    reuse = runs / "phase14e_ui_environment_seed.koyori_goal_20260809_010202.blueprint_v2.json"
    reused = compose_reused_or_self_authored_behavior(
        goal,
        registry,
        seed_blueprint_path=fixture_seed_path(ROOT),
        learned_behavior_paths=[promoted],
        target_path=reuse,
    )
    assert reused.mode == "learned_behavior_reuse"
    resolved_reuse, reuse_mode = _resolve_reuse_blueprint_for_verification(
        tmp_path,
        prep,
        selected_revision=evidence.behavior_revision_id,
    )
    assert resolved_reuse == reuse.resolve(strict=False)
    assert reuse_mode == "bounded_runs_latest_learned_reuse_semantics"
