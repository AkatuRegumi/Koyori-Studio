from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

import pytest

from automation_studio.koyori_project_asset_index import (
    KoyoriProjectAssetEntry,
    KoyoriProjectAssetIndexStore,
    KoyoriProjectAssetLocator,
    KoyoriProjectAssetRelationship,
    KoyoriProjectStableIdentity,
    OWNERSHIP_EXTERNAL,
    OWNERSHIP_INTERNAL,
    RELATION_LINKED_SHARED_RESOURCE,
    RELATION_OBSERVES_WITH,
    RELATION_TRAINED_FROM,
    RELATION_USES,
)
from automation_studio.koyori_project_context import (
    KOYORI_PROJECT_CONTEXT_FILENAME,
    KoyoriProjectContextStore,
    ROLE_GAMEPLAY_BLUEPRINT,
    ROLE_MODEL_RESOURCE,
    ROLE_OBSERVATION_BLUEPRINT,
    ROLE_TRAINING_DATASET,
    ROLE_WINDOW_TARGET,
)
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.koyori_project_manifest import load_koyori_project_manifest
from automation_studio.koyori_project_packaging import (
    DISPOSITION_COPY_INTERNAL,
    DISPOSITION_DECLARE_INTERNAL,
    DISPOSITION_OMIT_NOT_RUNTIME,
    DISPOSITION_REFERENCE_EXTERNAL,
    DISPOSITION_SNAPSHOT_EXTERNAL,
    KoyoriProjectPackagingError,
    PACKAGE_MODE_COMPLETE,
    PACKAGE_MODE_LIGHTWEIGHT,
    PACKAGE_MODE_RUNTIME,
    build_project_package_plan,
    export_project_package,
    inspect_project_package,
    project_packaging_authority_facts,
)


def _sha(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _entry(
    *,
    asset_id: str,
    asset_kind: str,
    ownership: str,
    identity_type: str,
    identity: dict[str, str],
    locator: str,
    fingerprint: dict[str, str] | None = None,
) -> KoyoriProjectAssetEntry:
    if ownership == OWNERSHIP_INTERNAL:
        asset_locator = KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_INTERNAL,
            relative_path=locator,
        )
    else:
        asset_locator = KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_EXTERNAL,
            location_hint=locator,
            repository_hint="fixture_repository",
        )
    return KoyoriProjectAssetEntry(
        asset_id=asset_id,
        asset_kind=asset_kind,
        ownership=ownership,
        stable_identity=KoyoriProjectStableIdentity(
            identity_type=identity_type,
            identity=identity,
        ),
        locator=asset_locator,
        fingerprint=fingerprint or {},
        authority="fixture_authority",
        display_name=asset_id,
        tags=("pjf11",),
    )


