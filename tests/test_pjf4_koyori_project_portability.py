from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import shutil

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
from automation_studio.koyori_project_asset_resolution import (
    KoyoriProjectAssetResolver,
    KoyoriProjectRelinkCandidate,
    RESOLUTION_MISSING,
    RESOLUTION_RESOLVED,
)
from automation_studio.koyori_project_manifest import (
    KOYORI_PROJECT_MANIFEST_FILENAME,
    create_koyori_project_manifest,
    load_koyori_project_manifest,
)


def _sha(data: bytes) -> str:
    return "sha256:" + sha256(data).hexdigest()


def _write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _make_project(
    root: Path,
    *,
    external_window_path: Path,
) -> tuple[KoyoriProjectAssetIndexStore, dict[str, KoyoriProjectAssetEntry]]:
    manifest = create_koyori_project_manifest(
        root,
        display_name="Portable Gameplay Project",
        project_id_factory=lambda: "kproj_" + "4" * 32,
        asset_index_relative_path="Project/index.json",
    )
    store = KoyoriProjectAssetIndexStore(manifest)
    store.create()

    dataset_root = root / "Assets" / "Datasets" / "training_target"
    dataset_root.mkdir(parents=True)
    _write(dataset_root / "annotation_project.json", b'{"schema":"annotation_project_fixture"}\n')
    _write(dataset_root / "frames" / "0001.png", b"fixture-frame")

    model_bytes = b"portable-model-v1"
    model_path = _write(
        root / "Assets" / "Models" / "training_target" / "best.pt",
        model_bytes,
    )

    observer_bytes = b'{"schema":"blueprint_v2","fixture":"observer"}\n'
    observer_path = _write(
        root / "Blueprints" / "observation.blueprint_v2.json",
        observer_bytes,
    )

    gameplay_bytes = b'{"schema":"blueprint_v2","fixture":"gameplay"}\n'
    gameplay_path = _write(
        root / "Blueprints" / "gameplay.blueprint_v2.json",
        gameplay_bytes,
    )

    dataset = KoyoriProjectAssetEntry(
        asset_id="asset.dataset.training_target",
        asset_kind="annotation_project",
        ownership=OWNERSHIP_INTERNAL,
        stable_identity=KoyoriProjectStableIdentity(
            identity_type="annotation_project",
            identity={
                "project_id": "dataset.training_target",
                "revision": 7,
                "project_hash": "sha256:" + "1" * 64,
            },
        ),
        locator=KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_INTERNAL,
            relative_path="Assets/Datasets/training_target",
        ),
        fingerprint={
            "project_hash": "sha256:" + "1" * 64,
            "revision": 7,
        },
        authority="annotation_project_manifest",
        display_name="Training Target Dataset",
        tags=("training", "vision"),
    )
    model = KoyoriProjectAssetEntry(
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
            relative_path=model_path.relative_to(root).as_posix(),
        ),
        fingerprint={"sha256": _sha(model_bytes)},
        authority="saved_blueprint_v2",
        display_name="Training Target Model",
        tags=("vision", "model"),
    )
    observer = KoyoriProjectAssetEntry(
        asset_id="asset.blueprint.observation",
        asset_kind="saved_blueprint",
        ownership=OWNERSHIP_INTERNAL,
        stable_identity=KoyoriProjectStableIdentity(
            identity_type="blueprint_project_uid",
            identity={"project_uid": "a" * 32},
        ),
        locator=KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_INTERNAL,
            relative_path=observer_path.relative_to(root).as_posix(),
        ),
        fingerprint={"sha256": _sha(observer_bytes)},
        authority="saved_blueprint_v2",
        display_name="Observation Blueprint",
        tags=("observation",),
    )
    gameplay = KoyoriProjectAssetEntry(
        asset_id="asset.blueprint.gameplay",
        asset_kind="saved_blueprint",
        ownership=OWNERSHIP_INTERNAL,
        stable_identity=KoyoriProjectStableIdentity(
            identity_type="blueprint_project_uid",
            identity={"project_uid": "b" * 32},
        ),
        locator=KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_INTERNAL,
            relative_path=gameplay_path.relative_to(root).as_posix(),
        ),
        fingerprint={"sha256": _sha(gameplay_bytes)},
        authority="saved_blueprint_v2",
        display_name="Gameplay Blueprint",
        tags=("gameplay",),
    )
    window_target = KoyoriProjectAssetEntry(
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
            location_hint=str(external_window_path.resolve()),
            repository_hint="window_target_profile_repository",
        ),
        fingerprint={
            "content_hash": "sha256:" + "2" * 64,
            "revision": 3,
        },
        authority="window_target_profile_repository",
        display_name="DNF Window Target",
        tags=("shared", "gameplay"),
    )

    entries = {
        "dataset": dataset,
        "model": model,
        "observer": observer,
        "gameplay": gameplay,
        "window_target": window_target,
    }
    revision = 0
    for entry in entries.values():
        store.add_asset(entry, expected_revision=revision)
        revision += 1

    relationships = (
        KoyoriProjectAssetRelationship(
            relationship_id="rel.model.trained_from.dataset",
            relation_type=RELATION_TRAINED_FROM,
            source_asset_id=model.asset_id,
            target_asset_id=dataset.asset_id,
            metadata={"purpose": "lineage"},
        ),
        KoyoriProjectAssetRelationship(
            relationship_id="rel.observer.observes_with.model",
            relation_type=RELATION_OBSERVES_WITH,
            source_asset_id=observer.asset_id,
            target_asset_id=model.asset_id,
            metadata={"purpose": "discovery_only"},
        ),
        KoyoriProjectAssetRelationship(
            relationship_id="rel.gameplay.uses.observer",
            relation_type=RELATION_USES,
            source_asset_id=gameplay.asset_id,
            target_asset_id=observer.asset_id,
            metadata={"purpose": "project_context"},
        ),
        KoyoriProjectAssetRelationship(
            relationship_id="rel.observer.window_target",
            relation_type=RELATION_LINKED_SHARED_RESOURCE,
            source_asset_id=observer.asset_id,
            target_asset_id=window_target.asset_id,
            metadata={"role": "capture_target"},
        ),
        KoyoriProjectAssetRelationship(
            relationship_id="rel.gameplay.window_target",
            relation_type=RELATION_LINKED_SHARED_RESOURCE,
            source_asset_id=gameplay.asset_id,
            target_asset_id=window_target.asset_id,
            metadata={"role": "gameplay_target"},
        ),
    )
    for relationship in relationships:
        store.add_relationship(relationship, expected_revision=revision)
        revision += 1

    return store, entries


