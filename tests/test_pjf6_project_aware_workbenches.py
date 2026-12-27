from __future__ import annotations

import ast
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from automation_studio.gameplay_trial_workbench import (
    project_gameplay_workbench_defaults,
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
    KoyoriProjectContextError,
    KoyoriProjectContextStore,
    ROLE_GAMEPLAY_BLUEPRINT,
    ROLE_MODEL_RESOURCE,
    ROLE_OBSERVATION_BLUEPRINT,
    ROLE_TRAINING_DATASET,
    ROLE_WINDOW_TARGET,
)
from automation_studio.koyori_project_manifest import (
    KOYORI_PROJECT_MANIFEST_FILENAME,
    create_koyori_project_manifest,
    load_koyori_project_manifest,
)
from automation_studio.koyori_project_workbench_context import (
    WORKBENCH_CONTEXT_UNSET,
    load_koyori_project_workbench_context,
    project_workbench_context_authority_facts,
)
from automation_studio.training_models_product_surface import (
    project_training_models_workbench_defaults,
)
from automation_studio.product_window_target_binding import WindowTargetProfile
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository


def _write(path: Path, text: str = "{}\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _make_project(tmp_path: Path):
    root = tmp_path / "project"
    manifest = create_koyori_project_manifest(
        root,
        display_name="PJF6 Workbench Demo",
        project_id_factory=lambda: "kproj_" + "6" * 32,
    )
    index = KoyoriProjectAssetIndexStore(manifest)
    index.create()

    dataset_root = root / "Assets" / "Datasets" / "training_target"
    dataset_root.mkdir(parents=True)
    _write(dataset_root / "annotation_project.json")

    model_blueprint = _write(
        root / "Blueprints" / "model_resource.blueprint_v2.json",
        '{"schema":"fixture_model_resource"}\n',
    )
    observation_blueprint = _write(
        root / "Blueprints" / "observation.blueprint_v2.json",
        '{"schema":"fixture_observation"}\n',
    )
    gameplay_blueprint = _write(
        root / "Blueprints" / "gameplay.blueprint_v2.json",
        '{"schema":"fixture_gameplay"}\n',
    )
    window_repo = tmp_path / "shared" / "window_target_repository.json"
    window_profile = WindowTargetProfile.from_dict(WindowTargetProfile(
        profile_id="dnf-window", display_name="DNF Window Target",
        title_mode="exact", title_value="Fixture target", profile_revision=3,
    ).to_dict())
    WindowTargetProfileRepository(window_repo).compare_and_swap(
        {"revision": 1, "profiles": [window_profile.to_dict()]}, expected_revision=0,
    )

    assets = {
        ROLE_TRAINING_DATASET: KoyoriProjectAssetEntry(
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
            display_name="Training Dataset",
            tags=("training",),
        ),
        ROLE_MODEL_RESOURCE: KoyoriProjectAssetEntry(
            asset_id="asset.model.blueprint",
            asset_kind="saved_blueprint",
            ownership=OWNERSHIP_INTERNAL,
            stable_identity=KoyoriProjectStableIdentity(
                identity_type="blueprint_project_uid",
                identity={"project_uid": "a" * 32},
            ),
            locator=KoyoriProjectAssetLocator(
                ownership=OWNERSHIP_INTERNAL,
                relative_path=model_blueprint.relative_to(root).as_posix(),
            ),
            fingerprint={},
            authority="saved_blueprint_v2",
            display_name="Model Resource Blueprint",
            tags=("model",),
        ),
        ROLE_OBSERVATION_BLUEPRINT: KoyoriProjectAssetEntry(
            asset_id="asset.observation.blueprint",
            asset_kind="saved_blueprint",
            ownership=OWNERSHIP_INTERNAL,
            stable_identity=KoyoriProjectStableIdentity(
                identity_type="blueprint_project_uid",
                identity={"project_uid": "b" * 32},
            ),
            locator=KoyoriProjectAssetLocator(
                ownership=OWNERSHIP_INTERNAL,
                relative_path=observation_blueprint.relative_to(root).as_posix(),
            ),
            fingerprint={},
            authority="saved_blueprint_v2",
            display_name="Observation Blueprint",
            tags=("observation",),
        ),
        ROLE_GAMEPLAY_BLUEPRINT: KoyoriProjectAssetEntry(
            asset_id="asset.gameplay.blueprint",
            asset_kind="saved_blueprint",
            ownership=OWNERSHIP_INTERNAL,
            stable_identity=KoyoriProjectStableIdentity(
                identity_type="blueprint_project_uid",
                identity={"project_uid": "c" * 32},
            ),
            locator=KoyoriProjectAssetLocator(
                ownership=OWNERSHIP_INTERNAL,
                relative_path=gameplay_blueprint.relative_to(root).as_posix(),
            ),
            fingerprint={},
            authority="saved_blueprint_v2",
            display_name="Gameplay Blueprint",
            tags=("gameplay",),
        ),
        ROLE_WINDOW_TARGET: KoyoriProjectAssetEntry(
            asset_id="asset.window_target.dnf",
            asset_kind="product_window_target",
            ownership=OWNERSHIP_EXTERNAL,
            stable_identity=KoyoriProjectStableIdentity(
                identity_type="window_target_profile",
                identity={
                    "profile_id": "dnf-window",
                    "profile_revision": 3,
                    "content_hash": window_profile.content_hash,
                },
            ),
            locator=KoyoriProjectAssetLocator(
                ownership=OWNERSHIP_EXTERNAL,
                location_hint=str(window_repo.resolve()),
                repository_hint="window_target_profile_repository",
            ),
            fingerprint={
                "content_hash": window_profile.content_hash,
                "revision": 3,
            },
            authority="window_target_profile_repository",
            display_name="DNF Window Target",
            tags=("gameplay",),
        ),
    }

    revision = 0
    for asset in assets.values():
        index.add_asset(asset, expected_revision=revision)
        revision += 1

    context = KoyoriProjectContextStore(manifest)
    context.create()
    context_revision = 0
    for role, asset in assets.items():
        context.set_selection(
            role,
            asset.asset_id,
            expected_revision=context_revision,
        )
        context_revision += 1

    return {
        "root": root,
        "manifest": manifest,
        "index": index,
        "context": context,
        "assets": assets,
        "dataset_root": dataset_root,
        "model_blueprint": model_blueprint,
        "observation_blueprint": observation_blueprint,
        "gameplay_blueprint": gameplay_blueprint,
        "window_repo": window_repo,
    }


def test_pjf6_workbench_projection_exposes_configured_roles_without_mutation(
    tmp_path: Path,
) -> None:
    fixture = _make_project(tmp_path)
    index_before = fixture["index"].path.read_bytes()
    context_before = fixture["context"].path.read_bytes()

    snapshot = load_koyori_project_workbench_context(
        fixture["manifest"].manifest_path
    )

    assert snapshot.project_id == fixture["manifest"].manifest.project_id
    assert snapshot.context_revision == 5
    assert snapshot.role(ROLE_TRAINING_DATASET).status == "RESOLVED"
    assert snapshot.role(ROLE_MODEL_RESOURCE).status == "RESOLVED"
    assert snapshot.role(ROLE_OBSERVATION_BLUEPRINT).status == "RESOLVED"
    assert snapshot.role(ROLE_GAMEPLAY_BLUEPRINT).status == "RESOLVED"
    target = snapshot.role(ROLE_WINDOW_TARGET)
    assert target.configured is True
    assert target.stable_identity["profile_id"] == "dnf-window"
    assert target.authority == "window_target_profile_repository"

    assert fixture["index"].path.read_bytes() == index_before
    assert fixture["context"].path.read_bytes() == context_before


def test_pjf6_unset_role_is_explicit_and_optional_path_returns_none(
    tmp_path: Path,
) -> None:
    fixture = _make_project(tmp_path)
    payload = fixture["context"].load().to_dict()
    del payload["selections"][ROLE_GAMEPLAY_BLUEPRINT]
    fixture["context"].path.write_text(
        json.dumps(payload),
        encoding="utf-8",
    )

    snapshot = load_koyori_project_workbench_context(
        fixture["manifest"].manifest_path,
        roles=(ROLE_GAMEPLAY_BLUEPRINT,),
    )
    role = snapshot.role(ROLE_GAMEPLAY_BLUEPRINT)
    assert role.configured is False
    assert role.status == WORKBENCH_CONTEXT_UNSET
    assert snapshot.optional_resolved_path(ROLE_GAMEPLAY_BLUEPRINT) is None


def test_pjf6_configured_but_missing_role_never_falls_back(
    tmp_path: Path,
) -> None:
    fixture = _make_project(tmp_path)
    fixture["gameplay_blueprint"].unlink()

    snapshot = load_koyori_project_workbench_context(
        fixture["manifest"].manifest_path,
        roles=(ROLE_GAMEPLAY_BLUEPRINT,),
    )
    role = snapshot.role(ROLE_GAMEPLAY_BLUEPRINT)
    assert role.configured is True
    assert role.status == "MISSING"
    with pytest.raises(
        KoyoriProjectContextError,
        match="WORKBENCH_CONTEXT_SELECTION_UNRESOLVED",
    ):
        snapshot.optional_resolved_path(ROLE_GAMEPLAY_BLUEPRINT)


def test_pjf6_workbench_defaults_do_not_substitute_for_configured_missing_roles(
    tmp_path: Path,
) -> None:
    fixture = _make_project(tmp_path)
    fixture["model_blueprint"].unlink()
    fixture["gameplay_blueprint"].unlink()

    training = project_training_models_workbench_defaults(
        fixture["manifest"].manifest_path
    )
    gameplay = project_gameplay_workbench_defaults(
        fixture["manifest"].manifest_path
    )

    assert training["model_resource_configured"] is True
    assert training["model_resource_status"] == "MISSING"
    assert training["model_resource_path"] == ""
    assert gameplay["gameplay_blueprint_configured"] is True
    assert gameplay["gameplay_blueprint_status"] == "MISSING"
    assert gameplay["gameplay_blueprint_path"] == ""


def test_pjf6_training_vision_defaults_reuse_dataset_model_and_observation_once(
    tmp_path: Path,
) -> None:
    fixture = _make_project(tmp_path)
    defaults = project_training_models_workbench_defaults(
        fixture["manifest"].manifest_path
    )

    assert Path(defaults["training_dataset_path"]).resolve() == (
        fixture["dataset_root"].resolve()
    )
    assert Path(defaults["model_resource_path"]).resolve() == (
        fixture["model_blueprint"].resolve()
    )
    assert Path(defaults["observation_blueprint_path"]).resolve() == (
        fixture["observation_blueprint"].resolve()
    )
    assert defaults["model_resource_asset_kind"] == "saved_blueprint"
    assert defaults["observation_blueprint_asset_kind"] == "saved_blueprint"


def test_pjf6_gameplay_teaching_defaults_reuse_observation_gameplay_and_target_identity(
    tmp_path: Path,
) -> None:
    fixture = _make_project(tmp_path)
    defaults = project_gameplay_workbench_defaults(
        fixture["manifest"].manifest_path
    )

    assert Path(defaults["observation_blueprint_path"]).resolve() == (
        fixture["observation_blueprint"].resolve()
    )
    assert Path(defaults["gameplay_blueprint_path"]).resolve() == (
        fixture["gameplay_blueprint"].resolve()
    )
    assert Path(defaults["training_dataset_path"]).resolve() == (
        fixture["dataset_root"].resolve()
    )
    assert defaults["training_dataset_configured"] is True
    assert defaults["training_dataset_status"] == "RESOLVED"
    assert defaults["window_target_configured"] is True
    assert defaults["window_target_profile_id"] == "dnf-window"
    assert defaults["window_target_status"] == "RESOLVED"


def test_pjf6_project_aware_defaults_survive_project_move(
    tmp_path: Path,
) -> None:
    fixture = _make_project(tmp_path)
    original_root = fixture["root"]
    moved_root = tmp_path / "other_volume" / "moved_project"
    moved_root.parent.mkdir(parents=True)
    shutil.move(str(original_root), moved_root)

    moved_manifest = load_koyori_project_manifest(
        moved_root / KOYORI_PROJECT_MANIFEST_FILENAME
    )
    training = project_training_models_workbench_defaults(
        moved_manifest.manifest_path
    )
    gameplay = project_gameplay_workbench_defaults(
        moved_manifest.manifest_path
    )

    moved_root_resolved = moved_root.resolve()
    original_root_resolved = original_root.resolve()
    for value in (
        training["training_dataset_path"],
        training["model_resource_path"],
        training["observation_blueprint_path"],
        gameplay["gameplay_blueprint_path"],
        gameplay["training_dataset_path"],
    ):
        resolved = Path(value).resolve()
        assert resolved.is_relative_to(moved_root_resolved)
        assert not resolved.is_relative_to(original_root_resolved)


def test_pjf6_real_training_vision_gameplay_teaching_surfaces_are_project_aware(
    tmp_path: Path, monkeypatch,
) -> None:
    from PySide6.QtWidgets import QApplication, QGroupBox, QLineEdit
    from automation_studio import training_models_product_surface as training_surface

    fixture = _make_project(tmp_path)
    monkeypatch.setattr(training_surface, "inspect_model_resource_blueprint", lambda path: {
        "model_resources": [{"model_resource_id": "project-model", "approval_status": "approved"}]
    })
    application = QApplication.instance() or QApplication([])
    dialog = training_surface.open_training_models_control_center(None, SimpleNamespace(
        project_root=fixture["root"], koyori_project_manifest_path=fixture["manifest"].manifest_path,
    ))
    try:
        values = [Path(field.text()).resolve() for field in dialog.findChildren(QLineEdit) if field.text()]
        assert fixture["model_blueprint"].resolve() in values
        assert fixture["dataset_root"].resolve() in values
        # Verify the real target inputs, not the implementation's helper spelling.
        for title in ("绑定就绪诊断", "运行时模型准入管理"):
            groups = [group for group in dialog.findChildren(QGroupBox) if title in group.title()]
            assert any(fixture["observation_blueprint"].resolve() in
                       [Path(field.text()).resolve() for field in group.findChildren(QLineEdit)
                        if field.text()] for group in groups)
    finally:
        dialog.close()
        dialog.deleteLater()
        application.processEvents()

    root = Path(__file__).resolve().parents[1]
    training_source = (
        root / "automation_studio" / "training_models_product_surface.py"
    ).read_text(encoding="utf-8")
    gameplay_source = (
        root / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")

    assert "project_training_models_workbench_defaults" in training_source
    assert "apply_project_context_defaults" in training_source

    assert "project_gameplay_workbench_defaults" in gameplay_source
    assert "context_observation_blueprint_path" in gameplay_source
    assert "Project Context 已选择 Observation Blueprint" in gameplay_source
    assert "导入项目试跑蓝图" in gameplay_source
    assert "import_project_gameplay_blueprint" in gameplay_source
    assert '"auto_bind": False' in gameplay_source
    assert "and not project_observation_configured" in gameplay_source


def test_pjf6_workbench_projection_authority_surface_is_read_only() -> None:
    assert project_workbench_context_authority_facts() == {
        "data_only": True,
        "read_only_project_context_projection": True,
        "project_selection_mutation_authority": False,
        "asset_identity_authority": False,
        "asset_relationship_authority": False,
        "asset_resolution_implementation_authority": False,
        "asset_payload_mutation_authority": False,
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
        / "koyori_project_workbench_context.py"
    )
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    allowed = {
        "automation_studio.koyori_project_context",
        "automation_studio.koyori_project_asset_resolution",
        "automation_studio.koyori_project_recovery",
    }
    assert {
        name for name in imported if name.startswith("automation_studio.")
    } == allowed
    forbidden_calls = {
        "ProductWindowTargetAuthority", "WindowService", "bind_profile",
        "resolve_active", "commit_project_asset_relink", "run_minimal_runtime_plan",
    }
    assert not any(
        isinstance(node, ast.Call)
        and ((isinstance(node.func, ast.Name) and node.func.id in forbidden_calls)
             or (isinstance(node.func, ast.Attribute) and node.func.attr in forbidden_calls))
        for node in ast.walk(tree)
    )
