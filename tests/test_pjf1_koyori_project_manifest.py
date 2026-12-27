from __future__ import annotations

from dataclasses import replace
import ast
import json
from pathlib import Path
import shutil

import pytest

from automation_studio.koyori_project_manifest import (
    DEFAULT_ASSET_INDEX_RELATIVE_PATH,
    KOYORI_PROJECT_MANIFEST_CONTRACT,
    KOYORI_PROJECT_MANIFEST_FILENAME,
    KOYORI_PROJECT_MANIFEST_SCHEMA,
    KOYORI_PROJECT_ROOT_POLICY,
    KoyoriProjectManifest,
    KoyoriProjectManifestError,
    create_koyori_project_manifest,
    load_koyori_project_manifest,
    project_manifest_authority_facts,
    save_koyori_project_manifest_atomic,
)


def test_pjf1_create_roundtrip_and_project_root_is_manifest_directory(tmp_path: Path) -> None:
    root = tmp_path / "My Project"
    document = create_koyori_project_manifest(
        root,
        display_name="DNF Training",
        project_id_factory=lambda: "kproj_" + "a" * 32,
    )

    assert document.manifest.schema == KOYORI_PROJECT_MANIFEST_SCHEMA
    assert document.manifest.contract == KOYORI_PROJECT_MANIFEST_CONTRACT
    assert document.manifest.project_id == "kproj_" + "a" * 32
    assert document.manifest.display_name == "DNF Training"
    assert document.manifest.manifest_revision == 0
    assert document.manifest.project_root_policy == KOYORI_PROJECT_ROOT_POLICY
    assert document.manifest.asset_index_relative_path == DEFAULT_ASSET_INDEX_RELATIVE_PATH
    assert document.manifest_path == (root / KOYORI_PROJECT_MANIFEST_FILENAME).resolve()
    assert document.project_root == root.resolve()
    assert document.asset_index_path == (root / DEFAULT_ASSET_INDEX_RELATIVE_PATH).resolve()
    assert document.asset_index_path.exists() is False

    loaded = load_koyori_project_manifest(document.manifest_path)
    assert loaded.manifest == document.manifest
    assert loaded.project_root == root.resolve()


def test_pjf1_complete_folder_move_preserves_project_identity_and_relative_index_locator(tmp_path: Path) -> None:
    original_root = tmp_path / "original"
    created = create_koyori_project_manifest(
        original_root,
        display_name="Portable",
        project_id_factory=lambda: "kproj_" + "b" * 32,
        asset_index_relative_path="indexes/assets.json",
    )

    moved_root = tmp_path / "nested" / "moved"
    moved_root.parent.mkdir(parents=True)
    shutil.move(str(original_root), moved_root)

    moved = load_koyori_project_manifest(moved_root / KOYORI_PROJECT_MANIFEST_FILENAME)
    assert moved.manifest.project_id == created.manifest.project_id
    assert moved.project_root == moved_root.resolve()
    assert moved.asset_index_path == (moved_root / "indexes" / "assets.json").resolve()
    assert str(original_root.resolve()) not in json.dumps(moved.manifest.to_dict())


def test_pjf1_rejects_absolute_parent_escape_and_blueprint_project_uid_shape(tmp_path: Path) -> None:
    with pytest.raises(KoyoriProjectManifestError, match="ASSET_INDEX_PATH_NOT_RELATIVE"):
        KoyoriProjectManifest(
            project_id="kproj_" + "c" * 32,
            display_name="Bad",
            asset_index_relative_path=str((tmp_path / "absolute.json").resolve()),
        )

    with pytest.raises(KoyoriProjectManifestError, match="ASSET_INDEX_PATH_NOT_RELATIVE"):
        KoyoriProjectManifest(
            project_id="kproj_" + "c" * 32,
            display_name="Bad",
            asset_index_relative_path="../escape.json",
        )

    with pytest.raises(KoyoriProjectManifestError, match="KOYORI_PROJECT_ID_INVALID"):
        KoyoriProjectManifest(
            project_id="d" * 32,
            display_name="Must not reuse Blueprint project_uid shape",
        )


def test_pjf1_manifest_schema_is_exact_and_fail_closed(tmp_path: Path) -> None:
    path = tmp_path / KOYORI_PROJECT_MANIFEST_FILENAME
    document = create_koyori_project_manifest(
        tmp_path,
        display_name="Exact",
        project_id_factory=lambda: "kproj_" + "e" * 32,
    )
    payload = document.manifest.to_dict()
    payload["surprise_runtime_backend"] = "hidden"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(KoyoriProjectManifestError, match="ADDITIONAL_FIELD"):
        load_koyori_project_manifest(path)


def test_pjf1_atomic_save_preserves_old_manifest_on_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import automation_studio.koyori_project_manifest as module

    created = create_koyori_project_manifest(
        tmp_path,
        display_name="Original",
        project_id_factory=lambda: "kproj_" + "f" * 32,
    )
    old_text = created.manifest_path.read_text(encoding="utf-8")
    changed = replace(created.manifest, display_name="Changed", manifest_revision=1)

    def _fail_replace(_source, _target):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(module.os, "replace", _fail_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        save_koyori_project_manifest_atomic(
            changed,
            created.manifest_path,
            expected_revision=0,
        )

    assert created.manifest_path.read_text(encoding="utf-8") == old_text
    assert not list(tmp_path.glob(".*.tmp"))


def test_pjf1_expected_revision_is_fail_closed(tmp_path: Path) -> None:
    created = create_koyori_project_manifest(
        tmp_path,
        display_name="CAS",
        project_id_factory=lambda: "kproj_" + "1" * 32,
    )
    revision_1 = replace(created.manifest, display_name="Revision 1", manifest_revision=1)
    saved = save_koyori_project_manifest_atomic(
        revision_1,
        created.manifest_path,
        expected_revision=0,
    )
    assert saved.manifest.manifest_revision == 1

    stale = replace(saved.manifest, display_name="Stale", manifest_revision=1)
    with pytest.raises(KoyoriProjectManifestError, match="REVISION_CONFLICT"):
        save_koyori_project_manifest_atomic(
            stale,
            created.manifest_path,
            expected_revision=0,
        )
    assert load_koyori_project_manifest(created.manifest_path).manifest.display_name == "Revision 1"


def test_pjf1_create_does_not_materialize_asset_index_or_other_product_assets(tmp_path: Path) -> None:
    document = create_koyori_project_manifest(
        tmp_path / "project",
        display_name="Manifest Only",
        project_id_factory=lambda: "kproj_" + "2" * 32,
    )
    files = sorted(
        path.relative_to(document.project_root).as_posix()
        for path in document.project_root.rglob("*")
        if path.is_file()
    )
    assert files == [KOYORI_PROJECT_MANIFEST_FILENAME]


def test_pjf1_authority_surface_is_data_only_and_has_no_execution_imports() -> None:
    assert project_manifest_authority_facts() == {
        "data_only": True,
        "asset_index_mutation_authority": False,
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
        / "koyori_project_manifest.py"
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
        "automation_studio.canonical_application_run_service",
        "automation_studio.resident_application_host",
        "automation_studio.model_resource",
        "automation_studio.learned_capability",
    )
    assert not any(name.startswith(forbidden_prefixes) for name in imported)
