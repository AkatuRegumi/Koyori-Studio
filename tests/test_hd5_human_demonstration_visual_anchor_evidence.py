from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import time

import pytest

from automation_studio.human_demonstration_episode_evidence import HumanDemonstrationEpisodeEvidenceStore
from automation_studio.human_demonstration_recording_session import (
    HumanDemonstrationRecordingError,
    HumanDemonstrationRecordingSessionService,
)
from automation_studio.human_demonstration_visual_anchor_evidence import (
    HUMAN_DEMONSTRATION_VISUAL_ANCHOR_SCHEMA,
    HumanDemonstrationVisualAnchorEvidenceStore,
    validate_visual_anchor_record,
)


class _FakeObserver:
    def __init__(self) -> None:
        self.active = False
        self.callback = None
        self.target_hwnd = 0

    def start(self, *, target_hwnd: int, callback) -> None:
        self.active = True
        self.target_hwnd = int(target_hwnd)
        self.callback = callback

    def emit(self, **payload) -> None:
        assert self.active and self.callback is not None
        payload.setdefault("monotonic_ns", time.monotonic_ns())
        self.callback(payload)

    def stop(self, *, timeout_s: float = 2.0) -> None:
        self.active = False

    def status(self):
        return {
            "available": True,
            "active": self.active,
            "target_hwnd": self.target_hwnd,
            "input_dispatch_authority": False,
        }


class _PairedVisualProvider:
    def __init__(self, root: Path, *, mismatch: bool = False) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.count = 0
        self.mismatch = mismatch

    def __call__(self):
        self.count += 1
        frame_id = f"frame:hd5:{self.count}"
        payload = b"fake-png-evidence-" + str(self.count).encode("ascii")
        path = self.root / f"frame-{self.count}.png"
        path.write_bytes(payload)
        digest = sha256(payload).hexdigest()
        artifact_frame_id = f"frame:wrong:{self.count}" if self.mismatch else frame_id
        manifest = {
            "frame_id": artifact_frame_id,
            "backend_generation": 7,
            "device_generation": 3,
            "window_generation": 2,
            "coordinate_space": "screen",
            "content_size": [8, 8],
            "pixel_format": "RGB",
        }
        scene_manifest = {
            "frame_id": frame_id,
            "backend_generation": 7,
            "device_generation": 3,
            "window_generation": 2,
            "coordinate_space": "screen",
        }
        artifact = {
            "artifact_id": f"resident.visual.fixture.{self.count}",
            "path": str(path),
            "mime_type": "image/png",
            "width": 8,
            "height": 8,
            "byte_size": len(payload),
            "sha256": digest,
            "role": "foreground_window",
            "source_frame_manifest": manifest,
            "source_region_screen": {"left": 0, "top": 0, "right": 8, "bottom": 8, "width": 8, "height": 8},
            "source_region_frame": {"left": 0, "top": 0, "right": 8, "bottom": 8, "width": 8, "height": 8},
        }
        return {
            "ok": True,
            "reason": "COGNITION_EVIDENCE_READY",
            "scene_state": {
                "fresh": True,
                "observation_id": f"scene.hd5.{self.count}",
                "frame_id": frame_id,
                "coordinate_space": "screen",
                "facts": {"fixture_counter": self.count},
                "perception": {"frame_manifest": scene_manifest},
            },
            "artifacts": [artifact],
            "single_detached_source_frame": True,
            "second_capture_producer": False,
            "execution_authority": False,
            "input_authority": False,
        }


class _SceneOnlyProvider:
    def __init__(self) -> None:
        self.count = 0

    def __call__(self):
        self.count += 1
        return {
            "ok": True,
            "scene_state": {
                "fresh": True,
                "observation_id": f"scene.plain.{self.count}",
                "facts": {"counter": self.count},
            },
        }


def _visual_service(tmp_path: Path, *, mismatch: bool = False):
    observer = _FakeObserver()
    paired = _PairedVisualProvider(tmp_path / "ephemeral", mismatch=mismatch)
    visual_store = HumanDemonstrationVisualAnchorEvidenceStore(tmp_path / "evidence")
    service = HumanDemonstrationRecordingSessionService(
        evidence_store=HumanDemonstrationEpisodeEvidenceStore(tmp_path / "evidence"),
        fresh_scene_provider=_SceneOnlyProvider(),
        paired_visual_scene_provider=paired,
        visual_evidence_store=visual_store,
        input_observer_factory=lambda: observer,
    )
    return service, observer, paired, visual_store


