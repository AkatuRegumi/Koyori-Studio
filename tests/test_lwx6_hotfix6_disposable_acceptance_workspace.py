from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.disposable_product_workspace import (
    ACCEPTANCE_WORKSPACE_ROOT_ENV,
    APPLICATION_DATA_ROOT_ENV,
    GENERATED_BLUEPRINT_ROOT_ENV,
    RESIDENT_STATE_DIR_ENV,
    SPECIALIZED_STORAGE_ROOT_ENVS,
    DisposableProductWorkspace,
    DisposableProductWorkspaceError,
)
from automation_studio.learning_workflow_orchestration import deterministic_workflow_draft_path
from automation_studio.behavior_learning_repository import resolve_behavior_learning_repository_location
from automation_studio.human_demonstration_episode_evidence import resolve_human_demonstration_repository_location
from automation_studio.identity_memory_repository import default_identity_memory_root
from automation_studio.learned_behavior_library import resolve_learned_behavior_library_root
from automation_studio.strategy_memory_repository import resolve_strategy_memory_repository_location
from automation_studio.unresolved_work_repository import default_cognitive_continuity_root
from automation_studio.window_target_profile_repository import default_window_target_root
from tools.learning_workflow_ux_graduation_exam import (
    _acceptance_workspace,
    _validate_clean_acceptance_baseline,
)

ROOT = Path(__file__).resolve().parents[1]


def _subject() -> dict:
    return {
        "workflow_subject_id": "lwx.subject.example",
        "semantic_identity": {"intent_family": "activate_test"},
        "linked_durable_facts": {
            "source_set_hash": "sha256:" + "1" * 64,
            "proposal_id": "proposal.example",
            "resolution_id": "resolution.example",
        },
    }


def test_disposable_workspace_redirects_all_general_product_roots_and_strips_specific_overrides(tmp_path: Path) -> None:
    workspace = DisposableProductWorkspace.create(tmp_path / "workspace", session_id="test.session")
    base = {key: f"C:/normal/{index}" for index, key in enumerate(SPECIALIZED_STORAGE_ROOT_ENVS)}
    base["UNRELATED_ENV"] = "keep"
    env = workspace.environment(base)

    assert env[RESIDENT_STATE_DIR_ENV] == str(workspace.resident_state_dir)
    assert env[APPLICATION_DATA_ROOT_ENV] == str(workspace.data_root)
    assert env[GENERATED_BLUEPRINT_ROOT_ENV] == str(workspace.generated_blueprint_root)
    assert env[ACCEPTANCE_WORKSPACE_ROOT_ENV] == str(workspace.root)
    assert env["UNRELATED_ENV"] == "keep"
    assert all(key not in env for key in SPECIALIZED_STORAGE_ROOT_ENVS)




def test_disposable_environment_drives_existing_relocatable_repository_resolvers_under_data_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = DisposableProductWorkspace.create(tmp_path / "workspace", session_id="resolver.session")
    for key in SPECIALIZED_STORAGE_ROOT_ENVS:
        monkeypatch.delenv(key, raising=False)
    for key, value in workspace.environment({}).items():
        monkeypatch.setenv(key, value)

    data_root = workspace.data_root.resolve(strict=False)
    resolved_paths = (
        Path(resolve_human_demonstration_repository_location().root),
        Path(resolve_behavior_learning_repository_location().path),
        Path(resolve_strategy_memory_repository_location().path),
        default_identity_memory_root(),
        resolve_learned_behavior_library_root(),
        default_cognitive_continuity_root(),
        default_window_target_root(),
    )
    for path in resolved_paths:
        assert path.resolve(strict=False).is_relative_to(data_root)

