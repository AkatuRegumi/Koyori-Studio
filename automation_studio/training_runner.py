from __future__ import annotations

"""Layer 5H training dataset snapshot + bounded local training runner.

This module is a training sidecar. It never owns RuntimePlan, the product Runner,
real input, capture sessions, runtime model approval, or automatic model promotion.
"""

from dataclasses import dataclass, field
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from typing import Any, Callable, Mapping, Protocol, Sequence
import uuid

from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Resource
from automation_studio.blueprint_v2.serializer import save_blueprint_v2
from automation_studio.process_containment import hidden_worker_creationflags
from automation_studio.training_dataset_project import (
    AnnotationProjectStore,
    AnnotationRecord,
    FrameRecord,
    TrainingDatasetProjectError,
    has_single_recording_group,
    resolve_frame_splits,
)

TRAINING_DATASET_SNAPSHOT_SCHEMA = "training_dataset_snapshot_v0_1"
TRAINING_JOB_SCHEMA = "training_job_v0_1"
TRAINING_BACKEND_RESULT_SCHEMA = "training_backend_result_v0_1"
TRAINING_RUNNER_CONTRACT = (
    "immutable_leakage_safe_reviewed_dataset_snapshot_bounded_local_training_sidecar_"
    "draft_model_resource_candidate_no_runner_no_runtimeplan_no_input_no_capture_no_auto_promotion_v0_1"
)
ULTRALYTICS_BACKEND_ID = "ultralytics_yolo_local_v0_1"
DEFAULT_TRAINING_MODEL_ROLE = "global_perception"


class TrainingRunnerError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_bytes(payload: bytes) -> str:
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _sha256_value(value: Any) -> str:
    return _sha256_bytes(_canonical_json(value).encode("utf-8"))


def _required_text(value: Any, code: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise TrainingRunnerError(code)
    return text


def _normalize_training_model_role(value: Any) -> str:
    return _required_text(value, "TRAINING_MODEL_ROLE_REQUIRED")


def _normalize_training_scope(
    value: Mapping[str, Any] | None,
    *,
    project_id: str,
) -> dict[str, Any]:
    if value is None:
        result: dict[str, Any] = {}
    elif not isinstance(value, Mapping):
        raise TrainingRunnerError("TRAINING_MODEL_SCOPE_INVALID", "scope must be an object")
    else:
        result = {}
        for raw_key, raw_value in value.items():
            key = str(raw_key or "").strip()
            if not key:
                raise TrainingRunnerError("TRAINING_MODEL_SCOPE_INVALID", "scope keys must be non-empty")
            if isinstance(raw_value, (Mapping, list, tuple, set)):
                raise TrainingRunnerError(
                    "TRAINING_MODEL_SCOPE_INVALID",
                    f"scope value for {key!r} must be a scalar",
                )
            if raw_value is None:
                raise TrainingRunnerError(
                    "TRAINING_MODEL_SCOPE_INVALID",
                    f"scope value for {key!r} must not be null",
                )
            result[key] = raw_value
    default_project = str(project_id or "").strip()
    if default_project and "project_id" not in result:
        result["project_id"] = default_project
    return result


@dataclass(frozen=True, slots=True)
class TrainingDatasetPolicy:
    require_confirmed_annotations: bool = True
    forbid_unresolved_hard_samples: bool = True
    require_train_annotation_per_class: bool = True
    include_empty_negative_frames: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "require_confirmed_annotations": self.require_confirmed_annotations,
            "forbid_unresolved_hard_samples": self.forbid_unresolved_hard_samples,
            "require_train_annotation_per_class": self.require_train_annotation_per_class,
            "include_empty_negative_frames": self.include_empty_negative_frames,
        }


@dataclass(frozen=True, slots=True)
class TrainingDatasetSnapshot:
    snapshot_id: str
    snapshot_hash: str
    root: Path
    project_id: str
    project_revision: int
    project_hash: str
    frame_count: int
    annotation_count: int
    split_counts: dict[str, int]
    class_counts: dict[int, int]
    source_counts: dict[str, int]
    excluded_annotation_count: int
    exact_duplicate_group_count: int
    policy: TrainingDatasetPolicy
    class_names: tuple[str, ...] = ()

    @property
    def data_yaml(self) -> Path:
        return self.root / "data.yaml"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": TRAINING_DATASET_SNAPSHOT_SCHEMA,
            "contract": TRAINING_RUNNER_CONTRACT,
            "snapshot_id": self.snapshot_id,
            "snapshot_hash": self.snapshot_hash,
            "project_id": self.project_id,
            "project_revision": self.project_revision,
            "project_hash": self.project_hash,
            "frame_count": self.frame_count,
            "annotation_count": self.annotation_count,
            "split_counts": dict(self.split_counts),
            "class_counts": {str(k): v for k, v in sorted(self.class_counts.items())},
            "source_counts": dict(sorted(self.source_counts.items())),
            "excluded_annotation_count": self.excluded_annotation_count,
            "exact_duplicate_group_count": self.exact_duplicate_group_count,
            "policy": self.policy.to_dict(),
            "class_names": list(self.class_names),
            "data_yaml": "data.yaml",
        }


