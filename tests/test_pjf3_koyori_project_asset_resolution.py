from __future__ import annotations

import ast
from hashlib import sha256
from pathlib import Path
import shutil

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
)
from automation_studio.koyori_project_asset_resolution import (
    KoyoriProjectAssetResolutionError,
    KoyoriProjectAssetResolver,
    KoyoriProjectRelinkCandidate,
    RESOLUTION_AMBIGUOUS,
    RESOLUTION_DRIFTED,
    RESOLUTION_MISSING,
    RESOLUTION_RESOLVED,
    asset_resolution_authority_facts,
)
from automation_studio.koyori_project_manifest import (
    KOYORI_PROJECT_MANIFEST_FILENAME,
    create_koyori_project_manifest,
    load_koyori_project_manifest,
)


def _sha(data: bytes) -> str:
    return "sha256:" + sha256(data).hexdigest()


def _store(tmp_path: Path) -> KoyoriProjectAssetIndexStore:
    manifest = create_koyori_project_manifest(
        tmp_path,
        display_name="PJF3 Demo",
        project_id_factory=lambda: "kproj_" + "a" * 32,
    )
    store = KoyoriProjectAssetIndexStore(manifest)
    store.create()
    return store


def _internal_dataset() -> KoyoriProjectAssetEntry:
    return KoyoriProjectAssetEntry(
        asset_id="asset.dataset.training_target",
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
        tags=("training",),
    )


def _external_blob(path: Path, *, expected: bytes) -> KoyoriProjectAssetEntry:
    return KoyoriProjectAssetEntry(
        asset_id="asset.shared.model",
        asset_kind="model_bundle",
        ownership=OWNERSHIP_EXTERNAL,
        stable_identity=KoyoriProjectStableIdentity(
            identity_type="model_resource",
            identity={
                "model_resource_id": "shared.model.v1",
                "resource_revision": 1,
            },
        ),
        locator=KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_EXTERNAL,
            location_hint=str(path.resolve()),
            repository_hint="shared_model_repository",
        ),
        fingerprint={"sha256": _sha(expected)},
        authority="saved_blueprint_v2",
        display_name="Shared Model",
        tags=("shared",),
    )


def _external_domain_asset(path: Path) -> KoyoriProjectAssetEntry:
    return KoyoriProjectAssetEntry(
        asset_id="asset.shared.window_target",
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
            location_hint=str(path.resolve()),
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


def test_pjf3_internal_asset_resolves_relative_to_manifest_and_survives_project_move(
    tmp_path: Path,
) -> None:
    original = tmp_path / "original"
    store = _store(original)
    dataset = _internal_dataset()
    (original / dataset.locator.relative_path).mkdir(parents=True)
    store.add_asset(dataset, expected_revision=0)

    first = KoyoriProjectAssetResolver(store).resolve_asset(dataset.asset_id)
    assert first.status == RESOLUTION_RESOLVED
    assert first.fingerprint_checked is False
    assert first.exact_identity_verified is False
    assert first.reason == "DOMAIN_FINGERPRINT_NOT_EVALUATED"

    moved_root = tmp_path / "other_disk_sim" / "moved"
    moved_root.parent.mkdir(parents=True)
    shutil.move(str(original), moved_root)
    moved_manifest = load_koyori_project_manifest(
        moved_root / KOYORI_PROJECT_MANIFEST_FILENAME
    )
    moved_store = KoyoriProjectAssetIndexStore(moved_manifest)
    moved = KoyoriProjectAssetResolver(moved_store).resolve_asset(dataset.asset_id)

    assert moved.status == RESOLUTION_RESOLVED
    assert moved.resolved_path == (
        moved_root / "Assets" / "Datasets" / "training_target"
    ).resolve().as_posix()
    assert str(original.resolve()) not in moved.resolved_path


def test_pjf3_missing_internal_and_external_locators_report_missing_without_repair(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path / "project")
    internal = _internal_dataset()
    external = _external_blob(tmp_path / "missing.bin", expected=b"same")
    store.add_asset(internal, expected_revision=0)
    store.add_asset(external, expected_revision=1)

    resolver = KoyoriProjectAssetResolver(store)
    assert resolver.resolve_asset(internal.asset_id).status == RESOLUTION_MISSING
    assert resolver.resolve_asset(external.asset_id).status == RESOLUTION_MISSING
    assert store.load().index.index_revision == 2


def test_pjf3_generic_file_sha256_marks_exact_match_resolved_and_mismatch_drifted(
    tmp_path: Path,
) -> None:
    expected = b"expected-model-bytes"
    linked = tmp_path / "linked.bin"
    linked.write_bytes(expected)
    store = _store(tmp_path / "project")
    asset = _external_blob(linked, expected=expected)
    store.add_asset(asset, expected_revision=0)

    resolver = KoyoriProjectAssetResolver(store)
    exact = resolver.resolve_asset(asset.asset_id)
    assert exact.status == RESOLUTION_RESOLVED
    assert exact.fingerprint_checked is True
    assert exact.exact_identity_verified is True
    assert exact.observed_fingerprint["sha256"] == _sha(expected)

    linked.write_bytes(b"tampered")
    drifted = resolver.resolve_asset(asset.asset_id)
    assert drifted.status == RESOLUTION_DRIFTED
    assert drifted.reason == "SHA256_MISMATCH"
    assert drifted.exact_identity_verified is False


def test_pjf3_external_nonfilesystem_or_relative_hint_is_not_guessed(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path / "project")
    base = _external_domain_asset(tmp_path / "unused.json")

    relative = KoyoriProjectAssetEntry(
        asset_id="asset.relative",
        asset_kind=base.asset_kind,
        ownership=base.ownership,
        stable_identity=base.stable_identity,
        locator=KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_EXTERNAL,
            location_hint="relative/location.json",
        ),
        fingerprint=base.fingerprint,
        authority=base.authority,
        display_name="Relative external",
        tags=(),
    )
    uri = KoyoriProjectAssetEntry(
        asset_id="asset.uri",
        asset_kind=base.asset_kind,
        ownership=base.ownership,
        stable_identity=base.stable_identity,
        locator=KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_EXTERNAL,
            location_hint="resource://window-target/dnf",
        ),
        fingerprint=base.fingerprint,
        authority=base.authority,
        display_name="URI external",
        tags=(),
    )
    store.add_asset(relative, expected_revision=0)
    store.add_asset(uri, expected_revision=1)
    resolver = KoyoriProjectAssetResolver(store)

    relative_result = resolver.resolve_asset(relative.asset_id)
    uri_result = resolver.resolve_asset(uri.asset_id)
    assert relative_result.status == RESOLUTION_AMBIGUOUS
    assert relative_result.reason == "EXTERNAL_LOCATION_HINT_NOT_ABSOLUTE"
    assert uri_result.status == RESOLUTION_AMBIGUOUS
    assert uri_result.reason == "EXTERNAL_NON_FILESYSTEM_HINT_REQUIRES_DOMAIN_RESOLVER"


