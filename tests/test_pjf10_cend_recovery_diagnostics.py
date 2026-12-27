from __future__ import annotations

import ast
import hashlib
from pathlib import Path
import shutil

import pytest

from automation_studio.koyori_project_asset_adoption import (
    adopt_annotation_project,
)
from automation_studio.koyori_project_asset_index import (
    KoyoriProjectAssetEntry,
    KoyoriProjectAssetIndexStore,
    KoyoriProjectAssetLocator,
    KoyoriProjectStableIdentity,
    OWNERSHIP_EXTERNAL,
)
from automation_studio.koyori_project_context import (
    ROLE_MODEL_RESOURCE,
    ROLE_TRAINING_DATASET,
    load_project_context_store,
)
from automation_studio.koyori_project_home import (
    KoyoriProjectHomeStore,
    RECENT_AVAILABLE,
    RECENT_MISSING,
)
from automation_studio.koyori_project_recovery import (
    KoyoriProjectRecoveryError,
    RECOVERY_INTERNAL_RESTORE,
    RECOVERY_NEEDS_RELINK,
    build_project_relink_candidate,
    commit_project_asset_relink,
    diagnose_project_recovery,
    diagnose_project_role,
    preview_project_asset_relink,
    project_recovery_authority_facts,
    recover_recent_project_location,
)
from automation_studio.koyori_project_workbench_context import (
    load_koyori_project_workbench_context,
)
from automation_studio.replay_review_workbench import (
    resolve_replay_dataset_from_koyori_project,
)
from automation_studio.training_dataset_project import AnnotationProjectStore
from automation_studio.training_models_product_surface import (
    project_training_models_workbench_defaults,
)


def _home_project(tmp_path: Path, name: str = "Recovery"):
    home = KoyoriProjectHomeStore(tmp_path / "home")
    project = home.create_project(
        tmp_path / "project",
        display_name=name,
    )
    return home, project


def _dataset(root: Path, project_id: str) -> Path:
    AnnotationProjectStore(root).create(
        project_id=project_id,
        display_name=project_id,
        classes=("target",),
    )
    return root


