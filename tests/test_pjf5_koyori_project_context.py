from __future__ import annotations

import ast
import json
from pathlib import Path
import shutil

import pytest

from automation_studio.koyori_desktop_shell_controller import (
    KoyoriDesktopShellController,
)
from automation_studio.koyori_project_asset_index import (
    KoyoriProjectAssetEntry,
    KoyoriProjectAssetIndexStore,
    KoyoriProjectAssetLocator,
    KoyoriProjectStableIdentity,
    OWNERSHIP_EXTERNAL,
    OWNERSHIP_INTERNAL,
)
from automation_studio.koyori_project_context import (
    KOYORI_PROJECT_CONTEXT_FILENAME,
    KoyoriProjectContextError,
    KoyoriProjectContextStore,
    ROLE_TRAINING_DATASET,
    ROLE_WINDOW_TARGET,
    project_context_authority_facts,
    require_project_context_role_path,
)
from automation_studio.koyori_project_manifest import (
    KOYORI_PROJECT_MANIFEST_FILENAME,
    create_koyori_project_manifest,
    load_koyori_project_manifest,
)
from automation_studio.replay_review_workbench import (
    resolve_replay_dataset_from_koyori_project,
)
from automation_studio.training_models_product_surface import (
    resolve_training_dataset_from_koyori_project,
)


def _make_project(tmp_path: Path):
    root = tmp_path / "project"
    manifest = create_koyori_project_manifest(
        root,
        display_name="PJF5 Context Demo",
        project_id_factory=lambda: "kproj_" + "5" * 32,
    )
    index = KoyoriProjectAssetIndexStore(manifest)
    index.create()

    dataset_root = root / "Assets" / "Datasets" / "training_target"
    dataset_root.mkdir(parents=True)
    dataset = KoyoriProjectAssetEntry(
        asset_id="asset.dataset.training_target",
        asset_kind="annotation_project",
        ownership=OWNERSHIP_INTERNAL,
        stable_identity=KoyoriProjectStableIdentity(
            identity_type="annotation_project",
            identity={
                "project_id": "dataset.training_target",
                "revision": 1,
                "project_hash": "sha256:" + "1" * 64,
            },
        ),
        locator=KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_INTERNAL,
            relative_path="Assets/Datasets/training_target",
        ),
        fingerprint={
            "project_hash": "sha256:" + "1" * 64,
            "revision": 1,
        },
        authority="annotation_project_manifest",
        display_name="Training Target Dataset",
        tags=("training",),
    )
    window_path = tmp_path / "shared" / "window_target.json"
    window_path.parent.mkdir(parents=True)
    window_path.write_text("{}", encoding="utf-8")
    window = KoyoriProjectAssetEntry(
        asset_id="asset.window_target.dnf",
        asset_kind="product_window_target",
        ownership=OWNERSHIP_EXTERNAL,
        stable_identity=KoyoriProjectStableIdentity(
            identity_type="window_target_profile",
            identity={
                "profile_id": "dnf-window",
                "profile_revision": 1,
                "content_hash": "sha256:" + "2" * 64,
            },
        ),
        locator=KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_EXTERNAL,
            location_hint=str(window_path.resolve()),
            repository_hint="window_target_profile_repository",
        ),
        fingerprint={
            "content_hash": "sha256:" + "2" * 64,
            "revision": 1,
        },
        authority="window_target_profile_repository",
        display_name="DNF Window Target",
        tags=("shared",),
    )
    index.add_asset(dataset, expected_revision=0)
    index.add_asset(window, expected_revision=1)

    context = KoyoriProjectContextStore(manifest)
    context.create()
    return root, manifest, index, context, dataset, window


def test_pjf5_one_dataset_selection_is_reused_by_training_and_replay_workbenches(
    tmp_path: Path,
) -> None:
    root, manifest, index, context, dataset, _window = _make_project(tmp_path)
    before_index_revision = index.load().index.index_revision

    updated = context.set_selection(
        ROLE_TRAINING_DATASET,
        dataset.asset_id,
        expected_revision=0,
    )
    assert updated.context_revision == 1
    assert index.load().index.index_revision == before_index_revision

    training_path = resolve_training_dataset_from_koyori_project(
        manifest.manifest_path
    )
    replay_path = resolve_replay_dataset_from_koyori_project(
        manifest.manifest_path
    )
    generic_path = require_project_context_role_path(
        manifest.manifest_path,
        ROLE_TRAINING_DATASET,
    )

    expected = (root / "Assets" / "Datasets" / "training_target").resolve()
    assert training_path == expected
    assert replay_path == expected
    assert generic_path == expected
    assert context.load().selections == {
        ROLE_TRAINING_DATASET: dataset.asset_id
    }


