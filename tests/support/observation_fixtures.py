"""Synthetic scene and source fixtures shared by portable observation tests."""
from __future__ import annotations

import time

from automation_studio.runtime_adapters import OCRBackendRegistry, OCRBackendStatus
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.ocr_runtime import OCRBackendResult
from automation_studio.unified_perception import (
    OCR_TEXT_OBSERVER,
    ObserverRuntimeRegistry,
    UnifiedPerceptionProfile,
    UnifiedPerceptionSceneSource,
)


def _source_id() -> dict:
    return {
        "materialization_id": "mat_test",
        "source_generation": 1,
        "backend_generation": 1,
        "device_generation": 1,
        "window_generation": 1,
        "coordinate_space": "window_client",
    }


class _FakeOCRAdapter:
    backend_id = "rapidocr"
    label = "BC3 Fake Existing OCR Backend"

    def __init__(self, *, available: bool = True, text: str = "START BUTTON") -> None:
        self.available = bool(available)
        self.text = str(text)
        self.recognize_count = 0

    def probe(self) -> OCRBackendStatus:
        return OCRBackendStatus(
            backend_id=self.backend_id,
            label=self.label,
            available=self.available,
            detail="bc3 fake existing OCR backend",
            capabilities=("text", "confidence", "words", "boxes"),
            languages=("eng",),
            error_code="" if self.available else "backend_unavailable",
        )

    def recognize(self, frame, request) -> OCRBackendResult:
        self.recognize_count += 1
        box = {
            "x": int(frame.origin_x) + 2,
            "y": int(frame.origin_y) + 3,
            "width": 18,
            "height": 8,
            "left": int(frame.origin_x) + 2,
            "top": int(frame.origin_y) + 3,
            "right": int(frame.origin_x) + 20,
            "bottom": int(frame.origin_y) + 11,
            "center_x": int(frame.origin_x) + 11,
            "center_y": int(frame.origin_y) + 7,
        }
        return OCRBackendResult(
            ok=True,
            text=self.text,
            confidence=0.97,
            lines=[self.text],
            words=[{"text": self.text, "confidence": 0.97, "box": dict(box)}],
            boxes=[dict(box)],
            backend_id=self.backend_id,
            detail="bc3 fake recognized",
            raw={"bc3_fake": True},
        )


class _FrameWorld:
    def __init__(
        self,
        *,
        coordinate_space: str = "window_client",
        provider_id: str = "bc3_frame_world",
    ) -> None:
        self.width = 96
        self.height = 48
        self.capture_count = 0
        self.coordinate_space = str(coordinate_space)
        self.provider_id = str(provider_id)

    def capture_frame(self, *, frame_id: int, region=None) -> FrameSnapshot:
        del region
        self.capture_count += 1
        return FrameSnapshot(
            width=self.width,
            height=self.height,
            pixel_format="RGB",
            data=bytes([24, 32, 40]) * (self.width * self.height),
            bytes_per_line=self.width * 3,
            frame_id=int(frame_id),
            source=self.provider_id,
            provider_id=self.provider_id,
            coordinate_space=self.coordinate_space,
            region=(0, 0, self.width, self.height),
            metadata={
                "environment_only": True,
                "scene_state_emitted": False,
                "business_orchestration": False,
            },
            captured_at_monotonic=time.monotonic(),
        )


def _profile_payload() -> dict:
    return {
        "schema_version": "unified_perception_profile_v0_2",
        "source_id": "bc3_ocr_scene",
        "coordinate_space": "window_client",
        "frame_max_age_ms": 1000,
        "event_ttl_ms": 1000,
        "state_ttl_ms": 1000,
        "minimum_confidence": 0.5,
        "observers": [
            {
                "observer_id": "ocr_primary",
                "observer_type": OCR_TEXT_OBSERVER,
                "enabled": True,
                "params": {
                    "region": {"x": 8, "y": 6, "width": 40, "height": 20},
                    "backend_id": "rapidocr",
                    "languages": "eng",
                    "match_mode": "contains",
                    "expected_text": "START",
                    "case_sensitive": False,
                    "min_confidence": 0.5,
                    "max_chars": 128,
                },
                "output": {
                    "kind": "text_observation",
                    "scene_path": "text.primary",
                },
            }
        ],
    }


def _observe_text_scene(*, available: bool = True, text: str = "START BUTTON"):
    profile = UnifiedPerceptionProfile.from_dict(_profile_payload())
    adapter = _FakeOCRAdapter(available=available, text=text)
    backend_registry = OCRBackendRegistry([adapter])
    observer_registry = ObserverRuntimeRegistry(
        ocr_backend_registry=backend_registry
    )
    world = _FrameWorld()
    source = UnifiedPerceptionSceneSource(
        profile=profile,
        capture_provider=world.capture_frame,
        run_id="bc3_ocr_unified_perception",
        backend_id="bc3_frame_world",
        observer_registry=observer_registry,
    )
    try:
        source.observe()
        diagnostics = source.diagnostics()
        scene = dict(diagnostics.get("last_scene_state", {}) or {})
        cycle = dict(diagnostics.get("last_cycle", {}) or {})
        return scene, cycle, adapter, world
    finally:
        source.close()
