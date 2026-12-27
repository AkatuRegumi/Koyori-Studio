from dataclasses import replace
from hashlib import sha256
from io import BytesIO
import json

from PIL import Image
import pytest

from automation_studio.training_dataset_project import (
    SOURCE_PARTITION_KEY,
    AnnotationProjectStore,
    BoundingBox,
    DetachedFrameSequenceSpec,
    GeneratedAnnotationSpec,
    GeneratedFrameSpec,
    SplitConfig,
    TrainingDatasetProjectError,
    resolve_frame_splits,
)
from automation_studio.training_runner import TrainingDatasetSnapshotBuilder, TrainingRunnerError, verify_training_snapshot
from tests.test_layer5a_training_dataset_project_foundation import _make_project, _png


def _canonical_hash(value):
    data = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return "sha256:" + sha256(data.encode()).hexdigest()


def _legacy_split(config, frame_id):
    digest = sha256(f"{config['seed']}\0{frame_id}".encode()).digest()
    score = int.from_bytes(digest[:8], "big") / (1 << 64)
    return "train" if score < config["train"] else "val" if score < config["train"] + config["val"] else "test"


def _image_partitions(output):
    images = list((output / "images").glob("*/*"))
    result = {image.stem: image.parent.name for image in images}
    assert len(result) == len(images)
    return result


def _bytes(image):
    with BytesIO() as output:
        image.save(output, format="PNG")
        return output.getvalue()


def test_legacy_split_export_and_hashes_match_pre_grouping_bytes(tmp_path):
    store, frame_ids = _make_project(tmp_path)
    store.add_annotation(frame_id=frame_ids[0], class_id=0, bbox=BoundingBox(2, 3, 10, 12),
                         review_status="confirmed")
    source_bytes = store.path.read_bytes()
    stored = json.loads(source_bytes)
    config = {"seed": "fixed-seed", "train": .6, "val": .2, "test": .2}
    assert stored["split"] == config
    implicit = SplitConfig.from_dict(config)
    explicit = SplitConfig.from_dict({**config, "group_by": "frame"})
    assert implicit == explicit and explicit.to_dict() == config
    expected = {frame_id: _legacy_split(config, frame_id) for frame_id in frame_ids}
    assert {frame_id: explicit.split_for(frame_id) for frame_id in frame_ids} == expected
    assert explicit.split_for("a", group_key="recording:y") == _legacy_split(config, "recording:y")
    assert explicit.split_for("a", group_key="") == _legacy_split(config, "a")

    project = store.load()
    expected_hash = _canonical_hash({key: value for key, value in stored.items() if key != "project_hash"})
    assert project.project_hash == stored["project_hash"] == expected_hash
    no_change = store.set_split(explicit, expected_revision=project.revision, expected_project_hash=expected_hash)
    assert no_change.project_hash == expected_hash and store.path.read_bytes() == source_bytes
    expected_dataset = {
        "project_id": stored["project_id"], "project_revision": stored["revision"], "project_hash": expected_hash,
        "format": "yolo_detect", "class_map": stored["classes"], "split": config,
        "frames": [{"frame_id": row["frame_id"], "content_sha256": row["content_sha256"],
                    "split": expected[row["frame_id"]]} for row in stored["frames"]],
        "annotations": stored["annotations"],
    }
    output = tmp_path / "legacy"
    receipt = store.export_yolo_detect(output)
    assert receipt.dataset_hash == _canonical_hash(expected_dataset)
    assert "single_recording_group_warning" not in receipt.to_dict()
    assert _image_partitions(output) == expected
    for invalid in ("sequence", None, True, ["recording"]):
        with pytest.raises(TrainingDatasetProjectError, match="DATASET_SPLIT_GROUP_BY_INVALID"):
            SplitConfig.from_dict({**config, "group_by": invalid})