def test_pjf5_context_is_project_relative_and_survives_complete_project_move(
    tmp_path: Path,
) -> None:
    root, manifest, _index, context, dataset, _window = _make_project(tmp_path)
    context.set_selection(
        ROLE_TRAINING_DATASET,
        dataset.asset_id,
        expected_revision=0,
    )
    context_bytes = (root / KOYORI_PROJECT_CONTEXT_FILENAME).read_bytes()

    moved_root = tmp_path / "another_volume" / "moved_project"
    moved_root.parent.mkdir(parents=True)
    shutil.move(str(root), moved_root)

    moved_manifest = load_koyori_project_manifest(
        moved_root / KOYORI_PROJECT_MANIFEST_FILENAME
    )
    moved_context = KoyoriProjectContextStore(moved_manifest)
    assert (moved_root / KOYORI_PROJECT_CONTEXT_FILENAME).read_bytes() == context_bytes
    assert moved_context.require_resolved_path(ROLE_TRAINING_DATASET) == (
        moved_root / "Assets" / "Datasets" / "training_target"
    ).resolve()
    assert str(root.resolve()) not in json.dumps(moved_context.load().to_dict())


def test_pjf5_role_kind_mismatch_and_unset_role_fail_closed(tmp_path: Path) -> None:
    _root, _manifest, _index, context, _dataset, window = _make_project(tmp_path)

    with pytest.raises(
        KoyoriProjectContextError,
        match="ROLE_ASSET_KIND_MISMATCH",
    ):
        context.set_selection(
            ROLE_TRAINING_DATASET,
            window.asset_id,
            expected_revision=0,
        )

    with pytest.raises(
        KoyoriProjectContextError,
        match="ROLE_UNSET:window_target",
    ):
        context.require_resolved_path(ROLE_WINDOW_TARGET)


def test_pjf5_unresolved_selected_asset_never_falls_back_to_another_path(
    tmp_path: Path,
) -> None:
    root, manifest, index, context, _dataset, _window = _make_project(tmp_path)
    missing = KoyoriProjectAssetEntry(
        asset_id="asset.dataset.offline",
        asset_kind="annotation_project",
        ownership=OWNERSHIP_EXTERNAL,
        stable_identity=KoyoriProjectStableIdentity(
            identity_type="annotation_project",
            identity={
                "project_id": "dataset.offline",
                "revision": 1,
                "project_hash": "sha256:" + "3" * 64,
            },
        ),
        locator=KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_EXTERNAL,
            location_hint=str((tmp_path / "offline" / "dataset").resolve()),
        ),
        fingerprint={
            "project_hash": "sha256:" + "3" * 64,
            "revision": 1,
        },
        authority="annotation_project_manifest",
        display_name="Offline Dataset",
        tags=("training",),
    )
    index.add_asset(missing, expected_revision=2)
    context.set_selection(
        ROLE_TRAINING_DATASET,
        missing.asset_id,
        expected_revision=0,
    )

    selection = context.resolve_selection(ROLE_TRAINING_DATASET)
    assert selection.status == "MISSING"
    with pytest.raises(
        KoyoriProjectContextError,
        match="SELECTION_UNRESOLVED",
    ):
        context.require_resolved_path(ROLE_TRAINING_DATASET)

    assert not (root / "runs").exists()
    assert manifest.manifest.project_id == context.load().project_id