def test_disposable_workspace_cleanup_is_marker_gated_and_whole_root(tmp_path: Path) -> None:
    workspace = DisposableProductWorkspace.create(tmp_path / "workspace", session_id="cleanup.session")
    (workspace.data_root / "learned.json").write_text("{}", encoding="utf-8")
    (workspace.resident_state_dir / "state.json").write_text("{}", encoding="utf-8")
    root = workspace.root
    workspace.cleanup()
    assert not root.exists()

    unsafe = tmp_path / "unsafe"
    unsafe.mkdir()
    (unsafe / "normal_user_data.txt").write_text("keep", encoding="utf-8")
    fake = DisposableProductWorkspace(
        root=unsafe,
        resident_state_dir=unsafe / "resident_state",
        data_root=unsafe / "data_root",
        generated_blueprint_root=unsafe / "generated_blueprints",
        target_artifact_root=unsafe / "target_artifacts",
        session_id="unsafe",
    )
    with pytest.raises(DisposableProductWorkspaceError, match="MARKER_MISSING"):
        fake.cleanup()
    assert (unsafe / "normal_user_data.txt").is_file()


def test_lwx4_deterministic_generated_blueprints_can_be_relocated_without_semantic_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project_root = tmp_path / "project"
    project_root.mkdir()
    monkeypatch.delenv(GENERATED_BLUEPRINT_ROOT_ENV, raising=False)
    ordinary = deterministic_workflow_draft_path(project_root, _subject())
    assert ordinary.parent == project_root / "generated_blueprints"

    isolated_root = tmp_path / "isolated" / "generated_blueprints"
    monkeypatch.setenv(GENERATED_BLUEPRINT_ROOT_ENV, str(isolated_root))
    isolated = deterministic_workflow_draft_path(project_root, _subject())
    assert isolated.parent == isolated_root.resolve(strict=False)
    assert isolated.name == ordinary.name


def test_examiner_requires_exact_marked_workspace_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace = DisposableProductWorkspace.create(tmp_path / "workspace", session_id="exam.session")
    for key, value in workspace.environment({}).items():
        if key in {RESIDENT_STATE_DIR_ENV, APPLICATION_DATA_ROOT_ENV, GENERATED_BLUEPRINT_ROOT_ENV, ACCEPTANCE_WORKSPACE_ROOT_ENV}:
            monkeypatch.setenv(key, value)
    observed = _acceptance_workspace()
    assert observed.root == workspace.root

    monkeypatch.setenv(APPLICATION_DATA_ROOT_ENV, str(tmp_path / "normal-data"))
    with pytest.raises(RuntimeError, match="LWX6_DISPOSABLE_WORKSPACE_ENV_MISMATCH"):
        _acceptance_workspace()


def test_examiner_clean_room_gate_rejects_any_preexisting_learning_truth() -> None:
    clean = {
        "subject_count": 0,
        "evidence_summary": {
            "source_count": 0,
            "pending_grounding_review_count": 0,
            "candidate_count": 0,
            "library_membership_install_count": 0,
        },
    }
    assert _validate_clean_acceptance_baseline(clean)["source_count"] == 0

    dirty = {
        "subject_count": 1,
        "evidence_summary": {
            "source_count": 3,
            "pending_grounding_review_count": 1,
            "candidate_count": 0,
            "library_membership_install_count": 0,
        },
    }
    with pytest.raises(RuntimeError, match="LWX6_DISPOSABLE_WORKSPACE_NOT_CLEAN"):
        _validate_clean_acceptance_baseline(dirty)


def test_isolated_session_uses_ordinary_shell_and_examiner_without_product_authority() -> None:
    source = (ROOT / "tools" / "learning_workflow_ux_isolated_session.py").read_text(encoding="utf-8")
    assert '"-m",\n        "automation_studio.koyori_desktop_shell"' in source
    assert "workspace.environment(base_env)" in source
    assert "learning_workflow_ux_graduation_exam.py" in source
    assert "workspace.cleanup()" in source
    assert "normal_shell_restored" in source
    assert "normal_controller.stop_resident" in source
    assert "normal_resident_restored" in source
    assert "lwx6_disposable_acceptance_isolation" in source
    for forbidden in (
        "runtime_plan.runner",
        "canonical_application_run_service",
        "submit_grounding",
        "submit_candidate_review",
        "arm_candidate_verification",
        "run_canonical",
        "admit",
    ):
        assert forbidden not in source