def _recording(store, directory, sequence, colors, *, reviewed=None):
    specs = []
    for index, color in enumerate(colors):
        source = directory / f"frame_{index}.png"
        _png(source, 48, 32, color)
        extras = {"capture_sequence": {"sequence_id": sequence, "sequence_index": index}}
        if reviewed is not None and index == 0:
            extras["reviewed_video_source"] = reviewed
        specs.append(DetachedFrameSequenceSpec(source_path=source, source_kind="resident_authoritative_visual",
                                               source_name=source.name, extras=extras))
    return store.import_detached_frame_sequence(specs).frames


def _composite(store, parent, color):
    with Image.open(store.root / parent.relative_path) as source:
        composed = source.convert("RGB")
    composed.paste(color, (1, 1, 10, 10))
    sample = GeneratedFrameSpec(
        payload=_bytes(composed), suffix=".png", source_kind="synthetic_composite",
        extras={"synthetic_recipe": {"background_frame_id": parent.frame_id}},
        annotations=(GeneratedAnnotationSpec(0, BoundingBox(1, 1, 9, 9), review_status="confirmed"),),
    )
    project = store.load()
    return store.commit_generated_frames((sample,), expected_revision=project.revision,
                                        expected_project_hash=project.project_hash).frames[0]


def test_recording_split_is_shared_by_export_snapshot_and_nested_backgrounds(tmp_path):
    store = AnnotationProjectStore(tmp_path / "project")
    store.create(project_id="ki03", display_name="Capture split", classes=["target"])
    media = "sha256:" + "a" * 64
    first = _recording(store, tmp_path / "sequence_a", "sequence.a",
                       [(14, 20, 30), (16, 20, 30), (18, 20, 30)])
    second = _recording(store, tmp_path / "sequence_b", "sequence.b",
                        [(32, 20, 30), (34, 20, 30), (36, 20, 30)],
                        reviewed={"sequence_id": "sequence.b", "video_sha256": media})
    extracted = store.import_detached_frame(_bytes(Image.new("RGB", (48, 32), (45, 20, 30))), suffix=".png",
        source_kind="human_reviewed_video_frame", extras={"reviewed_video_source": {"video_sha256": media}}).frame
    independent = store.import_detached_frame(_bytes(Image.new("RGB", (48, 32), (60, 20, 30))), suffix=".png").frame
    composite_a = _composite(store, first[1], (255, 80, 40))
    nested_a = _composite(store, composite_a, (80, 255, 40))
    composite_b = _composite(store, second[2], (80, 40, 255))
    for frame in (*first, *second, extracted, independent):
        store.add_annotation(frame_id=frame.frame_id, class_id=0, bbox=BoundingBox(11, 1, 10, 10),
                             review_status="confirmed")

    # Select a fixture seed that places the three independent sources in different splits.
    a_key, b_key = "recording:sequence.a", f"video:{media}"
    config = SplitConfig(train=.34, val=.33, test=.33, group_by="recording")
    for index in range(1000):
        config = replace(config, seed=f"ki03-{index}")
        if [config.split_for(key) for key in (a_key, b_key, independent.frame_id)] == ["train", "val", "test"]:
            break
    else:
        pytest.fail("fixture requires one independent source in each partition")
    before = store.load()
    old_export = store.export_yolo_detect(tmp_path / "old_export")
    current = store.set_split(config, expected_revision=before.revision, expected_project_hash=before.project_hash)
    assert current.project_hash != before.project_hash and current.revision == before.revision + 1
    assert store.load().split.to_dict()["group_by"] == "recording"
    with pytest.raises(TrainingDatasetProjectError, match="REVISION_CONFLICT"):
        store.set_split(config, expected_revision=before.revision, expected_project_hash=before.project_hash)

    expected = {**dict.fromkeys([f.frame_id for f in (*first, composite_a, nested_a)], "train"),
                **dict.fromkeys([f.frame_id for f in (*second, extracted, composite_b)], "val"),
                independent.frame_id: "test"}
    export = tmp_path / "export"
    one = store.export_yolo_detect(export)
    two = store.export_yolo_detect(tmp_path / "again")
    assert one.dataset_hash == two.dataset_hash != old_export.dataset_hash
    assert _image_partitions(export) == _image_partitions(tmp_path / "again") == expected
    version = json.loads((export / "dataset_version.json").read_text(encoding="utf-8"))
    assert version["split"] == config.to_dict()
    snapshot = TrainingDatasetSnapshotBuilder(store.root).build(tmp_path / "snapshot")
    verify_training_snapshot(snapshot)
    assert _image_partitions(snapshot.root) == expected

    no_val = replace(config, train=.999, val=.001, test=0)
    assert all(no_val.split_for(key) == "train" for key in (a_key, b_key, independent.frame_id))
    store.set_split(no_val, expected_revision=current.revision, expected_project_hash=current.project_hash)
    with pytest.raises(TrainingRunnerError, match="VALIDATION_SPLIT_UNAVAILABLE"):
        TrainingDatasetSnapshotBuilder(store.root).build(tmp_path / "no_validation")


