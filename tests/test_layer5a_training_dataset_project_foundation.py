from __future__ import annotations

import ast
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import struct
import zlib

import pytest

from automation_studio.training_dataset_project import (
    ANNOTATION_PROJECT_CONTRACT,
    ANNOTATION_PROJECT_SCHEMA,
    AnnotationProjectStore,
    BoundingBox,
    SplitConfig,
    TrainingDatasetProjectError,
    _project_hash,
    _sha256_value,
    project_authority_facts,
)


def _png(path: Path, width: int, height: int, rgb: tuple[int, int, int]) -> None:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    row = b"\x00" + bytes(rgb) * width
    raw = row * height
    payload = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


def _make_project(tmp_path: Path, *, image_count: int = 3) -> tuple[AnnotationProjectStore, list[str]]:
    source = tmp_path / "source"
    colors = [(30, 40, 50), (60, 70, 80), (90, 100, 110), (120, 130, 140)]
    for index in range(image_count):
        _png(source / f"frame_{index}.png", 100, 50, colors[index % len(colors)])
    store = AnnotationProjectStore(tmp_path / "project")
    created = store.create(
        project_id="dataset.demo",
        display_name="Dataset Demo",
        classes=["enemy", "loot"],
        split=SplitConfig(seed="fixed-seed", train=0.6, val=0.2, test=0.2),
        extras={"future_top_level": {"preserve": True}},
    )
    assert created.revision == 0
    result = store.import_image_folder(source, expected_revision=0)
    assert len(result.imported) == image_count
    return store, [item.frame_id for item in result.imported]


def test_project_hash_matches_legacy_canonical_bytes_without_mutating_payload() -> None:
    payload = {"project_hash": "excluded", "extras": {"中文": [1, 2.0, None, {"b": 2, "a": True}]}, 4: ["frame"]}
    original = deepcopy(payload)
    legacy = {str(key): deepcopy(value) for key, value in payload.items() if str(key) != "project_hash"}
    assert _project_hash(payload) == _sha256_value(legacy)
    assert payload == original