def _fixture_project(tmp_path: Path):
    home = KoyoriProjectHomeStore(tmp_path / "home")
    project = home.create_project(
        tmp_path / "project",
        display_name="PJF11 Packaging",
    )
    root = Path(project.project_root)
    manifest = load_koyori_project_manifest(project.manifest_path)
    index_store = KoyoriProjectAssetIndexStore(manifest)
    context_store = KoyoriProjectContextStore(manifest)

    dataset_root = root / "Assets" / "Datasets" / "training"
    dataset_root.mkdir(parents=True)
    (dataset_root / "annotations.json").write_text(
        '{"project":"training"}\n', encoding="utf-8"
    )

    model_file = root / "Assets" / "Models" / "model.bin"
    model_file.parent.mkdir(parents=True)
    model_file.write_bytes(b"pjf11-model")

    template_file = root / "Assets" / "Templates" / "target.bin"
    template_file.parent.mkdir(parents=True)
    template_file.write_bytes(b"pjf11-template")

    observation_file = root / "Blueprints" / "observation.blueprint_v2.json"
    observation_file.parent.mkdir(parents=True)
    observation_file.write_text('{"kind":"observation"}\n', encoding="utf-8")

    gameplay_file = root / "Blueprints" / "gameplay.blueprint_v2.json"
    gameplay_file.write_text('{"kind":"gameplay"}\n', encoding="utf-8")

    window_file = tmp_path / "shared" / "window_target.json"
    window_file.parent.mkdir(parents=True)
    window_file.write_text('{"profile":"shared-window"}\n', encoding="utf-8")

    entries = (
        _entry(
            asset_id="asset.dataset",
            asset_kind="annotation_project",
            ownership=OWNERSHIP_INTERNAL,
            identity_type="annotation_project",
            identity={"project_id": "annotation.pjf11"},
            locator="Assets/Datasets/training",
        ),
        _entry(
            asset_id="asset.model",
            asset_kind="model_bundle",
            ownership=OWNERSHIP_INTERNAL,
            identity_type="model_resource",
            identity={"model_resource_id": "model.pjf11"},
            locator="Assets/Models/model.bin",
        ),
        _entry(
            asset_id="asset.template",
            asset_kind="template_bundle",
            ownership=OWNERSHIP_INTERNAL,
            identity_type="template_resource",
            identity={"template_id": "template.pjf11"},
            locator="Assets/Templates/target.bin",
        ),
        _entry(
            asset_id="asset.observation",
            asset_kind="saved_blueprint",
            ownership=OWNERSHIP_INTERNAL,
            identity_type="saved_blueprint",
            identity={"blueprint_id": "observation.pjf11"},
            locator="Blueprints/observation.blueprint_v2.json",
        ),
        _entry(
            asset_id="asset.gameplay",
            asset_kind="saved_blueprint",
            ownership=OWNERSHIP_INTERNAL,
            identity_type="saved_blueprint",
            identity={"blueprint_id": "gameplay.pjf11"},
            locator="Blueprints/gameplay.blueprint_v2.json",
        ),
        _entry(
            asset_id="asset.window",
            asset_kind="product_window_target",
            ownership=OWNERSHIP_EXTERNAL,
            identity_type="window_target_profile",
            identity={"profile_id": "window.pjf11"},
            locator=window_file.resolve().as_posix(),
            fingerprint={"sha256": _sha(window_file)},
        ),
    )
    revision = index_store.load().index.index_revision
    for entry in entries:
        document = index_store.add_asset(entry, expected_revision=revision)
        revision = document.index.index_revision

    relationships = (
        KoyoriProjectAssetRelationship(
            relationship_id="rel.gameplay.observation",
            relation_type=RELATION_OBSERVES_WITH,
            source_asset_id="asset.gameplay",
            target_asset_id="asset.observation",
            metadata={},
        ),
        KoyoriProjectAssetRelationship(
            relationship_id="rel.gameplay.window",
            relation_type=RELATION_LINKED_SHARED_RESOURCE,
            source_asset_id="asset.gameplay",
            target_asset_id="asset.window",
            metadata={},
        ),
        KoyoriProjectAssetRelationship(
            relationship_id="rel.observation.model",
            relation_type=RELATION_USES,
            source_asset_id="asset.observation",
            target_asset_id="asset.model",
            metadata={},
        ),
        KoyoriProjectAssetRelationship(
            relationship_id="rel.observation.template",
            relation_type=RELATION_USES,
            source_asset_id="asset.observation",
            target_asset_id="asset.template",
            metadata={},
        ),
        KoyoriProjectAssetRelationship(
            relationship_id="rel.model.dataset",
            relation_type=RELATION_TRAINED_FROM,
            source_asset_id="asset.model",
            target_asset_id="asset.dataset",
            metadata={},
        ),
    )
    for relationship in relationships:
        document = index_store.add_relationship(
            relationship,
            expected_revision=revision,
        )
        revision = document.index.index_revision

    context_revision = context_store.load().context_revision
    for role, asset_id in (
        (ROLE_TRAINING_DATASET, "asset.dataset"),
        (ROLE_MODEL_RESOURCE, "asset.model"),
        (ROLE_OBSERVATION_BLUEPRINT, "asset.observation"),
        (ROLE_GAMEPLAY_BLUEPRINT, "asset.gameplay"),
        (ROLE_WINDOW_TARGET, "asset.window"),
    ):
        context = context_store.set_selection(
            role,
            asset_id,
            expected_revision=context_revision,
        )
        context_revision = context.context_revision

    return {
        "project": project,
        "root": root,
        "manifest": manifest,
        "index_store": index_store,
        "context_store": context_store,
        "window_file": window_file,
    }


def _by_asset(plan):
    return {item.asset_id: item for item in plan.assets}


def _core_bytes(fixture):
    manifest = fixture["manifest"]
    index_store = fixture["index_store"]
    context_store = fixture["context_store"]
    return (
        manifest.manifest_path.read_bytes(),
        index_store.path.read_bytes(),
        context_store.path.read_bytes(),
    )