def test_explicit_source_plan_wins_over_recording_hash(tmp_path):
    train_media, val_media = ("sha256:" + char * 64 for char in ("b", "c"))
    base = SplitConfig(group_by="recording")
    assert base.split_for(f"video:{val_media}") != "val"
    config = replace(base, extras={SOURCE_PARTITION_KEY: {"schema": "dataset_source_partition_plan_v1",
                                                        "sources": {train_media: "train", val_media: "val"}}})
    store = AnnotationProjectStore(tmp_path / "project")
    store.create(project_id="ki03_source", display_name="Explicit holdout", classes=["target"], split=config)
    expected = {}
    for index, (media, part) in enumerate(((train_media, "train"), (val_media, "val"))):
        frame = store.import_detached_frame(_bytes(Image.new("RGB", (48, 32), (index, 0, 0))), suffix=".png",
            source_kind="human_reviewed_video_frame",
            extras={"reviewed_video_source": {"video_sha256": media, "full_scene_reviewed": True}}).frame
        store.add_annotation(frame_id=frame.frame_id, class_id=0, bbox=BoundingBox(11, 1, 10, 10),
                             review_status="confirmed")
        expected[frame.frame_id] = part
    output = tmp_path / "export"
    store.export_yolo_detect(output)
    assert _image_partitions(output) == expected
    snapshot = TrainingDatasetSnapshotBuilder(store.root).build(tmp_path / "snapshot")
    assert _image_partitions(snapshot.root) == expected


def test_flat_recording_metadata_groups_adjacent_frames_and_falls_back_to_frame_id(tmp_path):
    store = AnnotationProjectStore(tmp_path / "project")
    store.create(project_id="wave10_flat_sources", display_name="Flat recording metadata", classes=["target"])
    grouped = {}
    for i, key in enumerate(("recording_id", "sequence_id", "session_id"), start=1):
        group = f"capture.{i}"
        grouped[f"recording:{group}"] = [
            store.import_detached_frame(
                _bytes(Image.new("RGB", (48, 32), (i, offset, 0))),
                suffix=".png", extras={key: group},
            ).frame.frame_id
            for offset in range(5)
        ]
    still = store.import_detached_frame(_bytes(Image.new("RGB", (48, 32), (0, 0, 0))), suffix=".png").frame
    config = SplitConfig(train=.34, val=.33, test=.33, group_by="recording")
    for index in range(1000):
        config = replace(config, seed=f"wave10-{index}")
        if len({config.split_for(key) for key in grouped}) == 3:
            break
    else:
        pytest.fail("fixture requires recordings in each of the three splits")
    project = store.load()
    store.set_split(config, expected_revision=project.revision, expected_project_hash=project.project_hash)
    expected = {frame_id: config.split_for(group) for group, frames in grouped.items() for frame_id in frames}
    expected[still.frame_id] = config.split_for(still.frame_id)
    for name in ("first_export", "second_export"):
        output = tmp_path / name
        receipt = store.export_yolo_detect(output)
        assert not receipt.single_recording_group_warning
        assert _image_partitions(output) == expected
    assert resolve_frame_splits(store.load())[1][still.frame_id] == still.frame_id


