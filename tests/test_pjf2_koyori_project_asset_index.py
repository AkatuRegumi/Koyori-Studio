from __future__ import annotations

from dataclasses import replace
import ast
import json
from pathlib import Path
import shutil

import pytest

from automation_studio.koyori_project_asset_index import (
    KOYORI_PROJECT_ASSET_INDEX_CONTRACT,
    KOYORI_PROJECT_ASSET_INDEX_SCHEMA,
    KoyoriProjectAssetEntry,
    KoyoriProjectAssetIndex,
    KoyoriProjectAssetIndexError,
    KoyoriProjectAssetIndexStore,
    KoyoriProjectAssetLocator,
    KoyoriProjectAssetRelationship,
    KoyoriProjectStableIdentity,
    OWNERSHIP_EXTERNAL,
    OWNERSHIP_INTERNAL,
    RELATION_LINKED_SHARED_RESOURCE,
    RELATION_TRAINED_FROM,
    SUPPORTED_RELATION_TYPES,
    asset_index_authority_facts,
)
from automation_studio.koyori_project_manifest import (
    KOYORI_PROJECT_MANIFEST_FILENAME,
    create_koyori_project_manifest,
    load_koyori_project_manifest,
)


def _manifest(tmp_path: Path, *, index_path: str = "project_asset_index.json"):
    return create_koyori_project_manifest(
        tmp_path,
        display_name="PJF2 Demo",
        project_id_factory=lambda: "kproj_" + "a" * 32,
        asset_index_relative_path=index_path,
    )


def _internal_dataset(asset_id: str = "asset.dataset.training_target") -> KoyoriProjectAssetEntry:
    return KoyoriProjectAssetEntry(
        asset_id=asset_id,
        asset_kind="annotation_project",
        ownership=OWNERSHIP_INTERNAL,
        stable_identity=KoyoriProjectStableIdentity(
            identity_type="annotation_project",
            identity={
                "project_id": "dataset.training_target",
                "revision": 4,
                "project_hash": "sha256:" + "1" * 64,
            },
        ),
        locator=KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_INTERNAL,
            relative_path="Assets/Datasets/training_target",
        ),
        fingerprint={
            "project_hash": "sha256:" + "1" * 64,
            "revision": 4,
        },
        authority="annotation_project_manifest",
        display_name="Training Target Dataset",
        tags=("training", "vision"),
    )


def _external_window_target() -> KoyoriProjectAssetEntry:
    return KoyoriProjectAssetEntry(
        asset_id="asset.window_target.dnf",
        asset_kind="product_window_target",
        ownership=OWNERSHIP_EXTERNAL,
        stable_identity=KoyoriProjectStableIdentity(
            identity_type="window_target_profile",
            identity={
                "profile_id": "dnf-window",
                "profile_revision": 3,
                "content_hash": "sha256:" + "2" * 64,
            },
        ),
        locator=KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_EXTERNAL,
            location_hint=r"D:\KoyoriShared\window_targets\profiles.json",
            repository_hint="window_target_profile_repository",
        ),
        fingerprint={
            "content_hash": "sha256:" + "2" * 64,
            "revision": 3,
        },
        authority="window_target_profile_repository",
        display_name="DNF Window Target",
        tags=("shared",),
    )


def _internal_model() -> KoyoriProjectAssetEntry:
    return KoyoriProjectAssetEntry(
        asset_id="asset.model.training_target.v1",
        asset_kind="model_bundle",
        ownership=OWNERSHIP_INTERNAL,
        stable_identity=KoyoriProjectStableIdentity(
            identity_type="model_resource",
            identity={
                "model_resource_id": "model.training_target.v1",
                "resource_revision": 1,
            },
        ),
        locator=KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_INTERNAL,
            relative_path="Assets/Models/training_target/v1",
        ),
        fingerprint={"sha256": "sha256:" + "3" * 64},
        authority="saved_blueprint_v2",
        display_name="Training Target Model V1",
        tags=("vision", "model"),
    )


def test_pjf2_create_empty_index_is_bound_to_manifest_and_creates_no_asset_payloads(
    tmp_path: Path,
) -> None:
    manifest = _manifest(tmp_path / "project", index_path="Index/assets.json")
    store = KoyoriProjectAssetIndexStore(manifest)
    created = store.create()

    assert created.index.schema == KOYORI_PROJECT_ASSET_INDEX_SCHEMA
    assert created.index.contract == KOYORI_PROJECT_ASSET_INDEX_CONTRACT
    assert created.index.project_id == manifest.manifest.project_id
    assert created.index.index_revision == 0
    assert created.index.assets == ()
    assert created.index.relationships == ()
    assert created.index_path == manifest.asset_index_path
    assert created.project_root == manifest.project_root

    files = sorted(
        path.relative_to(manifest.project_root).as_posix()
        for path in manifest.project_root.rglob("*")
        if path.is_file() and not path.name.startswith(".")
    )
    assert files == ["Index/assets.json", KOYORI_PROJECT_MANIFEST_FILENAME]