def test_frame_read_reuses_verified_metadata_but_rechecks_disk_and_project(tmp_path, monkeypatch):
    store, frame_ids = _make_project(tmp_path)
    project = store.load(verify_frame_files=False)
    frame = project.frames[0]
    frame_path = store.root / frame.relative_path
    pixels = frame_path.read_bytes()
    loads = []
    load_unlocked = store._load_unlocked

    def count_loads(*, verify_frame_files=True):
        loads.append(verify_frame_files)
        return load_unlocked(verify_frame_files=verify_frame_files)

    monkeypatch.setattr(store, "_load_unlocked", count_loads)
    assert store.read_frame_bytes(frame.frame_id, expected_project_hash=project.project_hash) == pixels
    assert loads == []
    with pytest.raises(TrainingDatasetProjectError, match="REPLAY_REVIEW_PROJECT_CHANGED"):
        store.read_frame_bytes(frame.frame_id, expected_project_hash="sha256:" + "0" * 64)
    assert loads == [False]
    loads.clear()

    stat = frame_path.stat()
    frame_path.write_bytes(pixels[:-1] + bytes([pixels[-1] ^ 1]))
    os.utime(frame_path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    with pytest.raises(TrainingDatasetProjectError, match="FRAME_FILE_HASH_MISMATCH"):
        store.read_frame_bytes(frame.frame_id, expected_project_hash=project.project_hash)
    assert loads == []
    frame_path.write_bytes(pixels)

    store.add_annotation(frame_id=frame_ids[0], class_id=0, bbox=BoundingBox(1, 2, 4, 5),
                         source="manual_keyframe", expected_revision=project.revision)
    committed = AnnotationProjectStore(store.root).load(verify_frame_files=False)
    loads.clear()
    assert store.read_frame_bytes(frame.frame_id, expected_project_hash=committed.project_hash) == pixels
    assert loads == []

    AnnotationProjectStore(store.root).add_annotation(
        frame_id=frame_ids[1], class_id=0, bbox=BoundingBox(1, 2, 4, 5),
        source="manual_keyframe", expected_revision=committed.revision,
    )
    with pytest.raises(TrainingDatasetProjectError, match="REPLAY_REVIEW_PROJECT_CHANGED"):
        store.read_frame_bytes(frame.frame_id, expected_project_hash=committed.project_hash)
    assert loads == [False]
    latest = store.load(verify_frame_files=False)
    stat = store.path.stat()
    text = store.path.read_text(encoding="utf-8")
    store.path.write_text(text.replace("Dataset Demo", "Dataset Fake"), encoding="utf-8", newline="\n")
    os.utime(store.path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    loads.clear()
    with pytest.raises(TrainingDatasetProjectError, match="ANNOTATION_PROJECT_HASH_MISMATCH"):
        store.read_frame_bytes(frame.frame_id, expected_project_hash=latest.project_hash)
    assert loads == [False]


def test_project_roundtrip_is_relocatable_versioned_and_preserves_unknown_fields(tmp_path: Path) -> None:
    store, frame_ids = _make_project(tmp_path)
    project = store.load()
    assert project.schema == ANNOTATION_PROJECT_SCHEMA
    assert project.contract == ANNOTATION_PROJECT_CONTRACT
    assert project.revision == 1
    assert project.extras["future_top_level"] == {"preserve": True}
    assert all(not Path(frame.relative_path).is_absolute() for frame in project.frames)
    assert [item.class_id for item in project.classes] == [0, 1]
    assert [item.name for item in project.classes] == ["enemy", "loot"]

    payload = json.loads(store.path.read_text(encoding="utf-8"))
    payload["future_after_save"] = [1, 2, 3]
    payload["project_hash"] = "sha256:" + ("0" * 64)
    from automation_studio import training_dataset_project as module

    payload["project_hash"] = module._project_hash(payload)
    store.path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    reloaded = store.load()
    assert reloaded.extras["future_after_save"] == [1, 2, 3]

    moved_root = tmp_path / "moved" / "project"
    moved_root.parent.mkdir(parents=True)
    shutil.move(str(store.root), moved_root)
    moved = AnnotationProjectStore(moved_root).load()
    assert [item.frame_id for item in moved.frames] == frame_ids
    assert moved.extras["future_after_save"] == [1, 2, 3]


def test_manual_bbox_is_validated_and_yolo_export_is_deterministic(tmp_path: Path) -> None:
    store, frame_ids = _make_project(tmp_path)
    annotation = store.add_annotation(
        frame_id=frame_ids[0],
        class_id=0,
        bbox=BoundingBox(10, 5, 20, 10),
        source="manual_keyframe",
        review_status="confirmed",
        expected_revision=1,
    )
    project = store.load()
    assert project.revision == 2
    assert annotation.annotation_id

    track = store.add_track(
        class_id=0,
        annotation_ids=[annotation.annotation_id],
        track_id="track.manual.test",
        expected_revision=2,
    )
    assert track.annotation_ids == (annotation.annotation_id,)
    store.add_hard_sample(
        frame_id=frame_ids[0],
        reason="false_negative",
        annotation_ids=[annotation.annotation_id],
        metadata={"source": "manual-review"},
        expected_revision=3,
    )
    project = store.load()
    assert project.revision == 4
    assert project.hard_samples[0].reason == "false_negative"

    export_a = store.export_yolo_detect(tmp_path / "export_a")
    export_b = store.export_yolo_detect(tmp_path / "export_b")
    assert export_a.ok and export_b.ok
    assert export_a.dataset_hash == export_b.dataset_hash
    assert export_a.dataset_version_id == export_b.dataset_version_id
    assert export_a.image_count == 3
    assert export_a.annotation_count == 1
    assert sum(export_a.split_counts.values()) == 3

    project = store.load()
    split = project.split.split_for(frame_ids[0])
    label = (tmp_path / "export_a" / "labels" / split / f"{frame_ids[0]}.txt").read_text(encoding="utf-8")
    assert label == "0 0.20000000 0.20000000 0.20000000 0.20000000\n"
    yaml_path = tmp_path / "export_a" / "data.yaml"
    yaml = yaml_path.read_text(encoding="utf-8")
    assert "path:" not in yaml
    assert "train: images/train" in yaml
    assert "val: images/val" in yaml
    assert "test: images/test" in yaml
    assert (yaml_path.parent / "images" / "train").is_dir()
    assert (yaml_path.parent / "images" / "val").is_dir()
    assert (yaml_path.parent / "images" / "test").is_dir()
    assert '0: "enemy"' in yaml
    assert '1: "loot"' in yaml
    version = json.loads((tmp_path / "export_a" / "dataset_version.json").read_text(encoding="utf-8"))
    assert version["dataset_version_id"] == export_a.dataset_version_id
    from automation_studio.training_dataset_project import DatasetVersion
    parsed_version = DatasetVersion.from_dict(version)
    assert parsed_version.dataset_hash == export_a.dataset_hash
    receipt = json.loads((tmp_path / "export_a" / "export_receipt.json").read_text(encoding="utf-8"))
    assert receipt["no_runner"] is True
    assert receipt["no_input"] is True
    assert receipt["no_model_promotion"] is True


def test_rename_and_append_preserve_labels_tracks_and_old_export(tmp_path: Path) -> None:
    store, frame_ids = _make_project(tmp_path)
    annotation = store.add_annotation(frame_id=frame_ids[0], class_id=0, bbox=BoundingBox(10, 5, 20, 10))
    store.add_track(class_id=0, annotation_ids=[annotation.annotation_id], track_id="track.demo")
    before = store.load()
    old_export = tmp_path / "old_export"
    store.export_yolo_detect(old_export)
    original_files = {path: path.read_bytes() for path in old_export.rglob("*") if path.is_file()}
    identity = {"expected_revision": before.revision, "expected_project_hash": before.project_hash}

    updated = store.update_classes(renames={0: "opponent"}, appended_names=["door"], **identity)
    reopened = AnnotationProjectStore(store.root).load()
    assert updated == reopened
    assert reopened.revision == before.revision + 1 and reopened.project_hash != before.project_hash
    assert [(item.class_id, item.name) for item in reopened.classes] == [(0, "opponent"), (1, "loot"), (2, "door")]
    assert reopened.annotations == before.annotations and reopened.tracks == before.tracks
    assert reopened.frames == before.frames
    assert reopened.class_ids_by_name() == {"opponent": 0, "enemy": 0, "loot": 1, "door": 2}

    new_export = tmp_path / "new_export"
    store.export_yolo_detect(new_export)
    assert '0: "opponent"' in (new_export / "data.yaml").read_text(encoding="utf-8")
    assert '2: "door"' in (new_export / "data.yaml").read_text(encoding="utf-8")
    assert '0: "enemy"' in original_files[old_export / "data.yaml"].decode()
    for path, original in original_files.items():
        assert path.read_bytes() == original
        if path.suffix == ".txt":
            assert (new_export / path.relative_to(old_export)).read_bytes() == original

    with pytest.raises(TrainingDatasetProjectError, match="REVISION_CONFLICT"):
        store.update_classes(renames={0: "other"}, appended_names=[], **identity)
    with pytest.raises(TrainingDatasetProjectError, match="PROJECT_CHANGED"):
        store.update_classes(renames={0: "other"}, appended_names=[],
                             expected_revision=reopened.revision, expected_project_hash=before.project_hash)
    with pytest.raises(TrainingDatasetProjectError, match="NAME_RESERVED"):
        store.update_classes(renames={1: "enemy"}, appended_names=[],
                             expected_revision=reopened.revision, expected_project_hash=reopened.project_hash)
    assert store.load() == reopened


def test_bbox_out_of_bounds_fails_closed_without_advancing_revision(tmp_path: Path) -> None:
    store, frame_ids = _make_project(tmp_path, image_count=1)
    before = store.load()
    with pytest.raises(TrainingDatasetProjectError, match="ANNOTATION_BBOX_OUT_OF_BOUNDS"):
        store.add_annotation(
            frame_id=frame_ids[0],
            class_id=0,
            bbox={"x": 95, "y": 10, "width": 10, "height": 10},
            expected_revision=before.revision,
        )
    after = store.load()
    assert after.revision == before.revision
    assert after.annotations == ()


def test_missing_or_tampered_frame_fails_closed(tmp_path: Path) -> None:
    store, _frame_ids = _make_project(tmp_path, image_count=1)
    project = store.load()
    frame_path = store.root / project.frames[0].relative_path
    frame_path.write_bytes(frame_path.read_bytes() + b"tamper")
    with pytest.raises(TrainingDatasetProjectError, match="FRAME_FILE_HASH_MISMATCH"):
        store.load()


def test_expected_revision_is_compare_and_swap_guard(tmp_path: Path) -> None:
    store, frame_ids = _make_project(tmp_path, image_count=1)
    current = store.load()
    store.add_annotation(
        frame_id=frame_ids[0],
        class_id=0,
        bbox={"x": 1, "y": 1, "width": 5, "height": 5},
        expected_revision=current.revision,
    )
    with pytest.raises(TrainingDatasetProjectError, match="ANNOTATION_PROJECT_REVISION_CONFLICT"):
        store.add_hard_sample(
            frame_id=frame_ids[0],
            reason="low_confidence",
            expected_revision=current.revision,
        )


def test_duplicate_image_import_is_idempotent_and_does_not_advance_revision(tmp_path: Path) -> None:
    store, frame_ids = _make_project(tmp_path, image_count=1)
    project = store.load()
    source = tmp_path / "source"
    result = store.import_image_folder(source, expected_revision=project.revision)
    assert result.imported == ()
    assert len(result.existing) == 1
    assert result.existing[0].frame_id == frame_ids[0]
    assert result.project.revision == project.revision


def test_data_only_module_has_no_runtime_or_input_authority() -> None:
    facts = project_authority_facts()
    assert facts == {
        "data_only": True,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "capture_session_authority": False,
        "model_promotion_authority": False,
    }
    source_path = Path(__file__).parents[1] / "automation_studio" / "training_dataset_project.py"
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
        "automation_studio.input",
        "automation_studio.capture_backend",
        "automation_studio.canonical_application_run_service",
        "automation_studio.resident_application_host",
    )
    assert not any(name.startswith(forbidden_prefixes) for name in imported)


def test_project_hash_corruption_fails_closed(tmp_path: Path) -> None:
    store, _frame_ids = _make_project(tmp_path, image_count=1)
    payload = json.loads(store.path.read_text(encoding="utf-8"))
    payload["display_name"] = "corrupted without hash update"
    store.path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    with pytest.raises(TrainingDatasetProjectError, match="ANNOTATION_PROJECT_HASH_MISMATCH"):
        store.load(verify_frame_files=False)
