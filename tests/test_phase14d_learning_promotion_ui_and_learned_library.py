from __future__ import annotations

from tests.ic5_fixtures import with_effect_boundary, owned_run

from copy import deepcopy
import json
from pathlib import Path
import shutil

import pytest

from automation_studio.behavior_learning import BehaviorLearningEvidenceStore
from automation_studio.behavior_learning_repository import DurableBehaviorLearningRepository
from automation_studio.blueprint_draft_authoring import BLUEPRINT_DRAFT_MATERIALIZATION_SCHEMA
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import BlueprintV2Resource, Position
from automation_studio.capability_discovery import build_capability_catalog_snapshot
from automation_studio.learned_behavior_library import (
    LEARNED_BEHAVIOR_LIBRARY_CONTRACT,
    LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV,
    LearnedBehaviorLibraryError,
    LearnedBehaviorLibraryRepository,
    resolve_learned_behavior_library_root,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.self_authoring_ui_goal import SelfAuthoringUiGoalRequest, author_goal_to_new_blueprint
from automation_studio.self_authoring_behavior import SELF_AUTHORING_ENVIRONMENT_SCHEMA
from automation_studio.self_authoring_ui_learning import (
    SelfAuthoringUiLearningRevision,
    SelfAuthoringUiLearningStatus,
    inspect_self_authoring_ui_learning_status,
    learned_behavior_paths_for_goal_authoring,
    promote_current_self_authored_behavior_to_library,
)


ROOT = Path(__file__).resolve().parents[1]
BASE_SEED = ROOT / "examples" / "phase13d_learned_behavior_reuse_product_gate" / "environment_seed.blueprint_v2.json"
PHRASE = "请在目标窗口输入 Phase14D 的测试文本"
TOKEN = "KOYORI_PHASE14D_UI_OK"
TITLE = "Automation Studio Phase 13D Learned Behavior Surface"


def _catalog_revision() -> str:
    return build_capability_catalog_snapshot(default_registry()).catalog_revision


def _project() -> BlueprintV2Project:
    return with_effect_boundary(BlueprintV2Project(
        name="Phase 14D Learned Candidate",
        entry_node="seed_start",
        nodes=[
            BlueprintV2Node("seed_start", "core.start", "Seed Start", Position(-500, 0)),
            BlueprintV2Node(
                "action",
                "core.log",
                "Generated Action",
                Position(-180, 0),
                {"message": "do verified thing"},
            ),
            BlueprintV2Node(
                "success",
                "core.log",
                "Verified Success",
                Position(160, -80),
                {"message": "SELF_AUTHORED_GOAL_VERIFIED"},
            ),
            BlueprintV2Node(
                "failure",
                "core.fail",
                "Fail Closed",
                Position(160, 120),
                {"reason": "SELF_AUTHORED_POSTCONDITION_FAILED"},
            ),
        ],
        edges=[
            BlueprintV2Edge("e_seed_action", "exec", "seed_start", "success", "action", "exec_in"),
            BlueprintV2Edge("e_action_success", "exec", "action", "success", "success", "exec_in"),
            BlueprintV2Edge("e_action_failure", "exec", "action", "failure", "failure", "exec_in"),
        ],
        resources=[
            BlueprintV2Resource(
                id="window_binding",
                resource_type="window_binding",
                name="Portable target binding",
                value={
                    "schema": "window_binding_resource_v0_1",
                    "binding_id": "window_binding:phase14d",
                    "title_match": {"mode": "exact", "value": "Portable Phase14D Target"},
                    "process_executable": "python.exe",
                    "resource_revision": "rev-1",
                },
            )
        ],
        meta={
            "contains_goal_behavior": True,
            "self_authoring_environment_seed_only": False,
            "self_authoring_draft": {
                "schema": BLUEPRINT_DRAFT_MATERIALIZATION_SCHEMA,
                "proposal_id": "proposal.phase14d",
                "recipe_id": "recipe.phase14d",
                "goal_id": "goal.semantic.phase14d",
                "catalog_revision": _catalog_revision(),
                "seed_source_sha256": "sha256:seed-phase14d",
            },
            "self_authoring_environment_contract": {
                "schema": SELF_AUTHORING_ENVIRONMENT_SCHEMA,
                "contract_id": "environment.phase14d",
                "composition_family": "verified_atomic_side_effect",
                "allowed_goal_intents": ["demo_action"],
                "allowed_side_effect_policies": ["SEND_INPUT"],
                "action_affordance": {
                    "required_tags": ["input_action"],
                    "goal_parameter_bindings": {},
                    "literal_params": {},
                },
                "verification": {
                    "scene_path": "facts.done",
                    "operator": "truthy",
                    "expected": True,
                    "require_fresh": True,
                    "settle_seconds": 0.0,
                },
                "success_message": "SELF_AUTHORED_GOAL_VERIFIED",
                "failure_reason": "SELF_AUTHORED_POSTCONDITION_FAILED",
            },
        },
    ))


def _receipt(path: Path, run_id: str) -> dict:
    return owned_run(path, run_id)[1].receipt.to_dict()


def _deterministic_profile() -> dict:
    return {
        "schema": "goal_adapter_profile_v0_1",
        "profile_id": "goal.adapter.phase14d.deterministic",
        "adapter_mode": "deterministic_phrase_map",
        "allowed_locales": ["zh-CN"],
        "intent_allowlist": ["type_text"],
        "target_kind_allowlist": ["window"],
        "side_effect_allowlist": ["SEND_INPUT"],
        "max_text_length": 512,
        "require_exact_phrase_match": True,
        "phrase_mappings": [
            {
                "mapping_id": "mapping.phase14d.type_text",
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


def _saved_seed(tmp_path: Path) -> Path:
    project = load_blueprint_v2(BASE_SEED)
    project.nodes.append(
        BlueprintV2Node(
            "phase14d_goal_profile",
            "resource.goal_adapter_profile",
            "Goal Adapter Profile",
            Position(-520, 420),
            deepcopy(_deterministic_profile()),
        )
    )
    path = tmp_path / "phase14d_environment_seed.blueprint_v2.json"
    save_blueprint_v2(project, path)
    return path


def _eligible_state(tmp_path: Path):
    source = tmp_path / "current.blueprint_v2.json"
    save_blueprint_v2(_project(), source)
    learning_repo = DurableBehaviorLearningRepository(tmp_path / "learning" / "behavior_learning_evidence_v1.json")
    store = BehaviorLearningEvidenceStore(durable_repository=learning_repo)
    for index in range(3):
        result = store.observe_terminal_receipt(source, _receipt(source, f"run-phase14d-{index}"), application_run_owner=owned_run(source, f"run-phase14d-{index}")[0])
        assert result.committed is True
    revision_id = store.evidence()[0].behavior_revision_id
    library_repo = LearnedBehaviorLibraryRepository(tmp_path / "learned_library")
    return source, learning_repo, library_repo, revision_id


def test_library_root_is_relocatable_and_does_not_crawl_unindexed_blueprints(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "custom-library"
    monkeypatch.setenv(LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV, str(root))
    assert resolve_learned_behavior_library_root() == root.resolve(strict=False)
    repo = LearnedBehaviorLibraryRepository(root)
    orphan = repo.assets_dir / "orphan.blueprint_v2.json"
    orphan.parent.mkdir(parents=True, exist_ok=True)
    save_blueprint_v2(_project(), orphan)
    assert repo.discoverable_asset_paths() == ()
    snapshot = repo.snapshot(validate_assets=True)
    assert snapshot["entry_count"] == 0
    assert snapshot["directory_crawl"] is False
    assert snapshot["contract"] == LEARNED_BEHAVIOR_LIBRARY_CONTRACT


def test_current_exact_eligible_revision_projects_promotion_ready_then_registers_normal_asset(tmp_path: Path) -> None:
    source, learning_repo, library_repo, revision_id = _eligible_state(tmp_path)
    project = load_blueprint_v2(source)
    status = inspect_self_authoring_ui_learning_status(
        project,
        default_registry(),
        project_path=source,
        dirty=False,
        learning_repository=learning_repo,
        library_repository=library_repo,
    )
    assert status.applicable is True
    assert status.promotion_ready_revision_ids == (revision_id,)
    assert status.verified_evidence_count == 3
    current = status.revisions[0]
    assert current.status == "ELIGIBLE"
    assert current.matches_current_saved_blueprint is True
    assert current.already_promoted is False

    promoted = promote_current_self_authored_behavior_to_library(
        project,
        default_registry(),
        project_path=source,
        dirty=False,
        behavior_revision_id=revision_id,
        learning_repository=learning_repo,
        library_repository=library_repo,
    )
    assert Path(promoted.promotion.promoted_asset_path).is_file()
    assert promoted.library_registration["ok"] is True
    assert promoted.library_registration["registered"] is True
    assert promoted.library_snapshot["usable_entry_count"] == 1
    learned = load_blueprint_v2(promoted.promotion.promoted_asset_path)
    assert learned.project_capability_exports
    assert learned.meta["behavior_promotion"]["behavior_revision_id"] == revision_id

    after = inspect_self_authoring_ui_learning_status(
        project,
        default_registry(),
        project_path=source,
        dirty=False,
        learning_repository=learning_repo,
        library_repository=library_repo,
    )
    assert after.promotion_ready_revision_ids == ()
    assert after.revisions[0].already_promoted is True


def test_dirty_or_nonmatching_current_blueprint_cannot_promote_old_eligible_revision(tmp_path: Path) -> None:
    source, learning_repo, library_repo, revision_id = _eligible_state(tmp_path)
    project = load_blueprint_v2(source)
    dirty = inspect_self_authoring_ui_learning_status(
        project,
        default_registry(),
        project_path=source,
        dirty=True,
        learning_repository=learning_repo,
        library_repository=library_repo,
    )
    assert dirty.revisions[0].status == "ELIGIBLE"
    assert dirty.revisions[0].promotion_ready is False
    with pytest.raises(Exception, match="PROMOTION_NOT_READY"):
        promote_current_self_authored_behavior_to_library(
            project,
            default_registry(),
            project_path=source,
            dirty=True,
            behavior_revision_id=revision_id,
            learning_repository=learning_repo,
            library_repository=library_repo,
        )

    mutated = load_blueprint_v2(source)
    mutated.nodes[1].params["message"] = "edited after training"
    save_blueprint_v2(mutated, source)
    mismatch = inspect_self_authoring_ui_learning_status(
        mutated,
        default_registry(),
        project_path=source,
        dirty=False,
        learning_repository=learning_repo,
        library_repository=library_repo,
    )
    assert mismatch.revisions[0].promotion_ready is False
    assert mismatch.revisions[0].matches_current_saved_blueprint is False


def test_registered_library_survives_root_relocation_via_relative_asset_paths(tmp_path: Path) -> None:
    source, learning_repo, library_repo, revision_id = _eligible_state(tmp_path)
    project = load_blueprint_v2(source)
    result = promote_current_self_authored_behavior_to_library(
        project,
        default_registry(),
        project_path=source,
        dirty=False,
        behavior_revision_id=revision_id,
        learning_repository=learning_repo,
        library_repository=library_repo,
    )
    old_root = library_repo.root
    moved_root = tmp_path / "moved-library"
    shutil.copytree(old_root, moved_root)
    moved = LearnedBehaviorLibraryRepository(moved_root)
    snapshot = moved.snapshot(validate_assets=True)
    assert snapshot["usable_entry_count"] == 1
    paths = moved.discoverable_asset_paths()
    assert len(paths) == 1
    assert paths[0].is_file()
    assert str(paths[0]).startswith(str(moved_root.resolve(strict=False)))
    assert Path(result.promotion.promoted_asset_path).is_file()


def test_library_corruption_blocks_goal_authoring_asset_resolution(tmp_path: Path) -> None:
    repo = LearnedBehaviorLibraryRepository(tmp_path / "library")
    repo.root.mkdir(parents=True, exist_ok=True)
    repo.path.write_text('{"schema":"bad"}\n', encoding="utf-8")
    with pytest.raises(LearnedBehaviorLibraryError):
        learned_behavior_paths_for_goal_authoring(repo)


def test_goal_authoring_asset_paths_come_only_from_explicit_library_index(tmp_path: Path) -> None:
    source, learning_repo, library_repo, revision_id = _eligible_state(tmp_path)
    project = load_blueprint_v2(source)
    result = promote_current_self_authored_behavior_to_library(
        project,
        default_registry(),
        project_path=source,
        dirty=False,
        behavior_revision_id=revision_id,
        learning_repository=learning_repo,
        library_repository=library_repo,
    )
    orphan = library_repo.assets_dir / "unindexed_second_asset.blueprint_v2.json"
    shutil.copyfile(result.promotion.promoted_asset_path, orphan)
    paths = learned_behavior_paths_for_goal_authoring(library_repo)
    assert paths == (Path(result.promotion.promoted_asset_path).resolve(strict=False),)
    assert orphan.resolve(strict=False) not in paths


def test_indexed_promoted_asset_drives_normal_goal_authoring_reuse_first_without_atomic_copy(tmp_path: Path) -> None:
    seed = _saved_seed(tmp_path)
    first_path = tmp_path / "first_self_authored.blueprint_v2.json"
    first = author_goal_to_new_blueprint(
        SelfAuthoringUiGoalRequest(seed, first_path, PHRASE, "zh-CN"),
        default_registry(),
    )
    assert first.mode == "self_authoring_fallback"

    learning_repo = DurableBehaviorLearningRepository(tmp_path / "learning2" / "behavior_learning_evidence_v1.json")
    store = BehaviorLearningEvidenceStore(durable_repository=learning_repo)
    save_blueprint_v2(with_effect_boundary(load_blueprint_v2(first_path)), first_path)
    for index in range(3):
        receipt = _receipt(first_path, f"run-ui-reuse-{index}")
        receipt["project_name"] = load_blueprint_v2(first_path).name
        observed = store.observe_terminal_receipt(first_path, receipt, application_run_owner=owned_run(first_path, f"run-ui-reuse-{index}")[0])
        assert observed.committed is True
    revision_id = store.evidence()[0].behavior_revision_id
    library_repo = LearnedBehaviorLibraryRepository(tmp_path / "library2")
    promote_current_self_authored_behavior_to_library(
        load_blueprint_v2(first_path),
        default_registry(),
        project_path=first_path,
        dirty=False,
        behavior_revision_id=revision_id,
        learning_repository=learning_repo,
        library_repository=library_repo,
    )
    learned_paths = learned_behavior_paths_for_goal_authoring(library_repo)
    assert len(learned_paths) == 1

    second_path = tmp_path / "second_reuse_parent.blueprint_v2.json"
    second = author_goal_to_new_blueprint(
        SelfAuthoringUiGoalRequest(
            seed, second_path, PHRASE, "zh-CN", learned_behavior_paths=learned_paths
        ),
        default_registry(),
    )
    assert second.mode == "learned_behavior_reuse"
    parent = load_blueprint_v2(second_path)
    assert len(parent.subblueprint_instances) == 1
    assert len(parent.project_capability_imports) == 1
    assert not any(node.spec == "input.type_text" for node in parent.nodes)
    assert parent.meta.get("behavior_reuse", {}).get("mode") == "learned_behavior_reuse"


def test_qt_panel_exposes_learning_revision_and_explicit_promotion_without_auto_promotion() -> None:
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from automation_studio.ui_qt.panels.self_authoring_panel import SelfAuthoringPanel

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    panel = SelfAuthoringPanel()
    revision = SelfAuthoringUiLearningRevision(
        behavior_revision_id="behavior.revision.phase14d",
        status="ELIGIBLE",
        blueprint_sha256="sha256:" + "1" * 64,
        evidence_count=3,
        verified_success_count=3,
        verified_failure_count=0,
        success_ratio=1.0,
        source_integrity_ok=True,
        catalog_compatible=True,
        reasons=("promotion_policy_satisfied",),
        matches_current_saved_blueprint=True,
        already_promoted=False,
        promotion_ready=True,
    )
    status = SelfAuthoringUiLearningStatus(
        applicable=True,
        project_path="C:/demo.blueprint_v2.json",
        project_dirty=False,
        current_blueprint_sha256=revision.blueprint_sha256,
        goal_id="goal.demo",
        environment_contract_id="environment.demo",
        learning_scope_id="learning_scope.demo",
        current_catalog_revision="catalog.demo",
        revisions=(revision,),
        library={"ok": True, "root": "D:/Koyori/Learned", "entry_count": 0, "usable_entry_count": 0},
        evidence_repository={"enabled": True},
    )
    emitted: list[str] = []
    panel.promotion_requested.connect(emitted.append)
    try:
        panel.set_learning_status(status)
        assert panel.promotion_button.isEnabled() is True
        assert "ELIGIBLE_FOR_EXPLICIT_PROMOTION" in panel.learning_status_label.text()
        panel.promotion_button.click()
        assert emitted == ["behavior.revision.phase14d"]
        panel.set_promotion_busy(True)
        assert panel.promotion_button.isEnabled() is False
    finally:
        panel.close()
        app.processEvents()


def test_main_window_wires_library_reuse_first_and_explicit_promotion_without_second_runtime_route() -> None:
    main = (ROOT / "automation_studio" / "ui_qt" / "main_window.py").read_text(encoding="utf-8")
    panel = (ROOT / "automation_studio" / "ui_qt" / "panels" / "self_authoring_panel.py").read_text(encoding="utf-8")
    service = (ROOT / "automation_studio" / "self_authoring_ui_learning.py").read_text(encoding="utf-8")
    library = (ROOT / "automation_studio" / "learned_behavior_library.py").read_text(encoding="utf-8")
    assert "learning_refresh_requested.connect" in main
    assert "promotion_requested.connect" in main
    assert "promote_current_self_authored_behavior_to_library" in main
    assert "learned_behavior_paths_for_goal_authoring()" in main
    assert "learned_behavior_paths=tuple(learned_paths)" in main
    assert "refresh_self_authoring_learning_status(show_status=False)" in main
    assert "显式晋升到 Learned Library" in panel
    assert "directory_crawl" in library
    assert "auto_promotion" in library
    for forbidden in (
        "runtime_plan.runner",
        "CanonicalProductRunService",
        "InputService(",
        "subprocess",
        "shell=True",
    ):
        assert forbidden not in service
        assert forbidden not in library