def test_pjf11_complete_package_preserves_project_truth_and_requires_explicit_external_snapshot(
    tmp_path: Path,
) -> None:
    fixture = _fixture_project(tmp_path)
    before = _core_bytes(fixture)
    plan = build_project_package_plan(
        fixture["project"].manifest_path,
        mode=PACKAGE_MODE_COMPLETE,
        snapshot_external_asset_ids=("asset.window",),
    )
    again = build_project_package_plan(
        fixture["project"].manifest_path,
        mode=PACKAGE_MODE_COMPLETE,
        snapshot_external_asset_ids=("asset.window",),
    )
    assert plan.ready is True
    assert plan.plan_fingerprint == again.plan_fingerprint
    assets = _by_asset(plan)
    assert assets["asset.dataset"].disposition == DISPOSITION_COPY_INTERNAL
    assert assets["asset.window"].disposition == DISPOSITION_SNAPSHOT_EXTERNAL

    output = tmp_path / "complete_export"
    receipt = export_project_package(plan, output)
    inspection = inspect_project_package(output)
    assert receipt.source_truth_unchanged is True
    assert inspection["ok"] is True
    assert inspection["package_fingerprint"] == receipt.package_fingerprint
    assert (
        output
        / "project"
        / "Assets"
        / "Datasets"
        / "training"
        / "annotations.json"
    ).is_file()
    snapshot_files = list((output / "external_snapshots").rglob("*"))
    assert any(path.is_file() for path in snapshot_files)
    assert _core_bytes(fixture) == before

    package_payload = json.loads(
        (output / "package_manifest.json").read_text(encoding="utf-8")
    )
    assert package_payload["project_id"] == fixture["project"].project_id
    assert package_payload["source_truth_unchanged"] is True
    assert (
        output
        / "project"
        / fixture["manifest"].manifest.asset_index_relative_path
    ).read_bytes() == fixture["index_store"].path.read_bytes()


def test_pjf11_lightweight_exports_only_project_structure_and_dependency_declarations(
    tmp_path: Path,
) -> None:
    fixture = _fixture_project(tmp_path)
    plan = build_project_package_plan(
        fixture["project"].manifest_path,
        mode=PACKAGE_MODE_LIGHTWEIGHT,
    )
    assert plan.ready is True
    assets = _by_asset(plan)
    assert assets["asset.dataset"].disposition == DISPOSITION_DECLARE_INTERNAL
    assert assets["asset.window"].disposition == DISPOSITION_REFERENCE_EXTERNAL
    assert all(not item.package_relative_path for item in plan.assets)

    output = tmp_path / "lightweight_export"
    receipt = export_project_package(plan, output)
    assert receipt.materialized_file_count == 3
    inspect_project_package(output)
    files = {
        path.relative_to(output).as_posix()
        for path in output.rglob("*")
        if path.is_file()
    }
    assert files == {
        "package_manifest.json",
        "project/koyori.project.json",
        f"project/{fixture['manifest'].manifest.asset_index_relative_path}",
        f"project/{KOYORI_PROJECT_CONTEXT_FILENAME}",
    }

    with pytest.raises(
        KoyoriProjectPackagingError,
        match="LIGHTWEIGHT_EXTERNAL_SNAPSHOT_FORBIDDEN",
    ):
        build_project_package_plan(
            fixture["project"].manifest_path,
            mode=PACKAGE_MODE_LIGHTWEIGHT,
            snapshot_external_asset_ids=("asset.window",),
        )


def test_pjf11_runtime_export_uses_context_and_operational_relationship_closure_not_training_provenance(
    tmp_path: Path,
) -> None:
    fixture = _fixture_project(tmp_path)
    plan = build_project_package_plan(
        fixture["project"].manifest_path,
        mode=PACKAGE_MODE_RUNTIME,
    )
    assert plan.ready is True
    assert set(plan.runtime_root_asset_ids) == {
        "asset.gameplay",
        "asset.model",
        "asset.observation",
        "asset.window",
    }
    assert set(plan.runtime_required_asset_ids) == {
        "asset.gameplay",
        "asset.model",
        "asset.observation",
        "asset.template",
        "asset.window",
    }
    assets = _by_asset(plan)
    assert assets["asset.dataset"].disposition == DISPOSITION_OMIT_NOT_RUNTIME
    assert assets["asset.template"].disposition == DISPOSITION_COPY_INTERNAL
    assert assets["asset.window"].disposition == DISPOSITION_REFERENCE_EXTERNAL
    assert {item["relation_type"] for item in plan.relationships} == {
        RELATION_USES,
        RELATION_OBSERVES_WITH,
        RELATION_LINKED_SHARED_RESOURCE,
    }
    assert all(
        item["relation_type"] != RELATION_TRAINED_FROM
        for item in plan.relationships
    )

    output = tmp_path / "runtime_export"
    export_project_package(plan, output)
    inspect_project_package(output)
    assert not (
        output / "project" / "Assets" / "Datasets" / "training"
    ).exists()
    assert (
        output / "project" / "Assets" / "Models" / "model.bin"
    ).is_file()
    assert (
        output / "project" / "Assets" / "Templates" / "target.bin"
    ).is_file()
    assert not (output / "external_snapshots").exists()