def _assert_internal_assets_resolve_under(
    store: KoyoriProjectAssetIndexStore,
    root: Path,
) -> None:
    resolver = KoyoriProjectAssetResolver(store)
    index = store.load().index
    internal = [item for item in index.assets if item.ownership == OWNERSHIP_INTERNAL]
    assert internal
    for asset in internal:
        result = resolver.resolve_asset(asset.asset_id)
        assert result.status == RESOLUTION_RESOLVED
        resolved = Path(result.resolved_path).resolve()
        resolved.relative_to(root.resolve())
        assert str(root.resolve()) in str(resolved)
        assert not Path(asset.locator.relative_path).is_absolute()


def test_pjf4_realistic_project_copy_preserves_identity_index_relationships_and_internal_resolution(
    tmp_path: Path,
) -> None:
    external = _write(
        tmp_path / "shared" / "window_target_profile.json",
        b'{"fixture":"window-target"}\n',
    )
    source_root = tmp_path / "volume_a" / "PortableProject"
    source_store, _entries = _make_project(
        source_root,
        external_window_path=external,
    )

    source_manifest_bytes = (
        source_root / KOYORI_PROJECT_MANIFEST_FILENAME
    ).read_bytes()
    source_index_bytes = source_store.path.read_bytes()
    source_index = source_store.load().index

    copied_root = tmp_path / "volume_b" / "PortableProjectCopy"
    copied_root.parent.mkdir(parents=True)
    shutil.copytree(source_root, copied_root)

    copied_manifest = load_koyori_project_manifest(
        copied_root / KOYORI_PROJECT_MANIFEST_FILENAME
    )
    copied_store = KoyoriProjectAssetIndexStore(copied_manifest)
    copied_index = copied_store.load().index

    assert copied_manifest.manifest.project_id == source_store.manifest_document.manifest.project_id
    assert (copied_root / KOYORI_PROJECT_MANIFEST_FILENAME).read_bytes() == source_manifest_bytes
    assert copied_store.path.read_bytes() == source_index_bytes
    assert copied_index.to_dict() == source_index.to_dict()
    assert copied_index.relationships == source_index.relationships

    _assert_internal_assets_resolve_under(copied_store, copied_root)
    for asset in copied_index.assets:
        if asset.ownership == OWNERSHIP_INTERNAL:
            assert str(source_root.resolve()) not in json.dumps(asset.to_dict())

    external_result = KoyoriProjectAssetResolver(copied_store).resolve_asset(
        "asset.window_target.dnf"
    )
    assert external_result.status == RESOLUTION_RESOLVED
    assert external_result.resolved_path == external.resolve().as_posix()