def test_pjf3_explicit_external_relink_updates_only_locator_and_preserves_relations(
    tmp_path: Path,
) -> None:
    expected = b"same-model-bytes"
    old = tmp_path / "offline" / "model.bin"
    new = tmp_path / "relocated" / "model.bin"
    new.parent.mkdir(parents=True)
    new.write_bytes(expected)

    store = _store(tmp_path / "project")
    shared = _external_blob(old, expected=expected)
    internal = _internal_dataset()
    store.add_asset(shared, expected_revision=0)
    store.add_asset(internal, expected_revision=1)
    relation = KoyoriProjectAssetRelationship(
        relationship_id="rel.dataset.shared",
        relation_type=RELATION_LINKED_SHARED_RESOURCE,
        source_asset_id=internal.asset_id,
        target_asset_id=shared.asset_id,
        metadata={"purpose": "shared dependency"},
    )
    store.add_relationship(relation, expected_revision=2)

    before = store.load().index
    resolver = KoyoriProjectAssetResolver(store)
    assert resolver.resolve_asset(shared.asset_id).status == RESOLUTION_MISSING

    relinked = resolver.relink_external_asset(
        shared.asset_id,
        KoyoriProjectRelinkCandidate(
            location_hint=str(new.resolve()),
            repository_hint="moved_shared_model_repository",
        ),
        expected_revision=3,
    )

    assert relinked.index.index_revision == 4
    after_asset = next(item for item in relinked.index.assets if item.asset_id == shared.asset_id)
    before_asset = next(item for item in before.assets if item.asset_id == shared.asset_id)
    assert after_asset.locator.location_hint == str(new.resolve())
    assert after_asset.locator.repository_hint == "moved_shared_model_repository"
    assert after_asset.stable_identity.to_dict() == before_asset.stable_identity.to_dict()
    assert dict(after_asset.fingerprint) == dict(before_asset.fingerprint)
    assert after_asset.authority == before_asset.authority
    assert relinked.index.relationships == before.relationships
    assert resolver.resolve_asset(shared.asset_id).status == RESOLUTION_RESOLVED


def test_pjf3_relink_wrong_candidate_fails_without_index_mutation(tmp_path: Path) -> None:
    expected = b"expected"
    old = tmp_path / "missing.bin"
    wrong = tmp_path / "wrong.bin"
    wrong.write_bytes(b"wrong")

    store = _store(tmp_path / "project")
    asset = _external_blob(old, expected=expected)
    store.add_asset(asset, expected_revision=0)
    old_text = store.path.read_text(encoding="utf-8")

    resolver = KoyoriProjectAssetResolver(store)
    with pytest.raises(
        KoyoriProjectAssetResolutionError,
        match="RELINK_VERIFICATION_FAILED:DRIFTED",
    ):
        resolver.relink_external_asset(
            asset.asset_id,
            KoyoriProjectRelinkCandidate(location_hint=str(wrong.resolve())),
            expected_revision=1,
        )

    assert store.path.read_text(encoding="utf-8") == old_text
    assert store.load().index.index_revision == 1


