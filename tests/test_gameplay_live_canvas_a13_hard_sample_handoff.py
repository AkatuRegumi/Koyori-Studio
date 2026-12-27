from __future__ import annotations

from pathlib import Path

import pytest

import automation_studio.koyori_desktop_shell_controller as shell_mod
from automation_studio.gameplay_canvas_authoring_actions import (
    commit_frozen_detection_hard_sample_handoff,
)
from automation_studio.gameplay_canvas_authoring_ingress import (
    CANVAS_AUTHORING_AUTHORITY_EPOCH_STALE,
    GameplayCanvasAuthoringIngressError,
)
from automation_studio.koyori_desktop_shell_controller import (
    KoyoriDesktopShellController,
)
from automation_studio.replay_review_workbench import (
    GAMEPLAY_HARD_SAMPLE_HANDOFF_SCHEMA,
    commit_detached_rgb_hard_sample,
)
from automation_studio.training_dataset_project import AnnotationProjectStore


ROOT = Path(__file__).resolve().parents[1]


def _projection(
    *,
    frame_id: str = "frame-a13",
    authority_epoch: int = 31,
    publication_sequence: int = 50,
) -> dict:
    return {
        "authority_epoch": authority_epoch,
        "publication_sequence": publication_sequence,
        "frame": {
            "frame_id": frame_id,
            "backend_generation": 2,
            "source_generation": 4,
            "device_generation": 5,
            "window_generation": 6,
            "materialization_id": "mat-a13",
            "coordinate_space": "window_client",
            "capture_region": [100, 200, 640, 360],
            "content_size": [640, 360],
            "pixel_format": "RGB",
        },
    }


def _overlay_snapshot(projection: dict) -> dict:
    return {
        "scene_state_revision": 10,
        "overlay": {
            "ok": True,
            "state": "CURRENT",
            "authority_epoch": projection["authority_epoch"],
            "publication_sequence": projection["publication_sequence"],
            "visual_frame_id": projection["frame"]["frame_id"],
            "coordinate_space": "window_client",
            "overlay_count": 1,
            "overlays": [
                {
                    "state": "CURRENT",
                    "evidence_id": "evidence-a13-wrong",
                    "entity_id": "training_target",
                    "semantic_role": "target",
                    "class_label": "training_target",
                    "confidence": 0.87,
                    "source_frame_id": projection["frame"]["frame_id"],
                    "coordinate_rect": [220, 260, 80, 60],
                    "source_observer_ids": ["yolo_training_target"],
                    "source_types": ["observer"],
                    "model_resource_ids": ["model:training-target"],
                }
            ],
        },
    }


def _rgb2x2() -> bytearray:
    # top row: red, green; bottom row: blue, white
    return bytearray(
        [
            255, 0, 0,
            0, 255, 0,
            0, 0, 255,
            255, 255, 255,
        ]
    )


def test_a13_detached_rgb_hard_sample_uses_existing_annotation_project_truth(
    tmp_path: Path,
) -> None:
    dataset_root = tmp_path / "annotation_project"
    store = AnnotationProjectStore(dataset_root)
    store.create(
        project_id="a13.dataset",
        display_name="A0.13 Dataset",
        classes=["training_target"],
    )

    result = commit_detached_rgb_hard_sample(
        dataset_root,
        frame_buffer=_rgb2x2(),
        frame_width=2,
        frame_height=2,
        frame_stride=6,
        pixel_format="RGB",
        reason="wrong_detection",
        visual_provenance={
            "frame_id": "frame-a13",
            "authority_epoch": 31,
            "publication_sequence": 50,
        },
        selected_detection={
            "evidence_id": "evidence-a13-wrong",
            "entity_id": "training_target",
            "semantic_role": "target",
            "class_label": "training_target",
            "confidence": 0.87,
            "observed_coordinate_rect": [220, 260, 80, 60],
            "source_observer_ids": ["yolo_training_target"],
            "source_types": ["observer"],
            "model_resource_ids": ["model:training-target"],
        },
    )

    project = store.load()
    assert result["schema"] == GAMEPLAY_HARD_SAMPLE_HANDOFF_SCHEMA
    assert result["ok"] is True
    assert result["project_id"] == "a13.dataset"
    assert result["project_revision"] == 2
    assert result["frame_imported"] is True
    assert result["review_status"] == "pending"
    assert result["ground_truth_annotation_authored"] is False
    assert result["raw_pixels_in_metadata"] is False
    assert result["replay_review_truth"] is True
    assert result["second_dataset_truth"] is False

    assert len(project.frames) == 1
    assert project.frames[0].width == 2
    assert project.frames[0].height == 2
    assert project.frames[0].relative_path.endswith(".bmp")
    assert len(project.annotations) == 0
    assert len(project.hard_samples) == 1
    sample = project.hard_samples[0]
    assert sample.reason == "wrong_detection"
    assert sample.review_status == "pending"
    assert sample.model_resource_id == "model:training-target"
    assert sample.metadata["selected_detection"]["evidence_id"] == "evidence-a13-wrong"
    assert sample.metadata["selected_detection"]["observed_coordinate_rect"] == [
        220,
        260,
        80,
        60,
    ]
    assert sample.metadata["ground_truth_annotation_authored"] is False
    assert sample.metadata["raw_pixels_in_metadata"] is False


