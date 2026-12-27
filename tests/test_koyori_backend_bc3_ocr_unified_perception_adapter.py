from __future__ import annotations

import json
import sys
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    run_saved_blueprint_product,
)
from automation_studio.io_transport_resources import (
    CaptureProviderDescriptor,
    CaptureProviderRegistry,
)
from automation_studio.runtime_adapters import (
    OCRBackendRegistry,
    OCRBackendStatus,
    RapidOCROnnxAdapter,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.ocr_runtime import OCRBackendResult
from automation_studio.unified_perception import (
    OCR_TEXT_OBSERVER,
    ObserverRuntimeRegistry,
    UnifiedPerceptionProfile,
    UnifiedPerceptionSceneSource,
)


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


def _screen_product_profile_payload() -> dict:
    payload = _profile_payload()
    payload["source_id"] = "bc3_ocr_product_scene"
    payload["coordinate_space"] = "screen"
    payload["capture_backend"] = {
        "provider_id": "mss_virtual_desktop",
        "enabled": True,
        "allow_real_capture": True,
        "allow_fallback": False,
        "coordinate_space": "screen",
    }
    return payload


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


def test_bc3_profile_declares_ocr_text_observer_without_new_ocr_runtime() -> None:
    profile = UnifiedPerceptionProfile.from_dict(_profile_payload())
    assert len(profile.observers) == 1
    observer = profile.observers[0]
    assert observer.observer_type == OCR_TEXT_OBSERVER
    assert observer.output.kind == "text_observation"
    assert observer.output.scene_path == "text.primary"
    assert observer.params["region"] == {"x": 8, "y": 6, "width": 40, "height": 20}
    assert observer.params["languages"] == ["eng"]

    invalid = _profile_payload()
    invalid["observers"][0]["output"]["scene_path"] = "facts.illegal_text"
    with pytest.raises(ValueError, match="text_observation scene_path"):
        UnifiedPerceptionProfile.from_dict(invalid)


def test_bc3_same_frame_ocr_enters_accepted_resolved_scenestate_with_geometry_and_provenance() -> None:
    scene, cycle, adapter, world = _observe_text_scene()
    assert world.capture_count == 1
    assert adapter.recognize_count == 1
    assert scene["fresh"] is True
    assert scene["coordinate_space"] == "window_client"

    record = scene["text"]["primary"]
    assert record["value"] == "START BUTTON"
    assert record["point"] == {"x": 28.0, "y": 16.0}
    assert record["box"] == {"x": 8.0, "y": 6.0, "width": 40.0, "height": 20.0}
    assert record["frame_id"] == scene["frame_id"]
    assert record["coordinate_space"] == "window_client"
    assert record["evidence_ids"]
    assert record["source_observer_ids"] == ["ocr_primary"]
    assert record["source_types"] == [OCR_TEXT_OBSERVER]
    assert record["source_provenance"][0]["ocr_backend_id"] == "rapidocr"
    assert record["source_provenance"][0]["ocr_backend_ok"] is True

    perception = scene["perception"]
    assert perception["scene_state_consumes_only_accepted_resolved_evidence"] is True
    accepted = [
        item
        for item in perception["resolved_evidence"]
        if item["status"] == "accepted" and item["output_kind"] == "text_observation"
    ]
    assert len(accepted) == 1
    assert accepted[0]["text_value"] == "START BUTTON"
    assert accepted[0]["frame_id"] == scene["frame_id"]
    assert len(cycle.get("published", [])) == 1
    assert len(cycle.get("claims", [])) == 1
    assert len(cycle.get("acks", [])) == 1


def test_bc3_backend_unavailable_fails_closed_without_text_fact_or_false_negative() -> None:
    scene, cycle, adapter, world = _observe_text_scene(available=False)
    assert world.capture_count == 1
    assert adapter.recognize_count == 0
    assert scene.get("text", {}) == {}
    assert cycle.get("published", []) == []
    observation = cycle["observations"][0]
    assert observation["observer_id"] == "ocr_primary"
    assert observation["matched"] is False
    assert str(observation["reason"]).startswith("ocr_backend_failed:")
    assert observation["authoritative_negative"] is False


@pytest.mark.parametrize(
    "source_id,region,values",
    [
        ("editable_number", {"x": 8, "y": 6, "width": 40, "height": 20}, ("12", "1")),
        ("menu_text", {"x": 20, "y": 8, "width": 60, "height": 32}, ("READY", "PAUSED")),
    ],
)
@pytest.mark.parametrize("provider", ["rapidocr", "rapidocr_onnxruntime"])
def test_bc3_slow_ocr_initialization_precedes_capture_and_each_new_frame_is_recognized(
    monkeypatch, source_id, region, values, provider,
) -> None:
    pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    clock = {"now": time.monotonic()}
    events = []
    first_model_inputs = {}

    class Engine:
        def __init__(self):
            events.append("initialize")
            clock["now"] += 4.0  # Model preparation exceeds the unchanged 1000ms TTL.

        def _model(self, stage, image):
            if stage not in first_model_inputs:
                events.append("prepare_" + stage)
                first_model_inputs[stage] = image.copy()
                clock["now"] += 1.4  # First model execution also exceeds TTL.

        def text_det(self, image):
            self._model("det", image)

        def text_cls(self, images):
            assert len(images) == 1
            self._model("cls", images[0])

        def recognize_txt(self, images):
            assert provider == "rapidocr"
            assert len(images) == 1
            self._model("rec", images[0])

        def text_rec(self, images):
            assert provider == "rapidocr_onnxruntime"
            assert len(images) == 1
            self._model("rec", images[0])

        def __call__(self, image, *, unclip_ratio):
            assert unclip_ratio == 1.2
            events.append("recognize")
            for stage in ("det", "cls", "rec"):
                self._model(stage, image)
            # Isolated OCR reads the current sensor pixels, never a prior result.
            text = values[int(image[0, 0, 0]) - 1]
            if provider == "rapidocr":
                return SimpleNamespace(boxes=[[[0, 0], [6, 0], [6, 6], [0, 6]]],
                                       txts=(text,), scores=(0.99,))
            return [([[0, 0], [6, 0], [6, 6], [0, 6]], text, 0.99)], None

    class World(_FrameWorld):
        def capture_frame(self, **kwargs):
            events.append("capture")
            frame = super().capture_frame(**kwargs)
            return replace(frame, data=bytes([self.capture_count]) * len(frame.data))

    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr("automation_studio.capture_backend_v2_runtime.monotonic", lambda: clock["now"])
    monkeypatch.setattr(RapidOCROnnxAdapter, "_detect_provider", staticmethod(lambda: provider))
    monkeypatch.setitem(sys.modules, provider, SimpleNamespace(RapidOCR=Engine))
    adapter = RapidOCROnnxAdapter()
    registry = OCRBackendRegistry([adapter])
    assert registry.resolve("rapidocr")[1].available
    assert registry.manifest()["available_backends"] == ["rapidocr"]
    assert events == []  # UI readiness must remain model-free.
    payload = _profile_payload()
    payload["source_id"] = source_id
    payload["observers"][0]["params"].update(region=region, match_mode="non_empty", expected_text="")
    world = World(provider_id=source_id)
    source = UnifiedPerceptionSceneSource(
        profile=payload, capture_provider=world.capture_frame, run_id=source_id,
        backend_id=source_id,
        observer_registry=ObserverRuntimeRegistry(ocr_backend_registry=registry),
    )
    try:
        prepared = ["initialize", "prepare_det", "prepare_cls", "prepare_rec"]
        assert events == prepared
        for image in first_model_inputs.values():
            assert image.shape == (region["height"], region["width"], 3)
            assert image.dtype == np.uint8 and not image.any()
        first = source.observe_scene_state()
        clock["now"] += 0.1
        second = source.observe_scene_state()
        assert events == prepared + ["capture", "recognize", "capture", "recognize"]
        assert [item["text"]["primary"]["value"] for item in (first, second)] == list(values)
        assert first["frame_id"] != second["frame_id"]
        assert first["perception"]["frame_manifest"]["source_generation"] == second["perception"]["frame_manifest"]["source_generation"]
        for scene in (first, second):
            assert scene["fresh"]
            assert scene["expires_at_ms"] - scene["observed_at_ms"] == 1000
            assert scene["expires_at_ms"] > int(clock["now"] * 1000)
        status = adapter.probe()
        assert status.environment["engine_initialization_count"] == 1
        assert status.environment["recognize_count"] == 2
        assert source.capture_session.active_lease_count == 0
    finally:
        source.close()


def test_bc3_disabled_ocr_and_ui_probe_do_not_initialize_models(monkeypatch) -> None:
    def unexpected_engine():
        pytest.fail("Disabled OCR or UI readiness initialized a model")

    monkeypatch.setattr(RapidOCROnnxAdapter, "_detect_provider", staticmethod(lambda: "rapidocr"))
    monkeypatch.setitem(sys.modules, "rapidocr", SimpleNamespace(RapidOCR=unexpected_engine))
    adapter = RapidOCROnnxAdapter()
    registry = OCRBackendRegistry([adapter])
    assert registry.manifest()["available_backends"] == ["rapidocr"]
    assert adapter.probe().environment["engine_ready"] is False
    observer = UnifiedPerceptionProfile.from_dict(_profile_payload()).observers[0]
    observer_registry = ObserverRuntimeRegistry(ocr_backend_registry=registry)
    try:
        observer_registry.prepare([replace(observer, enabled=False)])
        assert adapter.probe().environment["engine_initialization_count"] == 0
        assert adapter.probe().environment["recognize_count"] == 0
    finally:
        observer_registry.close()


@pytest.mark.parametrize("failure_stage", ["construct", "rec"])
def test_bc3_ocr_initialization_failure_has_no_fallback_or_input(monkeypatch, tmp_path, failure_stage) -> None:
    attempts = []

    class UnavailableEngine:
        def __init__(self):
            attempts.append("initialize")
            if failure_stage == "construct":
                raise RuntimeError("isolated model initialization failure")

        def text_det(self, image):
            attempts.append("det")

        def text_cls(self, images):
            attempts.append("cls")

        def recognize_txt(self, images):
            attempts.append("rec")
            raise RuntimeError("isolated first recognition model execution failure")

    monkeypatch.setattr(RapidOCROnnxAdapter, "_detect_provider", staticmethod(lambda: "rapidocr"))
    monkeypatch.setitem(sys.modules, "rapidocr", SimpleNamespace(RapidOCR=UnavailableEngine))
    adapter = RapidOCROnnxAdapter()
    fallback = _FakeOCRAdapter()
    fallback.backend_id = "tesseract_cli"
    ocr_registry = OCRBackendRegistry([adapter, fallback])
    world = _FrameWorld(coordinate_space="screen", provider_id="mss_virtual_desktop")
    capture_registry = CaptureProviderRegistry()
    capture_registry.register(CaptureProviderDescriptor(
        provider_id="mss_virtual_desktop", source_kinds=frozenset({"virtual_desktop"}),
        coordinate_spaces=frozenset({"screen"}), requires_window=False,
        factory=lambda **_kwargs: world,
    ))
    path = tmp_path / "ocr_preparation_failure.blueprint_v2.json"
    _write_downstream_blueprint(path, perception_profile=_screen_product_profile_payload(),
                                target_coordinate_space="screen")
    product = run_saved_blueprint_product(path, services=RuntimeServiceBundle(
        ocr_backend_registry=ocr_registry, capture_provider_registry=capture_registry,
        dry_run_input_requested=True,
    ), max_steps=16, skip_wait=True)
    assert attempts == (["initialize"] if failure_stage == "construct" else ["initialize", "det", "cls", "rec"])
    assert adapter._engine is None
    assert adapter.probe().environment["engine_ready"] is False
    assert adapter.probe().environment["engine_initialization_count"] == 0
    assert fallback.recognize_count == 0
    assert product.result.data_outputs["scene"]["scene_state"].get("text", {}) == {}
    assert not product.result.input_results
    assert product.service_diagnostics["capture_backend_product"]["closed"]


def _write_downstream_blueprint(
    path: Path,
    *,
    perception_profile: dict | None = None,
    target_coordinate_space: str = "window_client",
) -> None:
    project = {
        "schema": "blueprint_v2",
        "schema_version": 1,
        "name": "BC3 OCR SceneState Consumer",
        "entry_node": "scene",
        "settings": {"real_input": False, "dry_run": True},
        "nodes": [
            {
                "id": "scene",
                "spec": "orchestrator.scene_state_source",
                "title": "OCR SceneState",
                "position": {"x": 0, "y": 0},
                "params": {
                    "source_id": "bc3_scene",
                    "required_fresh": True,
                    "perception_profile": dict(perception_profile or _profile_payload()),
                },
                "enabled": True,
                "note": "",
                "ui": {},
            },
            {
                "id": "condition",
                "spec": "logic.scene_state_path_condition",
                "title": "OCR text predicate",
                "position": {"x": 240, "y": 0},
                "params": {
                    "path": "text.primary.value",
                    "operator": "contains",
                    "expected": "START",
                    "require_fresh": True,
                },
                "enabled": True,
                "note": "",
                "ui": {},
            },
            {
                "id": "record",
                "spec": "data.object_get",
                "title": "OCR structured record",
                "position": {"x": 480, "y": 0},
                "params": {
                    "path": "text.primary",
                    "missing_policy": "failure",
                    "default_value": None,
                },
                "enabled": True,
                "note": "",
                "ui": {},
            },
            {
                "id": "target",
                "spec": "target.from_structured_geometry",
                "title": "OCR geometry target",
                "position": {"x": 720, "y": 0},
                "params": {
                    "geometry_path": "box",
                    "geometry_kind": "box",
                    "anchor": "center",
                    "coordinate_space": target_coordinate_space,
                    "require_evidence": False,
                    "require_evidence_match": True,
                    "offset_x": 0,
                    "offset_y": 0,
                    "max_issue_source_frame_age_ms": 0,
                    "source_label": "bc3_ocr_scene_text",
                },
                "enabled": True,
                "note": "",
                "ui": {},
            },
        ],
        "edges": [
            {"id": "e_scene_condition", "kind": "exec", "src_node": "scene", "src_port": "success", "dst_node": "condition", "dst_port": "exec_in", "enabled": True, "label": "", "note": ""},
            {"id": "e_scene_condition_data", "kind": "data", "src_node": "scene", "src_port": "scene_state", "dst_node": "condition", "dst_port": "scene_state", "enabled": True, "label": "", "note": ""},
            {"id": "e_condition_record", "kind": "exec", "src_node": "condition", "src_port": "true", "dst_node": "record", "dst_port": "exec_in", "enabled": True, "label": "", "note": ""},
            {"id": "e_scene_record_data", "kind": "data", "src_node": "scene", "src_port": "scene_state", "dst_node": "record", "dst_port": "value", "enabled": True, "label": "", "note": ""},
            {"id": "e_record_target", "kind": "exec", "src_node": "record", "src_port": "success", "dst_node": "target", "dst_port": "exec_in", "enabled": True, "label": "", "note": ""},
            {"id": "e_record_target_data", "kind": "data", "src_node": "record", "src_port": "value", "dst_node": "target", "dst_port": "record", "enabled": True, "label": "", "note": ""},
        ],
        "resources": [],
        "meta": {},
    }
    path.write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")


def test_bc3_ocr_scene_record_is_consumable_by_existing_predicate_and_actiontarget_canonical_path(
    tmp_path: Path,
) -> None:
    scene, _cycle, _adapter, _world = _observe_text_scene()
    target_path = tmp_path / "bc3_ocr_consumer.blueprint_v2.json"
    _write_downstream_blueprint(target_path)

    product = run_saved_blueprint_product(
        target_path,
        services=RuntimeServiceBundle(
            scene_state_provider=lambda **_kwargs: {
                "ok": True,
                "scene_state": scene,
                "detail": "bc3_existing_unified_perception_scene",
            },
            dry_run_input_requested=True,
        ),
        max_steps=16,
        skip_wait=True,
    )
    assert product.result.ok is True, product.result.error
    assert product.result.visited == ["scene", "condition", "record", "target"]
    assert product.result.data_outputs["condition"]["result"] is True
    target = product.result.action_targets["target"]
    assert target["coordinate_space"] == "window_client"
    assert target["x"] == 28.0
    assert target["y"] == 16.0
    assert target["metadata"]["source_label"] == "bc3_ocr_scene_text"
    assert not product.result.input_results


def test_bc3_saved_blueprint_executes_ocr_observer_through_existing_canonical_product_path(
    tmp_path: Path,
) -> None:
    adapter = _FakeOCRAdapter()
    ocr_registry = OCRBackendRegistry([adapter])
    world = _FrameWorld(
        coordinate_space="screen",
        provider_id="mss_virtual_desktop",
    )
    capture_registry = CaptureProviderRegistry()
    capture_registry.register(
        CaptureProviderDescriptor(
            provider_id="mss_virtual_desktop",
            source_kinds=frozenset({"virtual_desktop"}),
            coordinate_spaces=frozenset({"screen"}),
            requires_window=False,
            factory=lambda **_kwargs: world,
        )
    )

    target_path = tmp_path / "bc3_ocr_canonical_product.blueprint_v2.json"
    _write_downstream_blueprint(
        target_path,
        perception_profile=_screen_product_profile_payload(),
        target_coordinate_space="screen",
    )
    product = run_saved_blueprint_product(
        target_path,
        services=RuntimeServiceBundle(
            ocr_backend_registry=ocr_registry,
            capture_provider_registry=capture_registry,
            dry_run_input_requested=True,
        ),
        max_steps=16,
        skip_wait=True,
    )
    assert product.result.ok is True, product.result.error
    assert product.result.visited == ["scene", "condition", "record", "target"]
    assert world.capture_count == 1
    assert adapter.recognize_count == 1
    scene = product.result.data_outputs["scene"]["scene_state"]
    assert scene["text"]["primary"]["value"] == "START BUTTON"
    assert scene["perception"]["scene_state_consumes_only_accepted_resolved_evidence"] is True
    assert product.result.data_outputs["condition"]["result"] is True
    target = product.result.action_targets["target"]
    assert target["coordinate_space"] == "screen"
    assert target["x"] == 28.0
    assert target["y"] == 16.0
    assert not product.result.input_results


def test_bc3_source_fence_keeps_existing_ocr_scenestate_runner_and_input_owners() -> None:
    root = Path(__file__).resolve().parents[1]
    unified = (root / "automation_studio" / "unified_perception.py").read_text(encoding="utf-8")
    product = (root / "automation_studio" / "blueprint_runtime_product.py").read_text(encoding="utf-8")
    assert "OCRBackendRegistry" in unified
    assert "crop_frame_snapshot_to_region" in unified
    assert "run_saved_blueprint_product" not in unified
    assert "InputService" not in unified
    assert "ocr_backend_registry=effective_services.ocr_backend_registry" in product
    assert "second OCR" not in unified


def test_bc3_living_checklist_has_bc2_sealed_and_bc3_active_or_sealed() -> None:
    root = Path(__file__).resolve().parents[1]
    checklist = (
        root / "TEMP_KOYORI_ORGAN_MATURITY_COMPLETION_CHECKLIST.md"
    ).read_text(encoding="utf-8")
    active, ledger = checklist.split("# Completed Ledger", 1)
    assert "## BC2 — Demonstration Visual Target Abstraction" not in active
    assert ledger.count("BC2 Demonstration Visual Target Abstraction — SEALED") == 1
    active_count = active.count("## BC3 — OCR → UnifiedPerception / SceneState Adapter")
    sealed_count = ledger.count("BC3 OCR → UnifiedPerception / SceneState Adapter — SEALED")
    assert (active_count, sealed_count) in {(1, 0), (0, 1)}