def test_pjf2_internal_and_external_asset_entries_roundtrip_without_domain_payload_duplication(
    tmp_path: Path,
) -> None:
    manifest = _manifest(tmp_path / "project")
    store = KoyoriProjectAssetIndexStore(manifest)
    store.create()
    first = store.add_asset(_internal_dataset(), expected_revision=0)
    second = store.add_asset(_external_window_target(), expected_revision=1)

    assert second.index.index_revision == 2
    assert [item.asset_id for item in second.index.assets] == [
        "asset.dataset.training_target",
        "asset.window_target.dnf",
    ]

    dataset, target = second.index.assets
    assert dataset.locator.to_dict() == {
        "relative_path": "Assets/Datasets/training_target"
    }
    assert dataset.stable_identity.identity["project_id"] == "dataset.training_target"
    assert dataset.authority == "annotation_project_manifest"

    assert target.locator.location_hint == r"D:\KoyoriShared\window_targets\profiles.json"
    assert target.locator.repository_hint == "window_target_profile_repository"
    assert target.authority == "window_target_profile_repository"

    serialized = json.loads(store.path.read_text(encoding="utf-8"))
    assert serialized["assets"][0]["stable_identity"]["identity"]["project_id"] == "dataset.training_target"
    assert "frames" not in serialized["assets"][0]
    assert "annotations" not in serialized["assets"][0]
    assert "runtime_lease" not in json.dumps(serialized).casefold()


def test_pjf2_small_typed_relation_vocabulary_and_existing_authority_relationships(
    tmp_path: Path,
) -> None:
    manifest = _manifest(tmp_path / "project")
    store = KoyoriProjectAssetIndexStore(manifest)
    store.create()
    store.add_asset(_internal_dataset(), expected_revision=0)
    store.add_asset(_internal_model(), expected_revision=1)

    relationship = KoyoriProjectAssetRelationship(
        relationship_id="rel.model.trained_from.dataset",
        relation_type=RELATION_TRAINED_FROM,
        source_asset_id="asset.model.training_target.v1",
        target_asset_id="asset.dataset.training_target",
        metadata={"purpose": "discovery_and_lineage_only"},
    )
    result = store.add_relationship(relationship, expected_revision=2)

    assert result.index.index_revision == 3
    assert result.index.relationships == (relationship,)
    assert RELATION_TRAINED_FROM in SUPPORTED_RELATION_TYPES
    assert RELATION_LINKED_SHARED_RESOURCE in SUPPORTED_RELATION_TYPES

    with pytest.raises(
        KoyoriProjectAssetIndexError,
        match="RELATIONSHIP_TYPE_UNSUPPORTED",
    ):
        KoyoriProjectAssetRelationship(
            relationship_id="rel.bad.runtime_sequence",
            relation_type="execute_next",
            source_asset_id="asset.model.training_target.v1",
            target_asset_id="asset.dataset.training_target",
            metadata={},
        )


def test_pjf2_internal_locator_rejects_absolute_parent_escape_and_external_shape_mix(
    tmp_path: Path,
) -> None:
    with pytest.raises(
        KoyoriProjectAssetIndexError,
        match="ABSOLUTE_PATH_FORBIDDEN",
    ):
        KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_INTERNAL,
            relative_path=str((tmp_path / "absolute").resolve()),
        )

    with pytest.raises(
        KoyoriProjectAssetIndexError,
        match="PARENT_ESCAPE_FORBIDDEN",
    ):
        KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_INTERNAL,
            relative_path="../escape",
        )

    with pytest.raises(
        KoyoriProjectAssetIndexError,
        match="ABSOLUTE_PATH_FORBIDDEN",
    ):
        KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_INTERNAL,
            relative_path=r"\\drive_rooted_escape",
        )

    with pytest.raises(
        KoyoriProjectAssetIndexError,
        match="EXTERNAL_HINT_FORBIDDEN",
    ):
        KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_INTERNAL,
            relative_path="Assets/ok",
            location_hint="must-not-coexist",
        )

    with pytest.raises(
        KoyoriProjectAssetIndexError,
        match="LOCATION_HINT_REQUIRED",
    ):
        KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_EXTERNAL,
            location_hint="",
        )