def test_a13_shell_facade_resolves_project_training_dataset_before_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manifest = tmp_path / "koyori.project.json"
    dataset_root = tmp_path / "dataset"
    calls: list[tuple[str, object]] = []

    monkeypatch.setattr(
        shell_mod,
        "resolve_replay_dataset_from_koyori_project",
        lambda path: (
            calls.append(("resolve", Path(path))),
            dataset_root,
        )[1],
    )

    def _commit(project_root, **kwargs):
        calls.append(("commit", Path(project_root)))
        return {
            "ok": True,
            "annotation_project_root": str(project_root),
            "hard_sample_id": "hard_sample.a13",
        }

    monkeypatch.setattr(shell_mod, "commit_detached_rgb_hard_sample", _commit)

    controller = KoyoriDesktopShellController(
        project_root=tmp_path,
        state_dir=tmp_path / "state",
        koyori_project_manifest_path=manifest,
    )
    result = controller.add_gameplay_detection_hard_sample(
        frame_buffer=_rgb2x2(),
        frame_width=2,
        frame_height=2,
        frame_stride=6,
        pixel_format="RGB",
        reason="wrong_detection",
        visual_provenance={"frame_id": "frame-a13"},
        selected_detection={"evidence_id": "evidence-a13-wrong"},
    )

    assert result["ok"] is True
    assert calls == [
        ("resolve", manifest.resolve(strict=False)),
        ("commit", dataset_root),
    ]


class _Controller:
    def __init__(self, projection: dict) -> None:
        self.projection = projection
        self.snapshot_calls = 0
        self.hard_sample_calls: list[dict] = []

    def authoritative_visual_snapshot(self):
        self.snapshot_calls += 1
        return {"latest_projection": self.projection}

    def add_gameplay_detection_hard_sample(self, **kwargs):
        self.hard_sample_calls.append(dict(kwargs))
        return {
            "ok": True,
            "hard_sample_id": "hard_sample.a13",
            "review_status": "pending",
            "second_dataset_truth": False,
            "ground_truth_annotation_authored": False,
        }


def test_a13_canvas_handoff_revalidates_current_detection_then_delegates_once() -> None:
    frozen = _projection()
    controller = _Controller(
        _projection(frame_id="frame-a13-next", publication_sequence=51)
    )
    frame = _rgb2x2()

    result = commit_frozen_detection_hard_sample_handoff(
        controller,
        view_state="FROZEN",
        automatic_freeze=False,
        evidence_id="evidence-a13-wrong",
        overlay_snapshot=_overlay_snapshot(frozen),
        frozen_visual_projection=frozen,
        frame_buffer=frame,
        frame_width=2,
        frame_height=2,
        frame_stride=6,
        pixel_format="RGB",
        human_confirmed=True,
        reason="wrong_detection",
    )

    assert controller.snapshot_calls == 1
    assert len(controller.hard_sample_calls) == 1
    call = controller.hard_sample_calls[0]
    assert call["frame_buffer"] is frame
    assert call["reason"] == "wrong_detection"
    assert call["visual_provenance"]["frame_id"] == "frame-a13"
    assert call["selected_detection"]["evidence_id"] == "evidence-a13-wrong"
    assert call["selected_detection"]["observed_coordinate_rect"] == [220, 260, 80, 60]

    assert result["kind"] == "hard_sample_handoff"
    assert result["delegated_product_mutation_count"] == 1
    assert result["existing_annotation_project_truth"] is True
    assert result["second_dataset_truth"] is False
    assert result["ground_truth_annotation_authored"] is False
    assert result["capture_authority"] is False
    assert result["runner_authority"] is False
    assert result["runtime_plan_authority"] is False
    assert result["input_authority"] is False
    assert result["model_promotion_authority"] is False
    assert result["scheduler_authority"] is False


def test_a13_authority_handoff_rejects_before_dataset_mutation() -> None:
    frozen = _projection()
    controller = _Controller(
        _projection(
            frame_id="frame-a13-next",
            authority_epoch=32,
            publication_sequence=51,
        )
    )

    with pytest.raises(GameplayCanvasAuthoringIngressError) as exc_info:
        commit_frozen_detection_hard_sample_handoff(
            controller,
            view_state="FROZEN",
            automatic_freeze=False,
            evidence_id="evidence-a13-wrong",
            overlay_snapshot=_overlay_snapshot(frozen),
            frozen_visual_projection=frozen,
            frame_buffer=_rgb2x2(),
            frame_width=2,
            frame_height=2,
            frame_stride=6,
            pixel_format="RGB",
            human_confirmed=True,
        )

    assert exc_info.value.code == CANVAS_AUTHORING_AUTHORITY_EPOCH_STALE
    assert controller.hard_sample_calls == []


def test_a13_qt_surface_routes_to_project_dataset_without_becoming_dataset_writer() -> None:
    workbench = (
        ROOT / "automation_studio" / "gameplay_trial_workbench.py"
    ).read_text(encoding="utf-8")

    assert "Wrong Detection → Add Hard Sample" in workbench
    assert "ROLE_TRAINING_DATASET" in workbench
    assert "commit_frozen_detection_hard_sample_handoff" in workbench
    assert "add_wrong_detection_hard_sample" in workbench
    assert "AnnotationProjectStore" not in workbench
    assert "ReplayReviewSession" not in workbench
    assert "import_detached_frame" not in workbench
    assert "save_blueprint_v2" not in workbench
    assert "RuntimePlanRunner" not in workbench