def test_single_recording_export_warns_and_training_refuses_to_claim_validation(tmp_path):
    store = AnnotationProjectStore(tmp_path / "project")
    config = SplitConfig(group_by="recording")
    store.create(project_id="wave10_one_source", display_name="Single capture", classes=["target"], split=config)
    frames = _recording(store, tmp_path / "sequence", "sequence.single", [(i, 20, 30) for i in range(8)])
    for frame in frames:
        store.add_annotation(frame_id=frame.frame_id, class_id=0, bbox=BoundingBox(11, 1, 10, 10),
                             review_status="confirmed")
    prior_project = store.path.read_bytes()
    output = tmp_path / "export"
    receipt = store.export_yolo_detect(output)
    assert receipt.single_recording_group_warning is True
    assert json.loads((output / "export_receipt.json").read_text(encoding="utf-8"))["single_recording_group_warning"] is True
    assert _image_partitions(output) == dict.fromkeys([f.frame_id for f in frames], config.split_for("recording:sequence.single"))
    snapshot_path = tmp_path / "snapshot"
    with pytest.raises(TrainingRunnerError, match="VALIDATION_SPLIT_UNAVAILABLE.*single_recording_group_warning"):
        TrainingDatasetSnapshotBuilder(store.root).build(snapshot_path)
    assert not snapshot_path.exists()
    assert store.path.read_bytes() == prior_project


@pytest.mark.parametrize("conflict", ["two_sequences", "two_media_hashes"])
def test_conflicting_recording_membership_prevents_export(tmp_path, conflict):
    store = AnnotationProjectStore(tmp_path / "project")
    store.create(project_id="ki03_conflict", display_name="Conflicting origin", classes=["target"],
                 split=SplitConfig(group_by="recording"))
    _recording(store, tmp_path / "first", "sequence.a", [(220, 21, 32)],
               reviewed={"sequence_id": "sequence.a", "video_sha256": "sha256:" + "a" * 64})
    other_id = "sequence.b" if conflict == "two_sequences" else "sequence.a"
    frame, = _recording(store, tmp_path / "second", "sequence.a", [(224, 21, 32)],
                        reviewed={"sequence_id": other_id, "video_sha256": "sha256:" + "b" * 64})
    output = tmp_path / "export"
    project = store.load()
    with pytest.raises(TrainingDatasetProjectError, match=f"DATASET_RECORDING_SPLIT_CONFLICT: {frame.frame_id}"):
        resolve_frame_splits(project)
    with pytest.raises(TrainingDatasetProjectError, match="DATASET_RECORDING_SPLIT_CONFLICT"):
        store.export_yolo_detect(output)
    assert not output.exists()


def test_duplicate_pixels_cannot_cross_recording_partitions(tmp_path):
    config = SplitConfig(seed="fixed-seed", train=.5, val=.5, test=0.0, group_by="recording")
    sequences = {config.split_for(f"recording:sequence.{i}"): f"sequence.{i}" for i in range(12)}
    store = AnnotationProjectStore(tmp_path / "project")
    store.create(project_id="ki03_duplicate", display_name="Duplicate pixels", classes=["target"], split=config)
    for part in ("train", "val"):
        _recording(store, tmp_path / part, sequences[part], [(110, 112, 114)])
    with pytest.raises(TrainingDatasetProjectError, match="DATASET_RECORDING_SPLIT_CONTENT_OVERLAP"):
        store.export_yolo_detect(tmp_path / "export")
    assert not (tmp_path / "export").exists()