def test_pjf2_dangling_self_duplicate_assets_and_relationships_fail_closed(
    tmp_path: Path,
) -> None:
    dataset = _internal_dataset()
    model = _internal_model()

    with pytest.raises(KoyoriProjectAssetIndexError, match="ASSET_ID_DUPLICATE"):
        KoyoriProjectAssetIndex(
            project_id="kproj_" + "a" * 32,
            assets=(dataset, dataset),
        )

    with pytest.raises(
        KoyoriProjectAssetIndexError,
        match="SELF_REFERENCE_FORBIDDEN",
    ):
        KoyoriProjectAssetRelationship(
            relationship_id="rel.self",
            relation_type=RELATION_TRAINED_FROM,
            source_asset_id=dataset.asset_id,
            target_asset_id=dataset.asset_id,
            metadata={},
        )

    dangling = KoyoriProjectAssetRelationship(
        relationship_id="rel.dangling",
        relation_type=RELATION_TRAINED_FROM,
        source_asset_id=model.asset_id,
        target_asset_id=dataset.asset_id,
        metadata={},
    )
    with pytest.raises(
        KoyoriProjectAssetIndexError,
        match="RELATIONSHIP_SOURCE_ASSET_MISSING",
    ):
        KoyoriProjectAssetIndex(
            project_id="kproj_" + "a" * 32,
            assets=(dataset,),
            relationships=(dangling,),
        )

    duplicate_rel = KoyoriProjectAssetRelationship(
        relationship_id="rel.duplicate",
        relation_type=RELATION_TRAINED_FROM,
        source_asset_id=model.asset_id,
        target_asset_id=dataset.asset_id,
        metadata={},
    )
    with pytest.raises(
        KoyoriProjectAssetIndexError,
        match="RELATIONSHIP_ID_DUPLICATE",
    ):
        KoyoriProjectAssetIndex(
            project_id="kproj_" + "a" * 32,
            assets=(dataset, model),
            relationships=(duplicate_rel, duplicate_rel),
        )


def test_pjf2_index_is_strictly_bound_to_manifest_project_id(tmp_path: Path) -> None:
    manifest = _manifest(tmp_path / "project")
    store = KoyoriProjectAssetIndexStore(manifest)
    store.create()

    payload = json.loads(store.path.read_text(encoding="utf-8"))
    payload["project_id"] = "kproj_" + "b" * 32
    store.path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(
        KoyoriProjectAssetIndexError,
        match="PROJECT_ID_MISMATCH",
    ):
        store.load()


def test_pjf2_complete_folder_move_preserves_identity_and_internal_locator_bytes(
    tmp_path: Path,
) -> None:
    original_root = tmp_path / "original"
    manifest = _manifest(original_root, index_path="Index/project-assets.json")
    store = KoyoriProjectAssetIndexStore(manifest)
    store.create()
    store.add_asset(_internal_dataset(), expected_revision=0)

    before = json.loads(store.path.read_text(encoding="utf-8"))
    moved_root = tmp_path / "elsewhere" / "moved"
    moved_root.parent.mkdir(parents=True)
    shutil.move(str(original_root), moved_root)

    moved_manifest = load_koyori_project_manifest(
        moved_root / KOYORI_PROJECT_MANIFEST_FILENAME
    )
    moved_store = KoyoriProjectAssetIndexStore(moved_manifest)
    moved = moved_store.load()

    assert moved.index.project_id == manifest.manifest.project_id
    assert moved.index.assets[0].locator.relative_path == "Assets/Datasets/training_target"
    assert moved_store.path == (moved_root / "Index" / "project-assets.json").resolve()
    after = json.loads(moved_store.path.read_text(encoding="utf-8"))
    assert before == after
    assert str(original_root.resolve()) not in json.dumps(after)


def test_pjf2_external_location_is_only_a_hint_and_is_not_resolved_or_repaired(
    tmp_path: Path,
) -> None:
    manifest = _manifest(tmp_path / "project")
    store = KoyoriProjectAssetIndexStore(manifest)
    store.create()
    missing = _external_window_target()
    result = store.add_asset(missing, expected_revision=0)

    assert result.index.assets[0].locator.location_hint == r"D:\KoyoriShared\window_targets\profiles.json"
    diagnostics = result.diagnostics()
    assert diagnostics["asset_resolution_authority"] is False
    assert diagnostics["relink_authority"] is False
    assert diagnostics["silent_repair"] is False


