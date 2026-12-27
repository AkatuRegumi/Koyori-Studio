from __future__ import annotations

from pathlib import Path

from automation_studio.live_capture_label_mode import LiveCaptureLabelSession
from automation_studio.replay_review_workbench import ReplayReviewSession
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.headless_screen_capture import ScreenHeadlessCaptureResult
from automation_studio.track_assisted_annotation import TrackAssistedAnnotationSession, TrackerParameters
from automation_studio.training_dataset_project import AnnotationProjectStore, SplitConfig


BLUEPRINT = Path(__file__).parents[1] / "examples" / "koyori_training_live_virtual_desktop_capture.blueprint_v2.json"


class _MovingTargetProvider:
    def __init__(self, width: int = 96, height: int = 64) -> None:
        self.width = width
        self.height = height
        self.calls = 0

    def capture_frame(self, *, region=None, frame_id: int = 1):
        assert region is None
        self.calls += 1
        rgb = bytearray(self.width * self.height * 3)
        x0 = 12 + (self.calls - 1) * 3
        y0 = 20
        for y in range(self.height):
            for x in range(self.width):
                offset = (y * self.width + x) * 3
                rgb[offset + 0] = 18
                rgb[offset + 1] = 22
                rgb[offset + 2] = 28
                if x0 <= x < x0 + 24 and y0 <= y < y0 + 18:
                    rgb[offset + 0] = (80 + (x - x0) * 5) % 256
                    rgb[offset + 1] = (170 + (y - y0) * 3) % 256
                    rgb[offset + 2] = (220 - (x - x0) * 4) % 256
        frame = FrameSnapshot(
            width=self.width,
            height=self.height,
            pixel_format="RGB",
            data=bytes(rgb),
            bytes_per_line=self.width * 3,
            frame_id=frame_id,
            timestamp=f"sequence-{frame_id}",
            source="fake_sequence",
            provider_id="mss_virtual_desktop",
            coordinate_space="screen",
            region=(0, 0, self.width, self.height),
            metadata={"backend_generation": 1, "source_generation": 1},
        )
        return ScreenHeadlessCaptureResult(ok=True, captured=True, frame=frame, real_capture_available=True)


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    AnnotationProjectStore(root).create(
        project_id="v500.sequence.test",
        display_name="V4.500 sequence test",
        classes=["training_target"],
        split=SplitConfig(seed="v500-sequence"),
    )
    return root


def test_bounded_live_sequence_commits_ordered_frames_directly_into_replay_timeline(tmp_path: Path) -> None:
    project = _project(tmp_path)
    session = LiveCaptureLabelSession(project, BLUEPRINT, mss_provider=_MovingTargetProvider())
    try:
        session.start()
        session.start_sequence_recording(max_frames=4)
        for _ in range(6):
            session.capture_once()
        snap = session.snapshot()
        assert snap.sequence_frame_count == 4
        saved = session.commit_sequence_recording()
        assert saved.frame_count == 4
        assert len(saved.imported_frame_ids) == 4
        assert saved.project_revision == 1
    finally:
        session.close()

    review = ReplayReviewSession(project)
    assert review.frame_count == 4
    frames = review.project.frames
    assert len({frame.extras["capture_sequence"]["sequence_id"] for frame in frames}) == 1
    assert [frame.extras["capture_sequence"]["sequence_index"] for frame in frames] == [0, 1, 2, 3]
    assert all(frame.extras["capture_sequence"]["framelease_persisted"] is False for frame in frames)


def test_identical_pixels_remain_distinct_temporal_positions_inside_sequence(tmp_path: Path) -> None:
    project = _project(tmp_path)

    class _StaticProvider(_MovingTargetProvider):
        def capture_frame(self, *, region=None, frame_id: int = 1):
            self.calls = 0
            return super().capture_frame(region=region, frame_id=frame_id)

    session = LiveCaptureLabelSession(project, BLUEPRINT, mss_provider=_StaticProvider())
    try:
        session.start()
        session.start_sequence_recording(max_frames=3)
        for _ in range(3):
            session.capture_once()
        saved = session.commit_sequence_recording()
    finally:
        session.close()

    assert saved.frame_count == 3
    loaded = AnnotationProjectStore(project).load()
    assert len(loaded.frames) == 3
    assert len({frame.content_sha256 for frame in loaded.frames}) == 1
    assert [frame.extras["capture_sequence"]["sequence_index"] for frame in loaded.frames] == [0, 1, 2]


def test_tracker_stops_at_capture_sequence_boundary(tmp_path: Path) -> None:
    project = _project(tmp_path)
    session = LiveCaptureLabelSession(project, BLUEPRINT, mss_provider=_MovingTargetProvider())
    try:
        session.start()
        session.start_sequence_recording(max_frames=3)
        for _ in range(3):
            session.capture_once()
        session.commit_sequence_recording()
        session.start_sequence_recording(max_frames=3)
        for _ in range(3):
            session.capture_once()
        session.commit_sequence_recording()
    finally:
        session.close()

    store = AnnotationProjectStore(project)
    loaded = store.load()
    annotation = store.add_annotation(
        frame_id=loaded.frames[0].frame_id,
        class_id=0,
        bbox={"x": 12, "y": 20, "width": 24, "height": 18},
        source="manual_keyframe",
        review_status="confirmed",
        expected_revision=loaded.revision,
    )
    tracker = TrackAssistedAnnotationSession(project)
    batch = tracker.generate_forward(
        annotation.annotation_id,
        parameters=TrackerParameters(max_frames=20, high_confidence=0.50, review_confidence=0.10),
    )
    assert batch.stopped_reason == "SEQUENCE_BOUNDARY_REACHED"
    assert batch.proposals

    replay = ReplayReviewSession(project)
    sequences = replay.capture_sequences()
    assert len(sequences) == 2
    assert [item.frame_count for item in sequences] == [3, 3]
    assert sequences[0].frame_indices == (0, 1, 2)
    assert sequences[1].frame_indices == (3, 4, 5)

    current = store.load()
    first_sequence_id = current.frames[0].extras["capture_sequence"]["sequence_id"]
    assert all(
        current.frames[item.frame_index].extras["capture_sequence"]["sequence_id"] == first_sequence_id
        for item in batch.proposals
    )


def test_training_models_surface_exposes_generic_acquisition_and_existing_review_tools() -> None:
    root = Path(__file__).parents[1]
    surface = (root / "automation_studio" / "training_models_product_surface.py").read_text(encoding="utf-8")
    controller = (root / "automation_studio" / "koyori_desktop_shell_controller.py").read_text(encoding="utf-8")
    live_qt = (root / "automation_studio" / "ui_qt" / "live_capture_label_mode.py").read_text(encoding="utf-8")
    for marker in (
        "新建标注数据集",
        "导入图片文件夹",
        "录制训练图像序列",
        "打开回放复查工作台",
        "打开追踪辅助标注",
    ):
        assert marker in surface
    assert "launch_live_capture_label_workbench" in controller
    assert "launch_track_assisted_annotation" in controller
    assert "开始录制序列" in live_qt
    assert "停止并提交序列" in live_qt