def test_hd5_visual_mode_commits_exact_anchor_sidecar_and_content_addressed_artifacts(tmp_path: Path) -> None:
    service, observer, paired, visual_store = _visual_service(tmp_path)
    status = service.begin(
        episode_id="episode.hd5.visual.1",
        session_id="session.hd5.visual.1",
        environment_ref="environment.hd5",
        window_binding_ref="window.hd5",
        target_hwnd=5252,
        scene_sample_interval_ms=1000,
        record_visual_evidence=True,
    )
    assert status["active"] is True
    assert status["visual_evidence_requested"] is True
    assert status["visual_anchor_sample_count"] == 1
    assert paired.count == 1

    observer.emit(device="keyboard", action="key_down", control="VK_SPACE")
    observer.emit(device="keyboard", action="key_up", control="VK_SPACE")
    result = service.end()

    assert result["ok"] is True
    assert result["committed"] is True
    assert result["visual_evidence_requested"] is True
    assert result["visual_evidence_committed"] is True
    assert result["second_capture_producer"] is False
    assert result["visual_pixels_are_semantic_state"] is False
    assert paired.count == 2

    episode = result["episode"]
    assert len(episode["scene_anchors"]) == 2
    assert len(episode["artifact_hashes"]) == 2
    visual_result = result["visual_evidence"]
    assert visual_result["anchor_evidence_count"] == 2
    record = validate_visual_anchor_record(visual_result["record"])
    assert record["schema"] == HUMAN_DEMONSTRATION_VISUAL_ANCHOR_SCHEMA
    assert record["source_episode_id"] == episode["episode_id"]
    assert record["source_episode_content_hash"] == episode["content_hash"]
    assert [item["anchor_sequence"] for item in record["anchor_evidence"]] == [0, 1]
    assert [item["scene_state_hash"] for item in record["anchor_evidence"]] == [
        item["scene_state_hash"] for item in episode["scene_anchors"]
    ]
    for item in record["anchor_evidence"]:
        path = visual_store.root / item["artifact_relative_path"]
        assert path.exists()
        assert item["artifact_sha256"] in episode["artifact_hashes"]
        assert item["scene_visual_identity_proven"] is True
        assert item["identity_fields_compared"]


def test_hd5_visual_mode_fails_closed_on_scene_visual_frame_identity_mismatch(tmp_path: Path) -> None:
    service, _observer, _paired, visual_store = _visual_service(tmp_path, mismatch=True)
    with pytest.raises(HumanDemonstrationRecordingError, match="HD5_VISUAL_ANCHOR_STAGE_FAILED"):
        service.begin(
            episode_id="episode.hd5.visual.bad",
            session_id="session.hd5.visual.bad",
            environment_ref="environment.hd5",
            window_binding_ref="window.hd5",
            target_hwnd=5252,
            scene_sample_interval_ms=1000,
            record_visual_evidence=True,
        )
    assert not (visual_store.staging_root / "session.hd5.visual.bad").exists()


def test_hd5_visual_mode_requires_explicit_existing_paired_visual_provider_and_store(tmp_path: Path) -> None:
    service = HumanDemonstrationRecordingSessionService(
        evidence_store=HumanDemonstrationEpisodeEvidenceStore(tmp_path / "evidence"),
        fresh_scene_provider=_SceneOnlyProvider(),
        input_observer_factory=_FakeObserver,
    )
    with pytest.raises(HumanDemonstrationRecordingError, match="HD5_VISUAL_EVIDENCE_PROVIDER_UNAVAILABLE"):
        service.begin(
            episode_id="episode.hd5.unavailable",
            session_id="session.hd5.unavailable",
            environment_ref="environment.hd5",
            window_binding_ref="window.hd5",
            target_hwnd=5252,
            record_visual_evidence=True,
        )


def test_hd5_abort_discards_staging_without_committing_episode_or_visual_sidecar(tmp_path: Path) -> None:
    service, observer, _paired, visual_store = _visual_service(tmp_path)
    service.begin(
        episode_id="episode.hd5.abort",
        session_id="session.hd5.abort",
        environment_ref="environment.hd5",
        window_binding_ref="window.hd5",
        target_hwnd=5252,
        record_visual_evidence=True,
    )
    observer.emit(device="keyboard", action="key_down", control="VK_A")
    aborted = service.abort(reason="fixture_abort")
    assert aborted["aborted"] is True
    assert aborted["visual_evidence_requested"] is True
    assert not (visual_store.staging_root / "session.hd5.abort").exists()
    assert visual_store.snapshot().records == ()


def test_hd5_visual_evidence_module_has_no_capture_runner_input_or_semantic_authority_imports() -> None:
    import automation_studio.human_demonstration_visual_anchor_evidence as hd5

    source = Path(hd5.__file__).read_text(encoding="utf-8")
    forbidden = (
        "runtime_plan.runner",
        "canonical_application_run_service",
        "learned_capability_registry",
        "learned_capability_semantic_contract",
        "SendInput",
        "pyautogui",
        "pynput",
        "SetWindowsHookEx",
        "FrameLease",
        "capture_session",
    )
    for token in forbidden:
        assert token not in source
    assert "Visual pixels are evidence only" in source