class TrainingDatasetSnapshotBuilder:
    def __init__(self, project_root: str | Path) -> None:
        self.project_root = Path(project_root).expanduser().resolve(strict=False)
        self.store = AnnotationProjectStore(self.project_root)

    def build(
        self,
        output_dir: str | Path,
        *,
        policy: TrainingDatasetPolicy | None = None,
    ) -> TrainingDatasetSnapshot:
        active_policy = policy or TrainingDatasetPolicy()
        project = self.store.load(verify_frame_files=True)
        output = Path(output_dir).expanduser().resolve(strict=False)
        if output.exists():
            raise TrainingRunnerError("TRAINING_SNAPSHOT_OUTPUT_EXISTS", str(output))

        unresolved = [
            item for item in project.hard_samples if item.review_status in {"pending", "reviewed"}
        ]
        if active_policy.forbid_unresolved_hard_samples and unresolved:
            raise TrainingRunnerError(
                "TRAINING_SNAPSHOT_UNRESOLVED_HARD_SAMPLES",
                ",".join(item.hard_sample_id for item in unresolved[:8]),
            )

        annotations_by_frame: dict[str, list[AnnotationRecord]] = {}
        excluded_annotation_count = 0
        class_counts: dict[int, int] = {item.class_id: 0 for item in project.classes}
        source_counts: dict[str, int] = {}
        for annotation in project.annotations:
            if annotation.review_status == "rejected":
                excluded_annotation_count += 1
                continue
            if active_policy.require_confirmed_annotations and annotation.review_status != "confirmed":
                raise TrainingRunnerError(
                    "TRAINING_SNAPSHOT_UNCONFIRMED_ANNOTATION",
                    f"annotation_id={annotation.annotation_id}; review_status={annotation.review_status}",
                )
            annotations_by_frame.setdefault(annotation.frame_id, []).append(annotation)
            class_counts[annotation.class_id] = class_counts.get(annotation.class_id, 0) + 1
            source_counts[annotation.source] = source_counts.get(annotation.source, 0) + 1

        frame_by_id = {item.frame_id: item for item in project.frames}
        selected_frames: list[FrameRecord] = []
        for frame in project.frames:
            if annotations_by_frame.get(frame.frame_id) or active_policy.include_empty_negative_frames:
                selected_frames.append(frame)
        if not selected_frames:
            raise TrainingRunnerError("TRAINING_SNAPSHOT_EMPTY")
        if not any(annotations_by_frame.get(item.frame_id) for item in selected_frames):
            raise TrainingRunnerError("TRAINING_SNAPSHOT_NO_POSITIVE_ANNOTATIONS")

        content_counts: dict[str, int] = {}
        for frame in selected_frames:
            content_counts[frame.content_sha256] = content_counts.get(frame.content_sha256, 0) + 1
        duplicate_groups = sum(1 for count in content_counts.values() if count > 1)
        split_by_frame, group_by_frame = resolve_frame_splits(project, selected_frames, legacy_content_groups=True)
        source_partitioned = group_by_frame is None
        if has_single_recording_group(project, split_by_frame, group_by_frame):
            raise TrainingRunnerError(
                "TRAINING_SNAPSHOT_SOURCE_VALIDATION_REQUIRED" if source_partitioned
                else "TRAINING_SNAPSHOT_VALIDATION_SPLIT_UNAVAILABLE",
                "single_recording_group_warning · 当前样本全部来自同一录制段，无法独立划分训练集与验证集。"
                "请添加另一独立录制段。",
            )
        if source_partitioned:
            if not any(split_by_frame[f.frame_id] == "val" and annotations_by_frame.get(f.frame_id) for f in selected_frames):
                raise TrainingRunnerError("TRAINING_SNAPSHOT_SOURCE_VALIDATION_REQUIRED",
                    "需要来自另一独立录像的已审核真实正例；不会把同一来源帧自动移到验证集")

        # Ultralytics training consumes a real validation split. Percentage/hash
        # assignment alone can legitimately produce zero validation images for a
        # small dataset (for example 3 distinct frames can all hash to train).
        # Repair that at the immutable snapshot boundary, while preserving the
        # anti-leakage rule: an entire original and its derivatives move together.
        if project.split.val <= 0:
            raise TrainingRunnerError(
                "TRAINING_SNAPSHOT_VALIDATION_SPLIT_DISABLED",
                "training snapshots require a positive validation ratio",
            )
        if group_by_frame is not None and "val" not in split_by_frame.values():
            if project.split.group_by == "recording":
                raise TrainingRunnerError("TRAINING_SNAPSHOT_VALIDATION_SPLIT_UNAVAILABLE",
                    "recording split has no validation group; adjust the split configuration or add recordings")
            split_by_group = {group: split_by_frame[frame_id] for frame_id, group in group_by_frame.items()}
            group_frame_ids: dict[str, list[str]] = {}
            for frame_id, group in group_by_frame.items():
                group_frame_ids.setdefault(group, []).append(frame_id)

            train_annotation_counts = {item.class_id: 0 for item in project.classes}
            for frame_id, annotations in annotations_by_frame.items():
                if split_by_frame.get(frame_id) != "train":
                    continue
                for annotation in annotations:
                    train_annotation_counts[annotation.class_id] += 1

            val_center = project.split.train + project.split.val / 2.0
            candidates = sorted(
                group_frame_ids,
                key=lambda content_sha256: (
                    0 if split_by_group[content_sha256] == "test" else 1,
                    abs(project.split.split_score(content_sha256) - val_center),
                    content_sha256,
                ),
            )
            selected_validation_content = ""
            for content_sha256 in candidates:
                current_split = split_by_group[content_sha256]
                if current_split == "train":
                    removed_counts: dict[int, int] = {}
                    for frame_id in group_frame_ids[content_sha256]:
                        for annotation in annotations_by_frame.get(frame_id, []):
                            removed_counts[annotation.class_id] = removed_counts.get(annotation.class_id, 0) + 1
                    if any(
                        train_annotation_counts.get(class_id, 0) - removed_count <= 0
                        for class_id, removed_count in removed_counts.items()
                    ):
                        continue
                selected_validation_content = content_sha256
                break

            if not selected_validation_content:
                raise TrainingRunnerError(
                    "TRAINING_SNAPSHOT_VALIDATION_SPLIT_UNAVAILABLE",
                    "need another distinct content group that can be held out without removing the last train annotation for a class",
                )
            split_by_group[selected_validation_content] = "val"
            split_by_frame = {frame_id: split_by_group[group] for frame_id, group in group_by_frame.items()}

        if active_policy.require_train_annotation_per_class:
            train_counts = {item.class_id: 0 for item in project.classes}
            for frame_id, annotations in annotations_by_frame.items():
                if split_by_frame.get(frame_id) != "train":
                    continue
                for annotation in annotations:
                    train_counts[annotation.class_id] += 1
            missing = [str(class_id) for class_id, count in sorted(train_counts.items()) if count == 0]
            if missing:
                raise TrainingRunnerError("TRAINING_SNAPSHOT_TRAIN_CLASS_COVERAGE_MISSING", ",".join(missing))

        snapshot_basis = {
            "project_id": project.project_id,
            "project_revision": project.revision,
            "project_hash": project.project_hash,
            "policy": active_policy.to_dict(),
            "classes": [item.to_dict() for item in project.classes],
            "frames": [
                {
                    "frame_id": frame.frame_id,
                    "content_sha256": frame.content_sha256,
                    "split": split_by_frame[frame.frame_id],
                }
                for frame in sorted(selected_frames, key=lambda item: item.frame_id)
            ],
            "annotations": [
                annotation.to_dict()
                for annotation in sorted(
                    (item for values in annotations_by_frame.values() for item in values),
                    key=lambda item: item.annotation_id,
                )
            ],
        }
        if source_partitioned:
            snapshot_basis['source_partition_plan'] = project.split.extras['source_partition_plan_v1']
            snapshot_basis['frame_sources'] = {f.frame_id:f.extras for f in selected_frames}
        snapshot_hash = _sha256_value(snapshot_basis)
        snapshot_id = "training_snapshot." + snapshot_hash.split(":", 1)[1][:32]
        staging = output.with_name(f".{output.name}.{uuid.uuid4().hex}.staging")
        split_counts = {"train": 0, "val": 0, "test": 0}
        try:
            for split in split_counts:
                (staging / "images" / split).mkdir(parents=True, exist_ok=True)
                (staging / "labels" / split).mkdir(parents=True, exist_ok=True)
            for frame in selected_frames:
                split = split_by_frame[frame.frame_id]
                split_counts[split] += 1
                source = self.project_root / frame.relative_path
                image_name = f"{frame.frame_id}{source.suffix.lower()}"
                shutil.copyfile(source, staging / "images" / split / image_name)
                lines: list[str] = []
                for annotation in sorted(annotations_by_frame.get(frame.frame_id, []), key=lambda item: item.annotation_id):
                    bbox = annotation.bbox
                    cx = (bbox.x + bbox.width / 2.0) / frame.width
                    cy = (bbox.y + bbox.height / 2.0) / frame.height
                    nw = bbox.width / frame.width
                    nh = bbox.height / frame.height
                    if any(not math.isfinite(value) or value < -1e-12 or value > 1.0 + 1e-12 for value in (cx, cy, nw, nh)):
                        raise TrainingRunnerError("TRAINING_SNAPSHOT_NORMALIZATION_INVALID", annotation.annotation_id)
                    lines.append(f"{annotation.class_id} {cx:.8f} {cy:.8f} {nw:.8f} {nh:.8f}")
                (staging / "labels" / split / f"{frame.frame_id}.txt").write_text(
                    "\n".join(lines) + ("\n" if lines else ""), encoding="utf-8", newline="\n"
                )
            yaml_lines = ["train: images/train", "val: images/val", "test: images/test", "names:"]
            for item in project.classes:
                yaml_lines.append(f"  {item.class_id}: {json.dumps(item.name, ensure_ascii=False)}")
            (staging / "data.yaml").write_text("\n".join(yaml_lines) + "\n", encoding="utf-8", newline="\n")

            snapshot = TrainingDatasetSnapshot(
                snapshot_id=snapshot_id,
                snapshot_hash=snapshot_hash,
                root=output,
                project_id=project.project_id,
                project_revision=project.revision,
                project_hash=project.project_hash,
                frame_count=len(selected_frames),
                annotation_count=sum(len(v) for v in annotations_by_frame.values()),
                split_counts=split_counts,
                class_counts=class_counts,
                source_counts=source_counts,
                excluded_annotation_count=excluded_annotation_count,
                exact_duplicate_group_count=duplicate_groups,
                policy=active_policy,
                class_names=tuple(item.name for item in project.classes),
            )
            manifest = snapshot.to_dict()
            if source_partitioned:
                manifest['source_partition_plan'] = snapshot_basis['source_partition_plan']
                manifest['frame_sources'] = snapshot_basis['frame_sources']
            manifest["file_hashes"] = {
                str(path.relative_to(staging)).replace("\\", "/"): _sha256_file(path)
                for path in sorted(staging.rglob("*")) if path.is_file()
            }
            (staging / "training_dataset_snapshot.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            output.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging, output)
            return snapshot
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise


def _class_names_from_snapshot_yaml(data_yaml: Path) -> tuple[str, ...]:
    """Read the bounded ``names:`` mapping emitted by our own snapshot builder.

    This is only a compatibility fallback for snapshots created before the
    manifest began carrying ``class_names`` directly.  It intentionally does
    not attempt to become a general YAML parser.
    """

    if not data_yaml.is_file():
        raise TrainingRunnerError("TRAINING_SNAPSHOT_DATA_YAML_MISSING", str(data_yaml))
    names: dict[int, str] = {}
    in_names = False
    for raw_line in data_yaml.read_text(encoding="utf-8").splitlines():
        line = raw_line.rstrip()
        if line == "names:":
            in_names = True
            continue
        if not in_names:
            continue
        if not line.startswith("  "):
            break
        body = line.strip()
        if ":" not in body:
            continue
        key_text, value_text = body.split(":", 1)
        try:
            class_id = int(key_text.strip())
            value = json.loads(value_text.strip())
        except Exception as exc:
            raise TrainingRunnerError("TRAINING_SNAPSHOT_CLASS_NAMES_INVALID", body) from exc
        if not isinstance(value, str) or not value:
            raise TrainingRunnerError("TRAINING_SNAPSHOT_CLASS_NAMES_INVALID", body)
        names[class_id] = value
    if not names or sorted(names) != list(range(len(names))):
        raise TrainingRunnerError("TRAINING_SNAPSHOT_CLASS_NAMES_INVALID")
    return tuple(names[index] for index in range(len(names)))


def load_training_snapshot(snapshot_root: str | Path) -> TrainingDatasetSnapshot:
    """Rehydrate one immutable TrainingDatasetSnapshot from its durable manifest.

    Product surfaces use this loader instead of reconstructing snapshot truth
    from an AnnotationProject that may have changed after the explicit freeze.
    """

    root = Path(snapshot_root).expanduser().resolve(strict=False)
    manifest_path = root / "training_dataset_snapshot.json"
    if not manifest_path.is_file():
        raise TrainingRunnerError("TRAINING_SNAPSHOT_MANIFEST_MISSING", str(manifest_path))
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TrainingRunnerError("TRAINING_SNAPSHOT_MANIFEST_INVALID", str(exc)) from exc
    if not isinstance(manifest, Mapping) or manifest.get("schema") != TRAINING_DATASET_SNAPSHOT_SCHEMA:
        raise TrainingRunnerError("TRAINING_SNAPSHOT_MANIFEST_SCHEMA_INVALID")
    policy_raw = manifest.get("policy", {})
    if not isinstance(policy_raw, Mapping):
        raise TrainingRunnerError("TRAINING_SNAPSHOT_POLICY_INVALID")
    policy = TrainingDatasetPolicy(
        require_confirmed_annotations=bool(policy_raw.get("require_confirmed_annotations", True)),
        forbid_unresolved_hard_samples=bool(policy_raw.get("forbid_unresolved_hard_samples", True)),
        require_train_annotation_per_class=bool(policy_raw.get("require_train_annotation_per_class", True)),
        include_empty_negative_frames=bool(policy_raw.get("include_empty_negative_frames", True)),
    )
    class_names_raw = manifest.get("class_names", ())
    if isinstance(class_names_raw, Sequence) and not isinstance(class_names_raw, (str, bytes)):
        class_names = tuple(str(item) for item in class_names_raw if str(item))
    else:
        class_names = ()
    if not class_names:
        class_names = _class_names_from_snapshot_yaml(root / str(manifest.get("data_yaml", "data.yaml") or "data.yaml"))
    split_raw = manifest.get("split_counts", {})
    class_counts_raw = manifest.get("class_counts", {})
    source_counts_raw = manifest.get("source_counts", {})
    if not isinstance(split_raw, Mapping) or not isinstance(class_counts_raw, Mapping) or not isinstance(source_counts_raw, Mapping):
        raise TrainingRunnerError("TRAINING_SNAPSHOT_MANIFEST_INVALID", "count maps")
    snapshot = TrainingDatasetSnapshot(
        snapshot_id=_required_text(manifest.get("snapshot_id"), "TRAINING_SNAPSHOT_ID_REQUIRED"),
        snapshot_hash=_required_text(manifest.get("snapshot_hash"), "TRAINING_SNAPSHOT_HASH_REQUIRED"),
        root=root,
        project_id=_required_text(manifest.get("project_id"), "TRAINING_SNAPSHOT_PROJECT_ID_REQUIRED"),
        project_revision=int(manifest.get("project_revision", 0) or 0),
        project_hash=_required_text(manifest.get("project_hash"), "TRAINING_SNAPSHOT_PROJECT_HASH_REQUIRED"),
        frame_count=int(manifest.get("frame_count", 0) or 0),
        annotation_count=int(manifest.get("annotation_count", 0) or 0),
        split_counts={str(k): int(v) for k, v in split_raw.items()},
        class_counts={int(k): int(v) for k, v in class_counts_raw.items()},
        source_counts={str(k): int(v) for k, v in source_counts_raw.items()},
        excluded_annotation_count=int(manifest.get("excluded_annotation_count", 0) or 0),
        exact_duplicate_group_count=int(manifest.get("exact_duplicate_group_count", 0) or 0),
        policy=policy,
        class_names=class_names,
    )
    if len(snapshot.class_names) != len(snapshot.class_counts):
        raise TrainingRunnerError(
            "TRAINING_SNAPSHOT_CLASS_NAMES_INVALID",
            f"class_names={len(snapshot.class_names)}; class_counts={len(snapshot.class_counts)}",
        )
    verify_training_snapshot(snapshot)
    return snapshot


def verify_training_snapshot(snapshot: TrainingDatasetSnapshot) -> None:
    manifest_path = snapshot.root / "training_dataset_snapshot.json"
    if not manifest_path.is_file():
        raise TrainingRunnerError("TRAINING_SNAPSHOT_MANIFEST_MISSING", str(manifest_path))
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TrainingRunnerError("TRAINING_SNAPSHOT_MANIFEST_INVALID", str(exc)) from exc
    if not isinstance(manifest, Mapping) or manifest.get("schema") != TRAINING_DATASET_SNAPSHOT_SCHEMA:
        raise TrainingRunnerError("TRAINING_SNAPSHOT_MANIFEST_SCHEMA_INVALID")
    if manifest.get("snapshot_id") != snapshot.snapshot_id or manifest.get("snapshot_hash") != snapshot.snapshot_hash:
        raise TrainingRunnerError("TRAINING_SNAPSHOT_IDENTITY_MISMATCH")
    if int(snapshot.split_counts.get("train", 0) or 0) <= 0:
        raise TrainingRunnerError("TRAINING_SNAPSHOT_TRAIN_SPLIT_EMPTY")
    if int(snapshot.split_counts.get("val", 0) or 0) <= 0:
        raise TrainingRunnerError(
            "TRAINING_SNAPSHOT_VALIDATION_SPLIT_EMPTY",
            "freeze a new snapshot with at least one leakage-safe validation content group",
        )
    hashes = manifest.get("file_hashes", {})
    if not isinstance(hashes, Mapping) or not hashes:
        raise TrainingRunnerError("TRAINING_SNAPSHOT_FILE_HASHES_MISSING")
    for relative, expected in hashes.items():
        rel = Path(str(relative))
        if rel.is_absolute() or ".." in rel.parts:
            raise TrainingRunnerError("TRAINING_SNAPSHOT_FILE_PATH_INVALID", str(relative))
        target = (snapshot.root / rel).resolve(strict=False)
        try:
            target.relative_to(snapshot.root)
        except ValueError as exc:
            raise TrainingRunnerError("TRAINING_SNAPSHOT_FILE_PATH_INVALID", str(relative)) from exc
        if not target.is_file():
            raise TrainingRunnerError("TRAINING_SNAPSHOT_FILE_MISSING", str(relative))
        actual = _sha256_file(target)
        if actual != str(expected):
            raise TrainingRunnerError(
                "TRAINING_SNAPSHOT_FILE_HASH_MISMATCH",
                f"file={relative}; expected={expected}; actual={actual}",
            )


@dataclass(frozen=True, slots=True)
class TrainingJobSpec:
    backend_id: str = ULTRALYTICS_BACKEND_ID
    base_model: str = "yolo26n.yaml"
    epochs: int = 20
    image_size: int = 640
    batch: int = 8
    device: str = "0"
    workers: int = 4
    amp: bool = False
    compile_model: bool = False
    pretrained: bool = False
    timeout_seconds: int = 6 * 60 * 60

    def validate(self) -> "TrainingJobSpec":
        if self.backend_id != ULTRALYTICS_BACKEND_ID:
            raise TrainingRunnerError("TRAINING_BACKEND_UNSUPPORTED", self.backend_id)
        if not (1 <= int(self.epochs) <= 10000):
            raise TrainingRunnerError("TRAINING_EPOCHS_INVALID")
        if not (64 <= int(self.image_size) <= 4096):
            raise TrainingRunnerError("TRAINING_IMAGE_SIZE_INVALID")
        if int(self.batch) == 0 or int(self.batch) < -1:
            raise TrainingRunnerError("TRAINING_BATCH_INVALID")
        if not (0 <= int(self.workers) <= 64):
            raise TrainingRunnerError("TRAINING_WORKERS_INVALID")
        if not (30 <= int(self.timeout_seconds) <= 7 * 24 * 60 * 60):
            raise TrainingRunnerError("TRAINING_TIMEOUT_INVALID")
        _required_text(self.base_model, "TRAINING_BASE_MODEL_REQUIRED")
        _required_text(self.device, "TRAINING_DEVICE_REQUIRED")
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend_id": self.backend_id,
            "base_model": self.base_model,
            "epochs": int(self.epochs),
            "image_size": int(self.image_size),
            "batch": int(self.batch),
            "device": self.device,
            "workers": int(self.workers),
            "amp": bool(self.amp),
            "compile_model": bool(self.compile_model),
            "pretrained": bool(self.pretrained),
            "timeout_seconds": int(self.timeout_seconds),
        }