def _sha(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def test_pjf10_external_dataset_relink_once_repairs_training_and_replay_consumers(
    tmp_path: Path,
) -> None:
    _home, project = _home_project(tmp_path)
    old_root = _dataset(
        tmp_path / "external_a" / "dataset",
        "annotation_project.pjf10.target",
    )
    adoption = adopt_annotation_project(
        project.manifest_path,
        old_root,
    )
    before_context = load_project_context_store(
        project.manifest_path
    ).load()

    moved_root = tmp_path / "external_b" / "dataset"
    moved_root.parent.mkdir(parents=True)
    shutil.move(str(old_root), moved_root)

    broken = diagnose_project_role(
        project.manifest_path,
        ROLE_TRAINING_DATASET,
    )
    assert broken.status == "MISSING"
    assert broken.recovery_state == RECOVERY_NEEDS_RELINK
    assert broken.relink_supported is True
    assert broken.candidate_mode == "directory"
    assert broken.asset_id == adoption.asset_id

    wrong_root = _dataset(
        tmp_path / "wrong" / "dataset",
        "annotation_project.pjf10.other",
    )
    wrong = preview_project_asset_relink(
        project.manifest_path,
        ROLE_TRAINING_DATASET,
        wrong_root,
    )
    assert wrong.can_commit is False
    assert wrong.status == "DRIFTED"

    preview = preview_project_asset_relink(
        project.manifest_path,
        ROLE_TRAINING_DATASET,
        moved_root,
    )
    assert preview.status == "RESOLVED"
    assert preview.exact_identity_verified is True
    assert preview.can_commit is True

    commit = commit_project_asset_relink(
        project.manifest_path,
        ROLE_TRAINING_DATASET,
        moved_root,
        confirmed_preview=preview,
    )
    assert commit.asset_id == adoption.asset_id
    assert commit.status == "RESOLVED"
    assert commit.exact_identity_verified is True
    assert Path(commit.new_locator).resolve() == moved_root.resolve()

    after_context = load_project_context_store(
        project.manifest_path
    ).load()
    assert after_context.context_revision == before_context.context_revision
    assert (
        after_context.selections[ROLE_TRAINING_DATASET]
        == before_context.selections[ROLE_TRAINING_DATASET]
    )

    # One PJF2 locator repair is reused by independent Project-aware consumers.
    training = project_training_models_workbench_defaults(
        project.manifest_path
    )
    replay = resolve_replay_dataset_from_koyori_project(
        project.manifest_path
    )
    assert Path(training["training_dataset_path"]).resolve() == moved_root.resolve()
    assert replay.resolve() == moved_root.resolve()


def test_pjf10_internal_missing_asset_is_restore_only_not_locator_rewrite(
    tmp_path: Path,
) -> None:
    _home, project = _home_project(tmp_path)
    internal = _dataset(
        Path(project.project_root) / "Assets" / "Datasets" / "internal",
        "annotation_project.pjf10.internal",
    )
    adopt_annotation_project(project.manifest_path, internal)
    shutil.rmtree(internal)

    item = diagnose_project_role(
        project.manifest_path,
        ROLE_TRAINING_DATASET,
    )
    assert item.status == "MISSING"
    assert item.ownership == "internal"
    assert item.recovery_state == RECOVERY_INTERNAL_RESTORE
    assert item.relink_supported is False
    assert "不会把内部 locator 改成别处的绝对路径" in item.summary

    replacement = _dataset(
        tmp_path / "external" / "replacement",
        "annotation_project.pjf10.internal",
    )
    with pytest.raises(
        KoyoriProjectRecoveryError,
        match="RELINK_UNSUPPORTED",
    ):
        preview_project_asset_relink(
            project.manifest_path,
            ROLE_TRAINING_DATASET,
            replacement,
        )


def test_pjf10_drifted_and_ambiguous_external_assets_have_human_recovery_state(
    tmp_path: Path,
) -> None:
    _home, project = _home_project(tmp_path)
    manifest_path = project.manifest_path
    context_store = load_project_context_store(manifest_path)
    index_store = context_store.asset_index_store

    file_path = tmp_path / "external" / "model.blueprint_v2.json"
    file_path.parent.mkdir(parents=True)
    file_path.write_text("original", encoding="utf-8")
    entry = KoyoriProjectAssetEntry(
        asset_id="asset.model.pjf10",
        asset_kind="saved_blueprint",
        ownership=OWNERSHIP_EXTERNAL,
        stable_identity=KoyoriProjectStableIdentity(
            identity_type="model_resource",
            identity={
                "model_resource_id": "model.pjf10",
                "resource_revision": "1",
                "artifact_sha256": "fixture",
            },
        ),
        locator=KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_EXTERNAL,
            location_hint=file_path.resolve().as_posix(),
            repository_hint="model_resource_review_product",
        ),
        fingerprint={"sha256": _sha(file_path)},
        authority="model_resource_review_product",
        display_name="PJF10 Model",
        tags=("model",),
    )
    index_store.add_asset(entry, expected_revision=0)
    context_store.set_selection(
        ROLE_MODEL_RESOURCE,
        entry.asset_id,
        expected_revision=0,
    )

    file_path.write_text("changed", encoding="utf-8")
    drifted = diagnose_project_role(
        manifest_path,
        ROLE_MODEL_RESOURCE,
    )
    assert drifted.status == "DRIFTED"
    assert drifted.recovery_state == RECOVERY_NEEDS_RELINK
    assert drifted.relink_supported is True
    assert "不一致" in drifted.title

    # A non-filesystem external hint is explicit AMBIGUOUS, never guessed.
    index = index_store.load().index
    ambiguous = KoyoriProjectAssetEntry(
        asset_id="asset.model.pjf10.uri",
        asset_kind="saved_blueprint",
        ownership=OWNERSHIP_EXTERNAL,
        stable_identity=KoyoriProjectStableIdentity(
            identity_type="model_resource",
            identity={"model_resource_id": "uri.model"},
        ),
        locator=KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_EXTERNAL,
            location_hint="resource://model/pjf10",
        ),
        fingerprint={"sha256": "sha256:" + "1" * 64},
        authority="model_resource_review_product",
        display_name="URI Model",
        tags=("model",),
    )
    index_store.add_asset(
        ambiguous,
        expected_revision=index.index_revision,
    )
    current_context = context_store.load()
    context_store.set_selection(
        ROLE_MODEL_RESOURCE,
        ambiguous.asset_id,
        expected_revision=current_context.context_revision,
    )
    ambiguous_item = diagnose_project_role(
        manifest_path,
        ROLE_MODEL_RESOURCE,
    )
    assert ambiguous_item.status == "AMBIGUOUS"
    assert ambiguous_item.recovery_state == RECOVERY_NEEDS_RELINK
    assert "重新确认" in ambiguous_item.title