def test_pjf3_domain_authority_observation_can_verify_relink_without_generic_sha(
    tmp_path: Path,
) -> None:
    old = tmp_path / "missing-profiles.json"
    new = tmp_path / "profiles.json"
    new.write_text("{}", encoding="utf-8")

    store = _store(tmp_path / "project")
    asset = _external_domain_asset(old)
    store.add_asset(asset, expected_revision=0)
    resolver = KoyoriProjectAssetResolver(store)

    candidate = KoyoriProjectRelinkCandidate(
        location_hint=str(new.resolve()),
        observed_stable_identity=KoyoriProjectStableIdentity(
            identity_type="window_target_profile",
            identity=dict(asset.stable_identity.identity),
        ),
        observed_fingerprint=dict(asset.fingerprint),
    )
    evaluated = resolver.evaluate_relink_candidates(asset.asset_id, [candidate])
    assert evaluated.status == RESOLUTION_RESOLVED
    assert evaluated.exact_identity_verified is True
    assert evaluated.reason == "RELINK_DOMAIN_AUTHORITY_OBSERVATION_MATCH"

    relinked = resolver.relink_external_asset(
        asset.asset_id,
        candidate,
        expected_revision=1,
    )
    assert relinked.index.index_revision == 2
    assert relinked.index.assets[0].locator.location_hint == str(new.resolve())


def test_pjf3_multiple_verified_explicit_candidates_are_ambiguous_and_never_auto_selected(
    tmp_path: Path,
) -> None:
    expected = b"identical"
    first = tmp_path / "candidate-a.bin"
    second = tmp_path / "candidate-b.bin"
    first.write_bytes(expected)
    second.write_bytes(expected)

    store = _store(tmp_path / "project")
    asset = _external_blob(tmp_path / "offline.bin", expected=expected)
    store.add_asset(asset, expected_revision=0)
    resolver = KoyoriProjectAssetResolver(store)

    result = resolver.evaluate_relink_candidates(
        asset.asset_id,
        [
            KoyoriProjectRelinkCandidate(location_hint=str(first.resolve())),
            KoyoriProjectRelinkCandidate(location_hint=str(second.resolve())),
        ],
    )
    assert result.status == RESOLUTION_AMBIGUOUS
    assert result.reason == "MULTIPLE_VERIFIED_RELINK_CANDIDATES"
    assert store.load().index.assets[0].locator.location_hint == str(
        (tmp_path / "offline.bin").resolve()
    )


def test_pjf3_internal_relink_is_forbidden(tmp_path: Path) -> None:
    store = _store(tmp_path / "project")
    asset = _internal_dataset()
    store.add_asset(asset, expected_revision=0)
    resolver = KoyoriProjectAssetResolver(store)

    candidate_path = tmp_path / "replacement"
    candidate_path.mkdir()
    with pytest.raises(
        KoyoriProjectAssetResolutionError,
        match="RELINK_EXTERNAL_ONLY",
    ):
        resolver.relink_external_asset(
            asset.asset_id,
            KoyoriProjectRelinkCandidate(
                location_hint=str(candidate_path.resolve()),
            ),
            expected_revision=1,
        )


def test_pjf3_relink_cas_conflict_fails_closed(tmp_path: Path) -> None:
    expected = b"same"
    old = tmp_path / "old.bin"
    new = tmp_path / "new.bin"
    new.write_bytes(expected)
    store = _store(tmp_path / "project")
    asset = _external_blob(old, expected=expected)
    store.add_asset(asset, expected_revision=0)

    resolver = KoyoriProjectAssetResolver(store)
    with pytest.raises(
        KoyoriProjectAssetResolutionError,
        match="RELINK_REVISION_CONFLICT",
    ):
        resolver.relink_external_asset(
            asset.asset_id,
            KoyoriProjectRelinkCandidate(location_hint=str(new.resolve())),
            expected_revision=0,
        )


def test_pjf3_authority_surface_has_no_search_payload_or_execution_authority() -> None:
    assert asset_resolution_authority_facts() == {
        "data_only": True,
        "locator_resolution_authority": True,
        "explicit_relink_metadata_authority": True,
        "automatic_search_authority": False,
        "directory_crawl": False,
        "domain_asset_semantic_authority": False,
        "resource_store_authority": False,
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
        "silent_repair": False,
    }

    source_path = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "koyori_project_asset_resolution.py"
    )
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    allowed = {
        "automation_studio.koyori_project_asset_index",
    }
    project_imports = {
        name for name in imported if name.startswith("automation_studio.")
    }
    assert project_imports == allowed

    forbidden = (
        "runtime_plan",
        "runner",
        "capture",
        "input",
        "model_resource",
        "learned_capability",
        "window_target_profile_repository",
        "learned_behavior_library",
        "canonical_product_run_service",
        "resident_application_host",
    )
    lowered = source_path.read_text(encoding="utf-8").casefold()
    for token in forbidden:
        assert f"from automation_studio.{token}" not in lowered
        assert f"import automation_studio.{token}" not in lowered