@dataclass(frozen=True, slots=True)
class TrainingBackendResult:
    ok: bool
    best_model_path: Path
    last_model_path: Path | None = None
    metrics: dict[str, Any] = field(default_factory=dict)
    backend_metadata: dict[str, Any] = field(default_factory=dict)


class TrainingBackend(Protocol):
    def run(self, *, snapshot: TrainingDatasetSnapshot, spec: TrainingJobSpec, job_dir: Path) -> TrainingBackendResult: ...


class UltralyticsLocalTrainingBackend:
    """Exact local Python worker boundary. No shell and no implicit environment install."""

    def __init__(self, training_python: str | Path, *, project_root: str | Path | None = None) -> None:
        self.training_python = Path(training_python).expanduser().resolve(strict=False)
        self.project_root = Path(project_root or Path(__file__).resolve().parents[1]).resolve(strict=False)

    def run(self, *, snapshot: TrainingDatasetSnapshot, spec: TrainingJobSpec, job_dir: Path) -> TrainingBackendResult:
        spec.validate()
        if not self.training_python.is_file():
            raise TrainingRunnerError("TRAINING_PYTHON_NOT_FOUND", str(self.training_python))
        worker = self.project_root / "training_workers" / "ultralytics_yolo_train_worker.py"
        if not worker.is_file():
            raise TrainingRunnerError("TRAINING_WORKER_NOT_FOUND", str(worker))
        from automation_studio.device_health_admission import DeviceHealthAdmissionError, require_device_health_admission
        try:
            health_admission = require_device_health_admission(workload="training", device=spec.device)
        except DeviceHealthAdmissionError as exc:
            raise TrainingRunnerError(exc.code, str(exc)) from exc
        result_json_path = job_dir / "backend_worker_result.json"
        try:
            result_json_path.unlink(missing_ok=True)
        except OSError as exc:
            raise TrainingRunnerError("TRAINING_BACKEND_RESULT_RESET_FAILED", str(result_json_path)) from exc
        request = {
            "schema": "ultralytics_yolo_train_worker_request_v0_1",
            "result_json_path": str(result_json_path),
            "dataset_yaml": str(snapshot.data_yaml),
            "dataset_snapshot_id": snapshot.snapshot_id,
            "dataset_snapshot_hash": snapshot.snapshot_hash,
            "base_model": spec.base_model,
            "model_cache_dir": str((self.project_root / "runs" / "training_model_cache").resolve(strict=False)),
            "epochs": spec.epochs,
            "imgsz": spec.image_size,
            "batch": spec.batch,
            "device": spec.device,
            "workers": spec.workers,
            "amp": bool(spec.amp),
            "compile": bool(spec.compile_model),
            "pretrained": bool(spec.pretrained),
            "project": str(job_dir / "backend_output"),
            "name": "train",
        }
        # Keep the worker environment intentionally bounded, but preserve the Windows
        # processor identity variables that CPython uses as a fallback for
        # platform.machine(). Native dependencies such as Polars perform their own
        # CPU-feature safety checks from that value; stripping these variables can
        # make an x64 worker look architecture-less and fail before model training.
        env_names = {
            "PATH",
            "SYSTEMROOT",
            "WINDIR",
            "TEMP",
            "TMP",
            "USERPROFILE",
            "HOME",
            "CUDA_VISIBLE_DEVICES",
            "PROCESSOR_ARCHITECTURE",
            "PROCESSOR_ARCHITEW6432",
            "PROCESSOR_IDENTIFIER",
            "PROCESSOR_LEVEL",
            "PROCESSOR_REVISION",
            "NUMBER_OF_PROCESSORS",
        }
        env = {key: value for key in env_names if (value := os.environ.get(key)) is not None}
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        try:
            completed = subprocess.run(
                [str(self.training_python), str(worker)],
                input=json.dumps(request, ensure_ascii=False),
                text=True,
                # Match the worker's UTF-8 stdio independently of Windows ACP.
                # Escape stray native log bytes without masking a worker failure.
                encoding="utf-8",
                errors="backslashreplace",
                capture_output=True,
                timeout=spec.timeout_seconds,
                cwd=str(self.project_root),
                env=env,
                creationflags=hidden_worker_creationflags(),
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise TrainingRunnerError("TRAINING_BACKEND_TIMEOUT", str(spec.timeout_seconds)) from exc
        stdout_log = job_dir / "backend_worker_stdout.log"
        stderr_log = job_dir / "backend_worker_stderr.log"
        stdout_log.write_text(completed.stdout or "", encoding="utf-8")
        stderr_log.write_text(completed.stderr or "", encoding="utf-8")
        if completed.returncode != 0:
            diagnostic = completed.stderr or completed.stdout or f"exit={completed.returncode}"
            raise TrainingRunnerError(
                "TRAINING_BACKEND_FAILED",
                diagnostic[-16000:],
            )
        marker = "AUTOMATION_STUDIO_TRAINING_RESULT_JSON="
        stdout_text = completed.stdout or ""
        protocol_text = ""
        protocol_source = ""

        # Primary protocol: a dedicated atomically-written result file. This is
        # intentionally independent of stdout because Ultralytics/tqdm may replace
        # the Python-level stdout object during a successful real training run.
        if result_json_path.is_file():
            try:
                protocol_text = result_json_path.read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise TrainingRunnerError(
                    "TRAINING_BACKEND_PROTOCOL_INVALID",
                    f"result file unreadable: {result_json_path}: {exc}",
                ) from exc
            protocol_source = "result_file"
        else:
            # Backward-compatible diagnostic fallback for old/fake workers. The
            # current bundled worker is required to commit result_json_path.
            marker_index = stdout_text.rfind(marker)
            if marker_index >= 0:
                protocol_tail = stdout_text[marker_index + len(marker):]
                protocol_text = protocol_tail.splitlines()[0].strip() if protocol_tail else ""
                protocol_source = "stdout_marker"

        if not protocol_text:
            stdout_tail = stdout_text[-2000:].replace("\x00", "\\0")
            stderr_tail = (completed.stderr or "")[-2000:].replace("\x00", "\\0")
            raise TrainingRunnerError(
                "TRAINING_BACKEND_PROTOCOL_INVALID",
                "result file missing/empty and stdout marker missing/empty; "
                f"result_file={result_json_path}; stdout_log={stdout_log}; stderr_log={stderr_log}; "
                f"stdout_tail={stdout_tail!r}; stderr_tail={stderr_tail!r}",
            )
        try:
            payload = json.loads(protocol_text)
        except json.JSONDecodeError as exc:
            raise TrainingRunnerError(
                "TRAINING_BACKEND_PROTOCOL_INVALID",
                f"invalid JSON from {protocol_source}: {protocol_text[-4000:]}",
            ) from exc
        if not isinstance(payload, Mapping) or payload.get("schema") != TRAINING_BACKEND_RESULT_SCHEMA or not payload.get("ok"):
            raise TrainingRunnerError("TRAINING_BACKEND_PROTOCOL_INVALID", repr(payload)[:2000])
        best = Path(str(payload.get("best_model_path", ""))).expanduser().resolve(strict=False)
        last_raw = str(payload.get("last_model_path", "") or "")
        last = Path(last_raw).expanduser().resolve(strict=False) if last_raw else None
        if not best.is_file():
            raise TrainingRunnerError("TRAINING_BEST_MODEL_NOT_FOUND", str(best))
        if last is not None and not last.is_file():
            raise TrainingRunnerError("TRAINING_LAST_MODEL_NOT_FOUND", str(last))
        return TrainingBackendResult(
            ok=True,
            best_model_path=best,
            last_model_path=last,
            metrics=deepcopy(dict(payload.get("metrics", {}))) if isinstance(payload.get("metrics", {}), Mapping) else {},
            backend_metadata=(deepcopy(dict(payload.get("backend_metadata", {}))) if isinstance(payload.get("backend_metadata", {}), Mapping) else {}) | {"health_admission": health_admission},
        )


@dataclass(frozen=True, slots=True)
class TrainingJobResult:
    job_id: str
    job_dir: Path
    model_resource_blueprint: Path
    model_resource_id: str
    best_model_sha256: str
    snapshot_id: str
    snapshot_hash: str
    status: str


@dataclass(frozen=True, slots=True)
class TrainingPreparedJob:
    job_id: str
    job_dir: Path
    snapshot_id: str
    snapshot_hash: str
    spec: TrainingJobSpec
    class_names: tuple[str, ...]
    scope: dict[str, Any]
    model_role: str = DEFAULT_TRAINING_MODEL_ROLE
    submission_id: str = ""


class TrainingRunner:
    def __init__(self, backend: TrainingBackend) -> None:
        self.backend = backend

    @staticmethod
    def _job_basis(
        *,
        snapshot: TrainingDatasetSnapshot,
        spec: TrainingJobSpec,
        class_names: Sequence[str],
        model_role: str,
        scope: Mapping[str, Any],
        submission_id: str = "",
    ) -> dict[str, Any]:
        basis = {
            "snapshot_id": snapshot.snapshot_id,
            "snapshot_hash": snapshot.snapshot_hash,
            "spec": spec.to_dict(),
            "class_names": list(class_names),
            "model_role": str(model_role),
            "scope": deepcopy(dict(scope)),
        }
        if submission_id:
            basis["submission_id"] = submission_id
        return basis

    def prepare(
        self,
        *,
        snapshot: TrainingDatasetSnapshot,
        spec: TrainingJobSpec,
        output_root: str | Path,
        class_names: Sequence[str] | None = None,
        model_role: str = DEFAULT_TRAINING_MODEL_ROLE,
        scope: Mapping[str, Any] | None = None,
        submission_id: str = "",
    ) -> TrainingPreparedJob:
        """Create one durable QUEUED TrainingJob without running its backend.

        This is the explicit human-product seam used by TW2: the UI can commit
        the exact snapshot/spec/job identity quickly, then execute the already
        existing TrainingRunner on a background thread.
        """

        spec.validate()
        verify_training_snapshot(snapshot)
        names = tuple(str(item) for item in (class_names or snapshot.class_names) if str(item))
        if not names:
            raise TrainingRunnerError("TRAINING_CLASS_NAMES_REQUIRED")
        if len(names) != len(snapshot.class_counts):
            raise TrainingRunnerError(
                "TRAINING_CLASS_NAMES_MISMATCH",
                f"class_names={len(names)}; class_counts={len(snapshot.class_counts)}",
            )
        normalized_model_role = _normalize_training_model_role(model_role)
        normalized_scope = _normalize_training_scope(scope, project_id=snapshot.project_id)
        output = Path(output_root).expanduser().resolve(strict=False)
        submission = str(submission_id or "").strip()
        basis = self._job_basis(
            snapshot=snapshot,
            spec=spec,
            class_names=names,
            model_role=normalized_model_role,
            scope=normalized_scope,
            submission_id=submission,
        )
        job_id = "training_job." + _sha256_value(basis).split(":", 1)[1][:32]
        job_dir = output / job_id
        if job_dir.exists():
            raise TrainingRunnerError("TRAINING_JOB_OUTPUT_EXISTS", str(job_dir))
        job_dir.mkdir(parents=True, exist_ok=False)
        queued = time.time()
        job_record = {
            "schema": TRAINING_JOB_SCHEMA,
            "contract": TRAINING_RUNNER_CONTRACT,
            "job_id": job_id,
            "status": "queued",
            "queued_unix": queued,
            "snapshot_id": snapshot.snapshot_id,
            "snapshot_hash": snapshot.snapshot_hash,
            "snapshot_root": str(snapshot.root),
            "spec": spec.to_dict(),
            "class_names": list(names),
            "model_role": normalized_model_role,
            "scope": deepcopy(normalized_scope),
            "submission_id": submission,
            "approval_status": "draft",
        }
        (job_dir / "training_job.json").write_text(
            json.dumps(job_record, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return TrainingPreparedJob(
            job_id=job_id,
            job_dir=job_dir,
            snapshot_id=snapshot.snapshot_id,
            snapshot_hash=snapshot.snapshot_hash,
            spec=spec,
            class_names=names,
            scope=deepcopy(normalized_scope),
            model_role=normalized_model_role,
            submission_id=submission,
        )

    def run_prepared(
        self,
        *,
        snapshot: TrainingDatasetSnapshot,
        prepared: TrainingPreparedJob,
    ) -> TrainingJobResult:
        """Run one exact durable QUEUED TrainingJob and transition it to terminal."""

        prepared.spec.validate()
        verify_training_snapshot(snapshot)
        if snapshot.snapshot_id != prepared.snapshot_id or snapshot.snapshot_hash != prepared.snapshot_hash:
            raise TrainingRunnerError("TRAINING_JOB_SNAPSHOT_IDENTITY_MISMATCH")
        record_path = prepared.job_dir / "training_job.json"
        try:
            job_record = json.loads(record_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise TrainingRunnerError("TRAINING_JOB_RECORD_INVALID", str(exc)) from exc
        if not isinstance(job_record, Mapping) or job_record.get("schema") != TRAINING_JOB_SCHEMA:
            raise TrainingRunnerError("TRAINING_JOB_RECORD_INVALID")
        if str(job_record.get("job_id", "")) != prepared.job_id:
            raise TrainingRunnerError("TRAINING_JOB_IDENTITY_MISMATCH")
        if str(job_record.get("status", "")) != "queued":
            raise TrainingRunnerError("TRAINING_JOB_NOT_QUEUED", str(job_record.get("status", "")))
        record_role = str(job_record.get("model_role", DEFAULT_TRAINING_MODEL_ROLE) or "").strip()
        record_scope_raw = job_record.get("scope", {})
        record_scope = dict(record_scope_raw) if isinstance(record_scope_raw, Mapping) else {}
        if record_role != prepared.model_role or record_scope != prepared.scope:
            raise TrainingRunnerError(
                "TRAINING_JOB_MODEL_RESOURCE_INTENT_MISMATCH",
                f"record_role={record_role!r}; prepared_role={prepared.model_role!r}; "
                f"record_scope={record_scope!r}; prepared_scope={prepared.scope!r}",
            )
        expected_basis = self._job_basis(
            snapshot=snapshot,
            spec=prepared.spec,
            class_names=prepared.class_names,
            model_role=prepared.model_role,
            scope=prepared.scope,
            submission_id=prepared.submission_id,
        )
        expected_id = "training_job." + _sha256_value(expected_basis).split(":", 1)[1][:32]
        if expected_id != prepared.job_id:
            raise TrainingRunnerError("TRAINING_JOB_IDENTITY_MISMATCH")

        started = time.time()
        job_record = deepcopy(dict(job_record))
        job_record.update({"status": "running", "started_unix": started})
        record_path.write_text(
            json.dumps(job_record, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        try:
            backend_result = self.backend.run(snapshot=snapshot, spec=prepared.spec, job_dir=prepared.job_dir)
            if not backend_result.ok:
                raise TrainingRunnerError("TRAINING_BACKEND_FAILED")
            model_dir = prepared.job_dir / "model_resource" / "models"
            model_dir.mkdir(parents=True, exist_ok=True)
            best_target = model_dir / "best.pt"
            shutil.copyfile(backend_result.best_model_path, best_target)
            last_target: Path | None = None
            if backend_result.last_model_path is not None:
                last_target = model_dir / "last.pt"
                shutil.copyfile(backend_result.last_model_path, last_target)
            best_sha = _sha256_file(best_target)
            resource_revision = "rev-" + best_sha.split(":", 1)[1][:16]
            model_resource_id = "model_resource:" + prepared.job_id.split(".", 1)[1][:20]
            class_map = {str(index): index for index in range(len(prepared.class_names))}
            blueprint = BlueprintV2Project(
                name=f"Training Result {prepared.job_id}",
                entry_node="",
                resources=[
                    BlueprintV2Resource(
                        id="model_metadata:" + model_resource_id.split(":", 1)[1],
                        resource_type="model_resource",
                        name="Training-produced YOLO draft ModelResource",
                        value={
                            "schema": "model_resource_metadata_v0_1",
                            "model_resource_id": model_resource_id,
                            "model_role": prepared.model_role,
                            "scope": deepcopy(dict(prepared.scope)),
                            "approval_status": "draft",
                            "approval_source": "",
                            "resource_revision": resource_revision,
                            "compatible_observer_types": ["yolo_detect"],
                            "artifact_descriptor": {
                                "kind": "yolo_local_artifact_v0_1",
                                "path": "models/best.pt",
                                "sha256": best_sha.split(":", 1)[1],
                                "backend_id": "ultralytics",
                                "device": prepared.spec.device,
                                "class_map": class_map,
                                "dataset_snapshot_id": snapshot.snapshot_id,
                                "dataset_snapshot_hash": snapshot.snapshot_hash,
                                "training_job_id": prepared.job_id,
                            },
                        },
                        note="Draft only. Training never auto-approves runtime model use.",
                    )
                ],
            )
            blueprint_path = prepared.job_dir / "model_resource" / "model_resource.blueprint_v2.json"
            save_blueprint_v2(blueprint, blueprint_path)
            finished = time.time()
            job_record.update(
                {
                    "status": "completed",
                    "finished_unix": finished,
                    "duration_seconds": max(0.0, finished - started),
                    "best_model_sha256": best_sha,
                    "last_model_present": last_target is not None,
                    "metrics": deepcopy(backend_result.metrics),
                    "backend_metadata": deepcopy(backend_result.backend_metadata),
                    "model_resource_id": model_resource_id,
                    "model_resource_blueprint": "model_resource/model_resource.blueprint_v2.json",
                    "approval_status": "draft",
                }
            )
            record_path.write_text(
                json.dumps(job_record, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            return TrainingJobResult(
                job_id=prepared.job_id,
                job_dir=prepared.job_dir,
                model_resource_blueprint=blueprint_path,
                model_resource_id=model_resource_id,
                best_model_sha256=best_sha,
                snapshot_id=snapshot.snapshot_id,
                snapshot_hash=snapshot.snapshot_hash,
                status="completed",
            )
        except Exception as exc:
            finished = time.time()
            job_record.update(
                {
                    "status": "failed",
                    "finished_unix": finished,
                    "duration_seconds": max(0.0, finished - started),
                    "error": str(exc)[:4000],
                }
            )
            record_path.write_text(
                json.dumps(job_record, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            raise

    def run(
        self,
        *,
        snapshot: TrainingDatasetSnapshot,
        spec: TrainingJobSpec,
        output_root: str | Path,
        class_names: Sequence[str] | None = None,
        model_role: str = DEFAULT_TRAINING_MODEL_ROLE,
        scope: Mapping[str, Any] | None = None,
    ) -> TrainingJobResult:
        prepared = self.prepare(
            snapshot=snapshot,
            spec=spec,
            output_root=output_root,
            class_names=class_names,
            model_role=model_role,
            scope=scope,
        )
        return self.run_prepared(snapshot=snapshot, prepared=prepared)


def training_runner_authority_facts() -> dict[str, bool]:
    return {
        "training_sidecar": True,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "input_authority": False,
        "capture_session_authority": False,
        "runtime_model_approval_authority": False,
        "automatic_model_promotion": False,
    }


__all__ = [
    "TRAINING_DATASET_SNAPSHOT_SCHEMA",
    "TRAINING_JOB_SCHEMA",
    "TRAINING_BACKEND_RESULT_SCHEMA",
    "TRAINING_RUNNER_CONTRACT",
    "ULTRALYTICS_BACKEND_ID",
    "DEFAULT_TRAINING_MODEL_ROLE",
    "TrainingRunnerError",
    "TrainingDatasetPolicy",
    "TrainingDatasetSnapshot",
    "TrainingDatasetSnapshotBuilder",
    "load_training_snapshot",
    "verify_training_snapshot",
    "TrainingJobSpec",
    "TrainingBackendResult",
    "UltralyticsLocalTrainingBackend",
    "TrainingJobResult",
    "TrainingPreparedJob",
    "TrainingRunner",
    "training_runner_authority_facts",
]
