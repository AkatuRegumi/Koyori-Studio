from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from automation_studio.blueprint_v2.models import BlueprintV2Project, BlueprintV2Resource
from automation_studio.blueprint_v2.serializer import save_blueprint_v2
from automation_studio.fixed_map_replay_benchmark import (
    FIXED_MAP_BENCHMARK_CONTRACT,
    BenchmarkParameters,
    FixedMapReplayBenchmark,
    FixedMapReplayBenchmarkError,
    fixed_map_replay_benchmark_authority_facts,
)
from automation_studio.runtime_adapters import YOLOBackendRegistry, YOLOBackendStatus
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendResult
from automation_studio.training_dataset_project import AnnotationProjectStore, BoundingBox, SplitConfig


class FakeBenchmarkAdapter:
    backend_id = "fake_fixed_map_benchmark"
    label = "Fake Fixed Map Benchmark"

    def probe(self):
        return YOLOBackendStatus(self.backend_id, self.label, True, "deterministic", capabilities=("detect",))

    def detect(self, frame, request):
        return YOLOBackendResult(
            ok=True,
            backend_id=self.backend_id,
            model_id=str(request.model.get("path", "")),
            detections=[
                {
                    "label": "target",
                    "class_id": 0,
                    "confidence": 0.90,
                    "box": {"x": 20, "y": 20, "width": 30, "height": 20},
                    "coordinate_space": "region",
                },
                {
                    "label": "target",
                    "class_id": 0,
                    "confidence": 0.20,
                    "box": {"x": 90, "y": 20, "width": 20, "height": 20},
                    "coordinate_space": "region",
                },
                {
                    "label": "unmapped",
                    "class_id": 9,
                    "confidence": 0.95,
                    "box": {"x": 5, "y": 70, "width": 10, "height": 10},
                    "coordinate_space": "region",
                },
            ],
            raw={"deterministic_fixture": True},
        )


def _write_frames(root: Path, count: int = 2) -> Path:
    import cv2
    import numpy as np

    source = root / "source_frames"
    source.mkdir(parents=True, exist_ok=True)
    for index in range(count):
        image = np.zeros((100, 140, 3), dtype=np.uint8)
        image[:] = (20 + index, 30, 40)
        image[20:40, 20:50] = (220, 180, 30)
        ok, encoded = cv2.imencode(".bmp", image)
        assert ok
        (source / f"frame_{index}.bmp").write_bytes(encoded.tobytes())
    return source


def _write_model_blueprint(root: Path, *, corrupt_hash: bool = False) -> tuple[Path, str]:
    model_dir = root / "model_fixture"
    artifact = model_dir / "models" / "fixture.pt"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_bytes(b"layer5i-fixed-map-model")
    artifact_hash = hashlib.sha256(artifact.read_bytes()).hexdigest()
    if corrupt_hash:
        artifact_hash = "0" * 64
    resource_id = "model_resource:layer5i_fixture"
    project = BlueprintV2Project(
        name="Layer5I Model Fixture",
        entry_node="",
        resources=[
            BlueprintV2Resource(
                id="model_metadata:layer5i_fixture",
                resource_type="model_resource",
                name="Layer5I Fake Model",
                value={
                    "schema": "model_resource_metadata_v0_1",
                    "model_resource_id": resource_id,
                    "model_role": "global_perception",
                    "scope": {"project_id": "layer5i_fixture"},
                    "approval_status": "draft",
                    "approval_source": "",
                    "resource_revision": "rev-layer5i-1",
                    "compatible_observer_types": ["yolo_detect"],
                    "artifact_descriptor": {
                        "kind": "yolo_local_artifact_v0_1",
                        "path": "models/fixture.pt",
                        "sha256": artifact_hash,
                        "backend_id": "fake_fixed_map_benchmark",
                        "device": "cpu",
                        "class_map": {"0": 0},
                    },
                },
            )
        ],
    )
    path = model_dir / "model_resource.blueprint_v2.json"
    save_blueprint_v2(project, path)
    return path, resource_id


def _fixture(tmp_path: Path):
    project_root = tmp_path / "dataset"
    store = AnnotationProjectStore(project_root)
    project = store.create(
        project_id="layer5i.fixed_map",
        display_name="Layer 5I Fixed Map",
        classes=["target", "danger"],
        split=SplitConfig(seed="layer5i", train=0.8, val=0.1, test=0.1),
    )
    project = store.import_image_folder(_write_frames(tmp_path), expected_revision=project.revision).project
    for frame in project.frames:
        store.add_annotation(
            frame_id=frame.frame_id,
            class_id=0,
            bbox=BoundingBox(20, 20, 30, 20),
            source="manual_keyframe",
            review_status="confirmed",
        )
    project = store.load()
    store.add_annotation(
        frame_id=project.frames[0].frame_id,
        class_id=1,
        bbox=BoundingBox(70, 60, 20, 20),
        source="manual_keyframe",
        review_status="confirmed",
    )
    model_path, resource_id = _write_model_blueprint(tmp_path)
    benchmark = FixedMapReplayBenchmark(
        project_root,
        model_path,
        resource_id,
        backend_registry=YOLOBackendRegistry([FakeBenchmarkAdapter()]),
    )
    return store, model_path, resource_id, benchmark