def test_pjf5_context_revision_conflict_and_exact_schema_fail_closed(
    tmp_path: Path,
) -> None:
    root, _manifest, _index, context, dataset, _window = _make_project(tmp_path)
    context.set_selection(
        ROLE_TRAINING_DATASET,
        dataset.asset_id,
        expected_revision=0,
    )
    with pytest.raises(
        KoyoriProjectContextError,
        match="REVISION_CONFLICT",
    ):
        context.set_selection(
            ROLE_TRAINING_DATASET,
            dataset.asset_id,
            expected_revision=0,
        )

    payload = context.load().to_dict()
    payload["hidden_backend"] = "fallback"
    (root / KOYORI_PROJECT_CONTEXT_FILENAME).write_text(
        json.dumps(payload),
        encoding="utf-8",
    )
    with pytest.raises(
        KoyoriProjectContextError,
        match="ADDITIONAL_FIELD",
    ):
        context.load()


def test_pjf5_desktop_controller_launches_replay_from_project_context_without_raw_dataset_selection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, manifest, _index, context, dataset, _window = _make_project(tmp_path)
    context.set_selection(
        ROLE_TRAINING_DATASET,
        dataset.asset_id,
        expected_revision=0,
    )
    controller = KoyoriDesktopShellController(
        project_root=tmp_path,
        state_dir=tmp_path / "state",
        koyori_project_manifest_path=manifest.manifest_path,
    )

    launches: list[tuple[str, tuple[str, ...]]] = []

    def _capture(module: str, args=()):
        launches.append((module, tuple(args)))
        return object()

    monkeypatch.setattr(controller, "_launch_module", _capture)

    controller.launch_replay_review_workbench()
    assert launches[-1] == (
        "automation_studio.ui_qt.replay_review_workbench",
        ("--koyori-project", str(manifest.manifest_path)),
    )

    explicit = root / "Assets" / "Datasets" / "training_target"
    controller.launch_replay_review_workbench(explicit)
    assert launches[-1] == (
        "automation_studio.ui_qt.replay_review_workbench",
        ("--project", str(explicit.resolve())),
    )


def test_pjf5_real_workbench_sources_are_wired_to_shared_context_contract(
    tmp_path: Path, monkeypatch,
) -> None:
    from PySide6.QtWidgets import QApplication, QPushButton
    from automation_studio.koyori_project_asset_adoption import adopt_annotation_project
    from automation_studio.koyori_project_home import KoyoriProjectHomeStore
    from automation_studio.replay_review_workbench import resolve_replay_dataset_from_koyori_project
    from automation_studio.training_dataset_project import AnnotationProjectStore
    from automation_studio.training_models_product_surface import open_training_models_control_center

    application = QApplication.instance() or QApplication([])
    project = KoyoriProjectHomeStore(tmp_path / "home").create_project(
        tmp_path / "project", display_name="Training and Replay",
    )
    dataset = Path(project.project_root) / "Assets" / "Datasets" / "selected"
    AnnotationProjectStore(dataset).create(
        project_id="annotation_project.selected", display_name="Selected", classes=["target"],
    )
    adopt_annotation_project(project.manifest_path, dataset)
    controller = KoyoriDesktopShellController(
        project_root=tmp_path, state_dir=tmp_path / "resident",
        koyori_project_manifest_path=project.manifest_path,
    )
    launches = []
    monkeypatch.setattr(controller, "_launch_module", lambda module, args=(): launches.append((module, tuple(args))))
    dialog = open_training_models_control_center(None, controller)
    try:
        button = next(button for button in dialog.findChildren(QPushButton)
                      if button.text() == "打开回放复查工作台")
        button.click()
        assert launches == [(
            "automation_studio.ui_qt.replay_review_workbench", ("--project", str(dataset.resolve())),
        )]
        assert resolve_replay_dataset_from_koyori_project(project.manifest_path) == dataset.resolve()
    finally:
        dialog.close()
        dialog.deleteLater()
        application.processEvents()


def test_pjf5_context_authority_surface_is_selection_only() -> None:
    assert project_context_authority_facts() == {
        "data_only": True,
        "project_default_selection_authority": True,
        "asset_identity_authority": False,
        "asset_relationship_authority": False,
        "asset_payload_mutation_authority": False,
        "asset_resolution_implementation_authority": False,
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
        / "koyori_project_context.py"
    )
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    allowed_project_imports = {
        "automation_studio.koyori_project_asset_index",
        "automation_studio.koyori_project_asset_resolution",
        "automation_studio.koyori_project_manifest",
    }
    assert {
        name for name in imported if name.startswith("automation_studio.")
    } == allowed_project_imports