def test_pjf4_realistic_project_move_preserves_project_bytes_and_rebases_internal_resolution(
    tmp_path: Path,
) -> None:
    external = _write(
        tmp_path / "shared" / "window_target_profile.json",
        b"shared-window-profile",
    )
    original_root = tmp_path / "disk_a" / "Project"
    store, _entries = _make_project(original_root, external_window_path=external)
    manifest_before = (original_root / KOYORI_PROJECT_MANIFEST_FILENAME).read_bytes()
    index_before = store.path.read_bytes()
    project_id = store.manifest_document.manifest.project_id

    moved_root = tmp_path / "disk_b" / "Deep" / "ProjectMoved"
    moved_root.parent.mkdir(parents=True)
    shutil.move(str(original_root), moved_root)

    moved_manifest = load_koyori_project_manifest(
        moved_root / KOYORI_PROJECT_MANIFEST_FILENAME
    )
    moved_store = KoyoriProjectAssetIndexStore(moved_manifest)

    assert moved_manifest.manifest.project_id == project_id
    assert (moved_root / KOYORI_PROJECT_MANIFEST_FILENAME).read_bytes() == manifest_before
    assert moved_store.path.read_bytes() == index_before
    _assert_internal_assets_resolve_under(moved_store, moved_root)

    for asset in moved_store.load().index.assets:
        if asset.ownership == OWNERSHIP_INTERNAL:
            result = KoyoriProjectAssetResolver(moved_store).resolve_asset(asset.asset_id)
            assert str(original_root.resolve()) not in result.resolved_path


def test_pjf4_break_external_link_then_relink_once_repairs_all_project_relationship_consumers(
    tmp_path: Path,
) -> None:
    external_old = _write(
        tmp_path / "shared_a" / "window_target_profile.json",
        b'{"fixture":"window-target-v1"}\n',
    )
    root = tmp_path / "project"
    store, entries = _make_project(root, external_window_path=external_old)
    resolver = KoyoriProjectAssetResolver(store)
    window = entries["window_target"]

    external_new = tmp_path / "shared_b" / "window_target_profile.json"
    external_new.parent.mkdir(parents=True)
    shutil.move(str(external_old), external_new)

    missing = resolver.resolve_asset(window.asset_id)
    assert missing.status == RESOLUTION_MISSING

    before = store.load().index
    consumer_relations = [
        rel
        for rel in before.relationships
        if rel.target_asset_id == window.asset_id
    ]
    assert {rel.source_asset_id for rel in consumer_relations} == {
        entries["observer"].asset_id,
        entries["gameplay"].asset_id,
    }

    candidate = KoyoriProjectRelinkCandidate(
        location_hint=str(external_new.resolve()),
        repository_hint="window_target_profile_repository",
        observed_stable_identity=KoyoriProjectStableIdentity(
            identity_type=window.stable_identity.identity_type,
            identity=dict(window.stable_identity.identity),
        ),
        observed_fingerprint=dict(window.fingerprint),
    )
    relinked = resolver.relink_external_asset(
        window.asset_id,
        candidate,
        expected_revision=before.index_revision,
    )

    assert relinked.index.index_revision == before.index_revision + 1
    after_window = next(
        item for item in relinked.index.assets if item.asset_id == window.asset_id
    )
    assert after_window.locator.location_hint == str(external_new.resolve())
    assert after_window.stable_identity.to_dict() == window.stable_identity.to_dict()
    assert dict(after_window.fingerprint) == dict(window.fingerprint)

    after_consumer_relations = [
        rel
        for rel in relinked.index.relationships
        if rel.target_asset_id == window.asset_id
    ]
    assert after_consumer_relations == consumer_relations

    repaired = resolver.resolve_asset(window.asset_id)
    assert repaired.status == RESOLUTION_RESOLVED
    assert repaired.resolved_path == external_new.resolve().as_posix()


def test_pjf4_relink_in_copied_project_does_not_rewrite_source_project_index(
    tmp_path: Path,
) -> None:
    external_old = _write(
        tmp_path / "shared_a" / "window_target_profile.json",
        b"window-target",
    )
    source_root = tmp_path / "source_project"
    source_store, entries = _make_project(
        source_root,
        external_window_path=external_old,
    )
    source_index_bytes = source_store.path.read_bytes()

    copied_root = tmp_path / "copied_project"
    shutil.copytree(source_root, copied_root)
    copied_store = KoyoriProjectAssetIndexStore(
        load_koyori_project_manifest(copied_root / KOYORI_PROJECT_MANIFEST_FILENAME)
    )

    external_new = tmp_path / "shared_b" / "window_target_profile.json"
    external_new.parent.mkdir(parents=True)
    shutil.move(str(external_old), external_new)

    copied_resolver = KoyoriProjectAssetResolver(copied_store)
    copied_before = copied_store.load().index
    window = entries["window_target"]
    copied_resolver.relink_external_asset(
        window.asset_id,
        KoyoriProjectRelinkCandidate(
            location_hint=str(external_new.resolve()),
            observed_stable_identity=KoyoriProjectStableIdentity(
                identity_type=window.stable_identity.identity_type,
                identity=dict(window.stable_identity.identity),
            ),
            observed_fingerprint=dict(window.fingerprint),
        ),
        expected_revision=copied_before.index_revision,
    )

    assert source_store.path.read_bytes() == source_index_bytes
    assert KoyoriProjectAssetResolver(source_store).resolve_asset(window.asset_id).status == RESOLUTION_MISSING
    assert KoyoriProjectAssetResolver(copied_store).resolve_asset(window.asset_id).status == RESOLUTION_RESOLVED