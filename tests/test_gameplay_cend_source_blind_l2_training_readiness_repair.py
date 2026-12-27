from __future__ import annotations

import inspect
import io
import json
from pathlib import Path

from PIL import Image
import pytest

from automation_studio import training_runner as training_runner_module
from automation_studio.training_dataset_project import AnnotationProjectStore
from automation_studio.training_models_product_surface import open_training_models_control_center
from automation_studio.training_runner import (
    TrainingDatasetSnapshotBuilder,
    TrainingRunnerError,
    load_training_snapshot,
)


def _png(rgb: tuple[int, int, int]) -> bytes:
    image = Image.new("RGB", (120, 80), rgb)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _positive_project(root: Path, *, frame_count: int) -> AnnotationProjectStore:
    store = AnnotationProjectStore(root)
    store.create(project_id="source-blind.training", display_name="Source Blind Training", classes=["target"])
    revision = 0
    for index in range(frame_count):
        imported = store.import_detached_frame(
            _png((20 + index * 30, 40 + index * 20, 60 + index * 10)),
            suffix=".png",
            expected_revision=revision,
        )
        revision += 1
        store.add_annotation(
            frame_id=imported.frame.frame_id,
            class_id=0,
            bbox={"x": 10, "y": 10, "width": 30, "height": 25},
            expected_revision=revision,
        )
        revision += 1
    return store


def test_three_frame_all_train_hashes_are_rebalanced_to_one_validation_group(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_root = tmp_path / "project"
    _positive_project(project_root, frame_count=3)
    monkeypatch.setattr(
        training_runner_module,
        "resolve_frame_splits",
        lambda _project, frames, **_kw: (
            {frame.frame_id: "train" for frame in frames},
            {frame.frame_id: frame.content_sha256 for frame in frames},
        ),
    )

    snapshot = TrainingDatasetSnapshotBuilder(project_root).build(tmp_path / "snapshot")

    assert snapshot.split_counts == {"train": 2, "val": 1, "test": 0}
    assert len(list((snapshot.root / "images" / "train").glob("*"))) == 2
    assert len(list((snapshot.root / "images" / "val").glob("*"))) == 1
    assert load_training_snapshot(snapshot.root).split_counts["val"] == 1


def test_snapshot_fails_early_when_no_leakage_safe_validation_group_exists(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_root = tmp_path / "project"
    _positive_project(project_root, frame_count=1)
    monkeypatch.setattr(
        training_runner_module,
        "resolve_frame_splits",
        lambda _project, frames, **_kw: (
            {frame.frame_id: "train" for frame in frames},
            {frame.frame_id: frame.content_sha256 for frame in frames},
        ),
    )

    with pytest.raises(TrainingRunnerError) as error:
        TrainingDatasetSnapshotBuilder(project_root).build(tmp_path / "snapshot")

    assert error.value.code == "TRAINING_SNAPSHOT_VALIDATION_SPLIT_UNAVAILABLE"


def test_old_zero_validation_snapshot_is_rejected_before_training_worker_launch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_root = tmp_path / "project"
    _positive_project(project_root, frame_count=3)
    monkeypatch.setattr(
        training_runner_module,
        "resolve_frame_splits",
        lambda _project, frames, **_kw: (
            {frame.frame_id: "train" for frame in frames},
            {frame.frame_id: frame.content_sha256 for frame in frames},
        ),
    )
    snapshot = TrainingDatasetSnapshotBuilder(project_root).build(tmp_path / "snapshot")

    manifest_path = snapshot.root / "training_dataset_snapshot.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["split_counts"] = {"train": 3, "val": 0, "test": 0}
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(TrainingRunnerError) as error:
        load_training_snapshot(snapshot.root)

    assert error.value.code == "TRAINING_SNAPSHOT_VALIDATION_SPLIT_EMPTY"


def test_training_surface_explains_annotation_readiness_before_snapshot_freeze() -> None:
    source = inspect.getsource(open_training_models_control_center)
    assert "len(project.annotations)" in source
    assert "当前暂无标注，请打开回放复查工作台完成标注" in source