def test_pjf10_recent_project_location_recovery_requires_same_project_id(
    tmp_path: Path,
) -> None:
    home = KoyoriProjectHomeStore(tmp_path / "home")
    first = home.create_project(
        tmp_path / "first",
        display_name="First",
    )
    second_home = KoyoriProjectHomeStore(tmp_path / "second_home")
    second = second_home.create_project(
        tmp_path / "second",
        display_name="Second",
    )

    moved = tmp_path / "moved" / "First"
    moved.parent.mkdir(parents=True)
    shutil.move(first.project_root, moved)
    assert home.recent_projects()[0].status == RECENT_MISSING
    before = home.load().to_dict()

    with pytest.raises(
        KoyoriProjectRecoveryError,
        match="PROJECT_ID_MISMATCH",
    ):
        recover_recent_project_location(
            home,
            first.project_id,
            second.manifest_path,
        )
    assert home.load().to_dict() == before

    recovered = recover_recent_project_location(
        home,
        first.project_id,
        moved,
    )
    assert recovered.project_id == first.project_id
    rows = home.recent_projects()
    assert len(rows) == 1
    assert rows[0].status == RECENT_AVAILABLE
    assert Path(rows[0].entry.manifest_path).resolve() == (
        moved / "koyori.project.json"
    ).resolve()


def test_pjf10_recovery_diagnostics_only_include_configured_roles(
    tmp_path: Path,
) -> None:
    _home, project = _home_project(tmp_path)
    assert diagnose_project_recovery(project.manifest_path) == ()

    external = _dataset(
        tmp_path / "dataset",
        "annotation_project.pjf10.single",
    )
    adopt_annotation_project(project.manifest_path, external)
    items = diagnose_project_recovery(project.manifest_path)
    assert len(items) == 1
    assert items[0].role == ROLE_TRAINING_DATASET


def test_pjf10_real_home_and_task_guide_expose_recovery_without_hidden_substitution() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "koyori_desktop_shell.py"
    ).read_text(encoding="utf-8")

    assert 'QPushButton("修复项目位置…", home_frame)' in source
    assert 'QPushButton("检查 / 修复 Project…", home_frame)' in source
    assert 'dialog.setWindowTitle("コヨリ · Project 检查与修复")' in source
    assert "preview_project_asset_relink(" in source
    assert "commit_project_asset_relink(" in source
    assert "recover_recent_project_location(" in source
    assert "task.actionable or task.next_route == ROUTE_PROJECT_REPAIR" in source
    assert "self.open_project_recovery_dialog(" in source
    assert "不按文件名猜替代品" in source


def test_pjf10_recovery_authority_delegates_resolution_and_owns_no_runtime() -> None:
    assert project_recovery_authority_facts() == {
        "data_only": True,
        "human_recovery_projection_authority": True,
        "explicit_external_relink_delegation": True,
        "recent_project_location_recovery": True,
        "filesystem_search_authority": False,
        "automatic_candidate_selection": False,
        "internal_locator_rewrite_authority": False,
        "domain_asset_payload_mutation_authority": False,
        "asset_resolution_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "input_ownership_authority": False,
        "model_approval_authority": False,
        "learned_capability_promotion_authority": False,
        "window_runtime_lease_authority": False,
        "automatic_backend_selection": False,
        "silent_fallback": False,
    }

    source_path = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "koyori_project_recovery.py"
    )
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    forbidden_prefixes = (
        "automation_studio.runtime_plan",
        "automation_studio.runner",
        "automation_studio.capture",
        "automation_studio.input",
        "automation_studio.canonical_product_run_service",
        "automation_studio.learned_capability",
    )
    assert not [
        name for name in imported if name.startswith(forbidden_prefixes)
    ]