def test_pjf11_runtime_dependency_breakage_blocks_export_without_fallback(
    tmp_path: Path,
) -> None:
    fixture = _fixture_project(tmp_path)
    fixture["window_file"].write_text(
        '{"profile":"drifted"}\n', encoding="utf-8"
    )
    plan = build_project_package_plan(
        fixture["project"].manifest_path,
        mode=PACKAGE_MODE_RUNTIME,
    )
    assert plan.ready is False
    assert any(
        reason.startswith(
            "RUNTIME_EXTERNAL_DEPENDENCY_UNRESOLVED:asset.window:DRIFTED"
        )
        for reason in plan.blocking_reasons
    )
    with pytest.raises(
        KoyoriProjectPackagingError,
        match="PLAN_BLOCKED",
    ):
        export_project_package(plan, tmp_path / "blocked")
    assert not (tmp_path / "blocked").exists()


def test_pjf11_export_rejects_source_revision_drift_after_plan(
    tmp_path: Path,
) -> None:
    fixture = _fixture_project(tmp_path)
    plan = build_project_package_plan(
        fixture["project"].manifest_path,
        mode=PACKAGE_MODE_LIGHTWEIGHT,
    )
    extra_file = fixture["root"] / "Assets" / "extra.bin"
    extra_file.write_bytes(b"new")
    revision = fixture["index_store"].load().index.index_revision
    fixture["index_store"].add_asset(
        _entry(
            asset_id="asset.extra",
            asset_kind="template_bundle",
            ownership=OWNERSHIP_INTERNAL,
            identity_type="template_resource",
            identity={"template_id": "extra"},
            locator="Assets/extra.bin",
        ),
        expected_revision=revision,
    )

    with pytest.raises(
        KoyoriProjectPackagingError,
        match="SOURCE_CHANGED_AFTER_PLAN",
    ):
        export_project_package(plan, tmp_path / "stale_export")
    assert not (tmp_path / "stale_export").exists()


def test_pjf11_external_snapshot_is_sha_verified_file_only(
    tmp_path: Path,
) -> None:
    fixture = _fixture_project(tmp_path)
    plan = build_project_package_plan(
        fixture["project"].manifest_path,
        mode=PACKAGE_MODE_RUNTIME,
        snapshot_external_asset_ids=("asset.window",),
    )
    assert plan.ready is True
    assert (
        _by_asset(plan)["asset.window"].disposition
        == DISPOSITION_SNAPSHOT_EXTERNAL
    )

    fixture["window_file"].write_text(
        '{"profile":"changed-after-plan"}\n', encoding="utf-8"
    )
    with pytest.raises(
        KoyoriProjectPackagingError,
        match="SOURCE_CHANGED_AFTER_PLAN",
    ):
        export_project_package(plan, tmp_path / "changed_snapshot")


def test_pjf11_authority_and_import_boundary_remain_runtime_neutral() -> None:
    facts = project_packaging_authority_facts()
    assert facts["package_plan_projection_authority"] is True
    assert facts["package_output_materialization_authority"] is True
    assert facts["external_snapshot_requires_explicit_policy"] is True
    assert facts["external_snapshot_requires_exact_sha256_file"] is True
    for key in (
        "source_project_mutation_authority",
        "project_store_authority",
        "resource_store_authority",
        "domain_asset_semantic_authority",
        "asset_index_mutation_authority",
        "project_context_mutation_authority",
        "asset_relink_authority",
        "runner_authority",
        "runtime_plan_compile_authority",
        "runtime_execution_authority",
        "capture_authority",
        "input_authority",
        "input_ownership_authority",
        "model_approval_authority",
        "runtime_model_admission_authority",
        "learned_capability_promotion_authority",
        "window_runtime_lease_authority",
        "automatic_backend_selection",
        "silent_external_absorption",
        "silent_fallback",
    ):
        assert facts[key] is False

    source_path = Path("automation_studio/koyori_project_packaging.py")
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    forbidden_fragments = (
        "runtime_plan.runner",
        "input_service",
        "input_ownership",
        "capture_backend",
        "approved_model_runtime",
        "runtime_model_admission_product",
        "learned_capability",
    )
    assert not any(
        fragment in module
        for module in imported
        for fragment in forbidden_fragments
    )