def test_layer5i_counts_fp_fn_per_class_and_compares_two_thresholds_without_truth_mutation(tmp_path: Path) -> None:
    store, _model_path, _resource_id, benchmark = _fixture(tmp_path)
    before = store.load()
    report = benchmark.run(
        parameters=BenchmarkParameters(confidence_thresholds=(0.10, 0.50), match_iou_threshold=0.50),
        output_path=tmp_path / "report.json",
    )
    after = store.load()

    assert report["ok"] is True
    assert report["contract"] == FIXED_MAP_BENCHMARK_CONTRACT
    assert report["checks"]["two_or_more_threshold_configurations_compared"] is True
    assert after.revision == before.revision
    assert after.project_hash == before.project_hash
    assert after.annotations == before.annotations
    assert after.hard_samples == before.hard_samples

    low, high = report["configurations"]
    assert low["confidence_threshold"] == 0.10
    assert high["confidence_threshold"] == 0.50
    assert low["aggregate"]["true_positive_count"] == 2
    assert low["aggregate"]["false_positive_count"] == 2
    assert low["aggregate"]["false_negative_count"] == 1
    assert high["aggregate"]["true_positive_count"] == 2
    assert high["aggregate"]["false_positive_count"] == 0
    assert high["aggregate"]["false_negative_count"] == 1
    assert high["class_summary"]["1"]["class_name"] == "danger"
    assert high["class_summary"]["1"]["false_negative_count"] == 1
    assert report["inference"]["inference_count"] == 2  # one pass/frame, not one pass/threshold
    assert report["inference"]["unmapped_detection_count"] == 2
    assert report["hard_sample_candidates"]["authoritative"] is False
    assert report["hard_sample_candidates"]["total_count"] == 4
    assert report["approval"]["user_decision_required"] is True
    assert report["approval"]["model_promotion_performed"] is False
    persisted = (tmp_path / "report.json").read_text(encoding="utf-8")
    assert str(tmp_path) not in persisted


def test_layer5i_manifest_identity_is_repeatable_even_when_latency_changes(tmp_path: Path) -> None:
    _store, _model_path, _resource_id, benchmark = _fixture(tmp_path)
    params = BenchmarkParameters(confidence_thresholds=(0.10, 0.50), match_iou_threshold=0.50)
    first = benchmark.run(parameters=params, output_path=tmp_path / "first.json")
    second = benchmark.run(parameters=params, output_path=tmp_path / "second.json")
    assert first["benchmark_id"] == second["benchmark_id"]
    assert first["benchmark_manifest_hash"] == second["benchmark_manifest_hash"]
    assert first["manifest"] == second["manifest"]


def test_layer5i_requires_two_threshold_configurations(tmp_path: Path) -> None:
    _store, _model_path, _resource_id, benchmark = _fixture(tmp_path)
    with pytest.raises(FixedMapReplayBenchmarkError, match="FIXED_MAP_BENCHMARK_TWO_CONFIGURATIONS_REQUIRED"):
        benchmark.run(parameters=BenchmarkParameters(confidence_thresholds=(0.25,)))


def test_layer5i_model_artifact_hash_mismatch_fails_closed(tmp_path: Path) -> None:
    project_root = tmp_path / "dataset"
    store = AnnotationProjectStore(project_root)
    project = store.create(project_id="x", display_name="x", classes=["target"])
    project = store.import_image_folder(_write_frames(tmp_path, 1), expected_revision=project.revision).project
    model_path, resource_id = _write_model_blueprint(tmp_path / "corrupt", corrupt_hash=True)
    benchmark = FixedMapReplayBenchmark(
        project_root,
        model_path,
        resource_id,
        backend_registry=YOLOBackendRegistry([FakeBenchmarkAdapter()]),
    )
    with pytest.raises(FixedMapReplayBenchmarkError, match="FIXED_MAP_BENCHMARK_MODEL_RESOLUTION_FAILED"):
        benchmark.run(parameters=BenchmarkParameters(confidence_thresholds=(0.10, 0.50)))


def test_layer5i_authority_remains_data_side_only() -> None:
    facts = fixed_map_replay_benchmark_authority_facts()
    assert facts["training_workbench_sidecar"] is True
    assert facts["annotation_truth_read_only"] is True
    assert facts["benchmark_report_non_authoritative"] is True
    assert facts["runner_authority"] is False
    assert facts["runtime_plan_authority"] is False
    assert facts["input_authority"] is False
    assert facts["capture_session_authority"] is False
    assert facts["model_approval_authority"] is False
    assert facts["automatic_model_promotion"] is False
    assert facts["blueprint_mutation_authority"] is False


def test_layer5i_bat_runs_focused_tests_then_real_benchmark() -> None:
    root = Path(__file__).resolve().parents[1]
    text = (root / "scripts" / "run_layer5i_fixed_map_replay_benchmark_keep_open.bat").read_text(encoding="utf-8")
    assert "tests/test_layer5i_fixed_map_replay_benchmark.py" in text
    assert "automation_studio.layer5i_real_fixed_map_replay_benchmark" in text
    assert "--confidence 0.01 --confidence 0.25" in text