def test_pjf2_cas_and_atomic_replace_failure_preserve_previous_index(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import automation_studio.koyori_project_asset_index as module

    manifest = _manifest(tmp_path / "project")
    store = KoyoriProjectAssetIndexStore(manifest)
    created = store.create()
    saved = store.add_asset(_internal_dataset(), expected_revision=0)
    assert saved.index.index_revision == 1

    invalid_target = replace(
        saved.index,
        index_revision=2,
        assets=saved.index.assets + (_internal_model(),),
    )
    with pytest.raises(
        KoyoriProjectAssetIndexError,
        match="TARGET_REVISION_INVALID",
    ):
        store.compare_and_swap_write(invalid_target, expected_revision=0)

    stale_next = replace(
        saved.index,
        index_revision=1,
        assets=saved.index.assets + (_internal_model(),),
    )
    with pytest.raises(
        KoyoriProjectAssetIndexError,
        match="REVISION_CONFLICT",
    ):
        store.compare_and_swap_write(stale_next, expected_revision=0)

    old_text = store.path.read_text(encoding="utf-8")
    valid_next = replace(
        saved.index,
        index_revision=2,
        assets=saved.index.assets + (_internal_model(),),
    )

    def _fail_replace(_source, _target):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(module.os, "replace", _fail_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        store.compare_and_swap_write(valid_next, expected_revision=1)

    assert store.path.read_text(encoding="utf-8") == old_text
    assert not list(store.path.parent.glob(".*.tmp"))
    assert created.index.index_revision == 0


def test_pjf2_frozen_metadata_can_be_reused_by_immutable_asset_reconstruction() -> None:
    original = _internal_dataset()
    reconstructed = replace(
        original,
        display_name="Reconstructed Dataset",
        fingerprint=original.fingerprint,
    )

    assert reconstructed.display_name == "Reconstructed Dataset"
    assert dict(reconstructed.fingerprint) == dict(original.fingerprint)
    assert reconstructed.fingerprint is not original.fingerprint
    assert reconstructed.to_dict()["fingerprint"] == original.to_dict()["fingerprint"]


def test_pjf2_exact_schema_rejects_unknown_top_level_asset_and_relation_fields(
    tmp_path: Path,
) -> None:
    manifest = _manifest(tmp_path / "project")
    store = KoyoriProjectAssetIndexStore(manifest)
    store.create()
    store.add_asset(_internal_dataset(), expected_revision=0)

    payload = json.loads(store.path.read_text(encoding="utf-8"))
    payload["runtime_backend"] = "hidden"
    store.path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(KoyoriProjectAssetIndexError, match="ADDITIONAL_FIELD"):
        store.load()

    entry = _internal_dataset().to_dict()
    entry["payload_copy"] = {"annotations": []}
    with pytest.raises(KoyoriProjectAssetIndexError, match="ASSET_ENTRY_ADDITIONAL_FIELD"):
        KoyoriProjectAssetEntry.from_dict(entry)

    relation = KoyoriProjectAssetRelationship(
        relationship_id="rel.model.dataset",
        relation_type=RELATION_TRAINED_FROM,
        source_asset_id="asset.model.training_target.v1",
        target_asset_id="asset.dataset.training_target",
        metadata={},
    ).to_dict()
    relation["execute_next"] = True
    with pytest.raises(KoyoriProjectAssetIndexError, match="RELATIONSHIP_ADDITIONAL_FIELD"):
        KoyoriProjectAssetRelationship.from_dict(relation)


def test_pjf2_authority_surface_is_metadata_only_and_has_no_execution_or_domain_authority_imports() -> None:
    assert asset_index_authority_facts() == {
        "data_only": True,
        "index_metadata_authority": True,
        "domain_asset_semantic_authority": False,
        "resource_store_authority": False,
        "asset_payload_mutation_authority": False,
        "asset_resolution_authority": False,
        "relink_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "input_ownership_authority": False,
        "model_approval_authority": False,
        "learned_capability_promotion_authority": False,
        "window_runtime_lease_authority": False,
        "automatic_backend_selection": False,
        "silent_repair": False,
    }

    source_path = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "koyori_project_asset_index.py"
    )
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    allowed_project_import = "automation_studio.koyori_project_manifest"
    forbidden_prefixes = (
        "automation_studio.runtime_plan",
        "automation_studio.runner",
        "automation_studio.capture",
        "automation_studio.input",
        "automation_studio.canonical_product_run_service",
        "automation_studio.canonical_application_run_service",
        "automation_studio.resident_application_host",
        "automation_studio.model_resource",
        "automation_studio.training_dataset_project",
        "automation_studio.learned_capability",
        "automation_studio.product_window_target_binding",
        "automation_studio.window_target_profile_repository",
    )
    assert allowed_project_import in imported
    assert not any(name.startswith(forbidden_prefixes) for name in imported)
