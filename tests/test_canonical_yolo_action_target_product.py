from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from random import Random
from time import monotonic
from types import SimpleNamespace

import pytest
from PIL import Image

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, BlueprintV2Resource, save_blueprint_v2,
)
from automation_studio.canonical_product_run_service import (
    CanonicalProductRunRequest, preflight_canonical_product, run_canonical_product,
)
from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease
from automation_studio.runtime_adapters.yolo_backend_registry import YOLOBackendRegistry, YOLOBackendStatus
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendResult
from tests.test_b07_c05_canonical_input_execution_context import _RecordingInputExecutor
from tests.test_canonical_ocr_window_client_product import _services, _window
from tests.test_scene_entity_resources import card


WEIGHTS = b"fixture weights for isolated adapter"


class FrameProvider:
    provider_id = "wgc_window"

    def __init__(self, *, origin=(0, 0), stale=False):
        self.origin = origin
        self.stale = stale
        self.image = Image.new("RGB", (80, 60), (23, 40, 72))
        self.image.paste(Image.frombytes("RGB", (8, 6), Random(17).randbytes(8 * 6 * 3)), (31, 24))
        self.calls = []
        self.closes = 0

    def capture_frame(self, *, region=None, frame_id=1, require_fresh_frame=False):
        assert region is None
        self.calls.append(require_fresh_frame)
        return FrameSnapshot(
            width=80, height=60, pixel_format="RGB", bytes_per_line=240,
            data=self.image.tobytes(), frame_id=len(self.calls),
            captured_at_monotonic=monotonic() - (30 if self.stale else 0),
            provider_id=self.provider_id, source="isolated_frame",
            coordinate_space="window_client" if self.provider_id == "wgc_window" else "screen",
            region=(*self.origin, 80, 60), metadata={"synthetic_test": True},
        )

    def close(self, reason=""):
        self.closes += 1


class IsolatedAdapter:
    backend_id = "ultralytics"
    label = "Isolated YOLO"

    def __init__(self, *, confidence=.97, available=True, box=None):
        self.confidence = confidence
        self.available = available
        self.box = box
        self.calls = []

    def probe(self):
        return YOLOBackendStatus(self.backend_id, self.label, self.available)

    def detect(self, frame, request):
        self.calls.append((frame, request))
        detections = [] if self.confidence is None else [{
            "label": "marker", "class_id": 0, "confidence": self.confidence,
            "box": dict(zip(("x", "y", "width", "height"), self.box or (11, 9, 8, 6))),
            "coordinate_space": "region",
        }]
        return YOLOBackendResult(
            ok=True, detections=detections, backend_id=self.backend_id, model_id=request.model["path"],
        )


def _project(spec, *, space="window_client", region=(20, 15, 40, 32), class_filter=()):
    is_yolo = spec != "vision.template_match"
    payload_port = "model" if is_yolo else "template"
    probe_params = {"coordinate_space": space}
    if is_yolo:
        probe_params.update(confidence_threshold=.7, class_filter=list(class_filter))
    else:
        probe_params["threshold"] = .98
    source = {
        "schema": "capture_source_resource_v0_1", "source_id": "camera",
        "source_kind": "window_client" if space == "window_client" else "virtual_desktop",
        "coordinate_space": space, "target_role": "primary" if space == "window_client" else "",
        "roi": {"unit": "normalized", "x": 0, "y": 0, "width": 1, "height": 1},
    }
    project = BlueprintV2Project(
        name="Standalone vision target", entry_node="start",
        settings={"dry_run": True, "real_input": False, "real_perception": True},
        resources=[BlueprintV2Resource(id="source", resource_type="capture_source", value=source)],
        nodes=[
            BlueprintV2Node("start", "core.start"),
            BlueprintV2Node("capture", "resource.capture_source", params={"resource_id": "source"}),
            BlueprintV2Node("asset", "resource.yolo_model" if is_yolo else "resource.template_image",
                            params={"path": "weights.pt" if is_yolo else "marker.png"}),
            BlueprintV2Node("observe", spec, params=probe_params),
            BlueprintV2Node("target", "target.from_recognition",
                            params={"require_match": True, "coordinate_space": "source"}),
            BlueprintV2Node("click", "input.click_target", params={"button": "left"}),
            BlueprintV2Node("done", "core.log", params={"message": "clicked"}),
            BlueprintV2Node("missing", "core.fail", params={"reason": "target unavailable"}),
        ],
        edges=[
            BlueprintV2Edge("start", "exec", "start", "success", "observe", "exec_in"),
            BlueprintV2Edge("source", "resource", "capture", "capture_source", "observe", "capture_source"),
            BlueprintV2Edge("asset", "resource", "asset", payload_port, "observe", payload_port),
            BlueprintV2Edge("hit", "exec", "observe", "success", "target", "exec_in"),
            BlueprintV2Edge("miss", "exec", "observe", "failure", "target", "exec_in"),
            BlueprintV2Edge("target", "data", "observe", "result", "target", "recognition"),
            BlueprintV2Edge("target_ok", "exec", "target", "success", "click", "exec_in"),
            BlueprintV2Edge("target_missing", "exec", "target", "failure", "missing", "exec_in"),
            BlueprintV2Edge("click", "data", "target", "target", "click", "target"),
            BlueprintV2Edge("clicked", "exec", "click", "success", "done", "exec_in"),
        ],
    )
    if region is not None:
        project.nodes.append(BlueprintV2Node("region", "resource.region", params={
            **dict(zip(("x", "y", "width", "height"), region)), "space": space,
        }))
        project.edges.append(BlueprintV2Edge("roi", "resource", "region", "region", "observe", "region"))
    return project


def _run(tmp_path, provider, adapter, project, *, write_weights=True, **service_overrides):
    path = tmp_path / "probe.blueprint_v2.json"
    if write_weights:
        (tmp_path / "weights.pt").write_bytes(WEIGHTS)
    provider.image.crop((31, 24, 39, 30)).save(tmp_path / "marker.png")
    save_blueprint_v2(project, path)
    inputs = _RecordingInputExecutor()
    services = replace(
        _services(provider), input_executor=inputs,
        yolo_backend_registry=YOLOBackendRegistry([adapter]), **service_overrides,
    )
    request = CanonicalProductRunRequest(project_path=path)
    preflight = preflight_canonical_product(request, services=services)
    assert preflight["compile_ok"], preflight.get("reason")
    return run_canonical_product(request, services=services), inputs


@pytest.mark.parametrize("spec", ["vision.template_match", "vision.yolo_detect", "watcher.yolo_detect"])
def test_canonical_vision_probes_share_action_target_consumer(tmp_path, spec):
    provider, adapter = FrameProvider(), IsolatedAdapter()
    outcome, inputs = _run(tmp_path, provider, adapter, _project(spec))
    assert outcome.receipt.ok, (outcome.receipt.error, outcome.result.log_lines if outcome.result else None)
    assert outcome.receipt.unique_runner and not outcome.receipt.second_runner
    target = outcome.result.data_outputs["target"]["target"]
    assert (target["x"], target["y"], target["coordinate_space"]) == (35, 27, "window_client")
    assert [(item["x"], item["y"]) for item in inputs.calls] == [(35, 27)]
    assert provider.closes == 1
    if spec != "vision.template_match":
        frame, request = adapter.calls[0]
        assert provider.calls == [True]
        assert (frame.origin_x, frame.origin_y, frame.coordinate_space) == (20, 15, "window_client")
        assert (frame.width, frame.height, frame.source_id, frame.frame_id) == (40, 32, "camera", "1")
        assert Image.open(BytesIO(frame.png_bytes)).tobytes() == provider.image.crop((20, 15, 60, 47)).tobytes()
        assert Path(request.model["path"]) == tmp_path / "weights.pt"
        assert target["metadata"]["source_frame_manifest"]["frame_id"] == 1
        assert outcome.service_diagnostics["canonical_yolo_product"]["closed"]


@pytest.mark.parametrize("spec", ["vision.template_match", "vision.wait_template_match"])
@pytest.mark.parametrize("require_unique", [False, True])
def test_duplicate_template_candidates_keep_default_and_can_refuse_dispatch(tmp_path, spec, require_unique):
    provider = FrameProvider()
    provider.image.paste(provider.image.crop((31, 24, 39, 30)), (46, 35))
    project = _project("vision.template_match")
    observe = project.node_map()["observe"]
    observe.spec = spec
    if require_unique:
        observe.params["require_unique"] = True
    if spec == "vision.wait_template_match":
        observe.params.update(timeout=.01, interval=.003)

    outcome, inputs = _run(tmp_path, provider, IsolatedAdapter(), project)
    assert outcome.receipt.standard_compiler and outcome.receipt.unique_runner
    result = outcome.result.recognition_results["observe"]
    assert result["ambiguous_candidate_count"] == 2
    assert result["second_best_score"] == pytest.approx(1.0, abs=1e-5)
    assert result["score_margin"] == result["score"] - result["second_best_score"]
    assert result["score_margin"] == pytest.approx(0.0, abs=1e-5)
    assert result["matched"] is not require_unique
    if require_unique:
        assert not outcome.receipt.ok and not inputs.calls
        assert result["reason"] == "TEMPLATE_MATCH_AMBIGUOUS"
        assert not result["box"] and not result["point"]
        assert not outcome.result.action_targets
    else:
        assert outcome.receipt.ok
        assert [(call["x"], call["y"]) for call in inputs.calls] == [
            (result["center"]["x"], result["center"]["y"]),
        ]
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]


@pytest.mark.parametrize("confidence,class_filter", [(None, ()), (.2, ()), (.97, ("other",))])
def test_yolo_miss_cannot_issue_a_target_or_click(tmp_path, confidence, class_filter):
    provider, adapter = FrameProvider(), IsolatedAdapter(confidence=confidence)
    outcome, inputs = _run(tmp_path, provider, adapter, _project("vision.yolo_detect", class_filter=class_filter))
    assert not outcome.receipt.ok
    assert outcome.result.recognition_results["observe"]["matched"] is False
    assert not outcome.result.data_outputs["target"].get("target")
    assert not inputs.calls
    assert provider.closes == 1
    assert outcome.service_diagnostics["canonical_yolo_product"]["closed"]
    assert outcome.receipt.terminal_cleanup_receipt["cleanup_complete"]
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]


@pytest.mark.parametrize("defect,expected", [
    ("missing_weights", "YOLO_RUNTIME_MODEL_NOT_FOUND"),
    ("outside_weights", "YOLO_RUNTIME_MODEL_PATH_OUTSIDE_BLUEPRINT"),
    ("backend_unavailable", "CANONICAL_YOLO_BACKEND_UNAVAILABLE"),
    ("old_frame", "CANONICAL_YOLO_STALE_CAPTURE"),
    ("outside_box", "YOLO_DETECTION_OUTSIDE_CAPTURE"),
])
def test_yolo_product_rejects_unusable_models_backends_and_evidence(tmp_path, defect, expected):
    provider = FrameProvider(stale=defect == "old_frame")
    adapter = IsolatedAdapter(available=defect != "backend_unavailable",
                              box=(39, 9, 8, 6) if defect == "outside_box" else None)
    project = _project("vision.yolo_detect")
    if defect == "outside_weights":
        project.node_map()["asset"].params["path"] = "../outside.pt"
    outcome, inputs = _run(tmp_path, provider, adapter, project, write_weights=defect != "missing_weights")
    assert not outcome.receipt.ok
    assert not inputs.calls
    if defect in {"old_frame", "outside_box"}:
        assert any(expected in step.detail for step in outcome.result.trace)
        assert not outcome.result.recognition_results["observe"]["matched"]
        assert provider.closes == 1
    else:
        assert expected in outcome.receipt.error
        assert not outcome.receipt.runner_started
        assert not provider.calls


def test_yolo_full_screen_frame_preserves_negative_physical_origin(tmp_path):
    provider, adapter = FrameProvider(origin=(-100, -50)), IsolatedAdapter(box=(31, 24, 8, 6))
    provider.provider_id = "screen_mss_headless"
    project = _project("vision.yolo_detect", space="screen", region=None)
    outcome, inputs = _run(tmp_path, provider, adapter, project, mss_capture_provider=provider)
    assert outcome.receipt.ok, outcome.receipt.error
    frame = adapter.calls[0][0]
    assert (frame.origin_x, frame.origin_y, frame.width, frame.height) == (-100, -50, 80, 60)
    assert [(call["x"], call["y"]) for call in inputs.calls] == [(-65, -23)]


@pytest.mark.parametrize("status,hash_matches", [("approved", True), ("approved", False), ("draft", True)])
def test_yolo_model_resource_requires_approved_exact_artifact(tmp_path, status, hash_matches):
    provider, adapter = FrameProvider(), IsolatedAdapter()
    project = _project("vision.yolo_detect")
    model_id = "model_resource:isolated_marker"
    project.node_map()["asset"].params = {"resource_id": "yolo_reference"}
    project.resources.extend([
        BlueprintV2Resource(id="yolo_reference", resource_type="yolo_model",
                            value={"model_resource_id": model_id}),
        BlueprintV2Resource(id="metadata", resource_type="model_resource", value={
            "schema": "model_resource_metadata_v0_1", "model_resource_id": model_id,
            "model_role": "role_specific_perception", "resource_revision": "rev-1",
            "scope": {"project_id": "fixture", "scene_id": "marker"},
            "approval_status": status, "approval_source": "saved_explicit_metadata",
            "compatible_observer_types": ["yolo_detect"],
            "artifact_descriptor": {
                "kind": "yolo_local_artifact_v0_1", "path": "weights.pt",
                "sha256": sha256(WEIGHTS if hash_matches else b"other").hexdigest(),
                "backend_id": "ultralytics", "device": "cpu", "class_map": {"0": 0},
            },
        }),
    ])
    outcome, inputs = _run(tmp_path, provider, adapter, project)
    if status == "approved" and hash_matches:
        assert outcome.receipt.ok, outcome.receipt.error
        assert adapter.calls[0][1].model["device"] == "cpu"
        assert len(inputs.calls) == 1
    else:
        assert not outcome.receipt.runner_started
        assert ("must be approved" if status == "draft" else "ARTIFACT_HASH_MISMATCH") in outcome.receipt.error
        assert not provider.calls and not inputs.calls


def test_yolo_uses_run_capture_provider_and_leaves_cleanup_to_its_owner(tmp_path):
    provider, adapter = FrameProvider(), IsolatedAdapter()
    project = _project("vision.yolo_detect")
    project.resources.append(BlueprintV2Resource(id="transport", resource_type="capture_transport", value={
        "schema": "capture_transport_resource_v0_1", "transport_id": "fixture.capture",
        "provider_id": "wgc_window", "enabled": True, "allow_real_capture": True,
        "fallback_policy": "none", "settings": {},
    }))
    project.resources.append(card("avatar", "player", "color", red=23, green=40, blue=72))
    project.nodes.extend([
        BlueprintV2Node("transport", "resource.capture_transport", params={"resource_id": "transport"}),
        BlueprintV2Node("avatar", "resource.scene_entity", params={"resource_id": "avatar"}),
        BlueprintV2Node("scene", "orchestrator.scene_state_source",
                        params={"perception_profile": {"coordinate_space": "window_client"}}),
    ])
    project.edges = [edge for edge in project.edges if edge.id != "start"] + [
        BlueprintV2Edge("start_scene", "exec", "start", "success", "scene", "exec_in"),
        BlueprintV2Edge("scene_probe", "exec", "scene", "success", "observe", "exec_in"),
        BlueprintV2Edge("scene_camera", "resource", "capture", "capture_source", "scene", "capture_source"),
        BlueprintV2Edge("scene_transport", "resource", "transport", "capture_transport", "scene", "capture_transport"),
        BlueprintV2Edge("scene_entity", "resource", "avatar", "scene_entity", "scene", "scene_entities"),
    ]
    # The configured client bounds match the isolated WGC frame dimensions.
    window = _window()
    rect = replace(window.client_rect, right=window.client_rect.left + 80, bottom=window.client_rect.top + 60)
    window = replace(window, client_rect=rect)
    lease = ResolvedRuntimeWindowLease(
        lease_id="window.lease:camera", profile_id="window.target:camera", profile_content_hash="fixture",
        binding_generation=1, window_generation=1, resolved_at_ms=1, resolved_hwnd=window.hwnd,
        process_id=window.process_id, current_title=window.title, window_class=window.class_name,
        process_executable=window.process_executable,
    )
    outcome, inputs = _run(tmp_path, provider, adapter, project,
                           window_target_lease_provider=lambda role: lease,
                           window_target_lease_validator=lambda incoming: window if incoming == lease else None,
                           capture_window_service=SimpleNamespace(window_info=lambda hwnd: window))
    assert outcome.receipt.ok, (outcome.receipt.error, outcome.result.log_lines if outcome.result else None)
    diagnostic = outcome.service_diagnostics["canonical_yolo_product"]
    assert diagnostic["shared_capture"] and diagnostic["owned_capture_provider_count"] == 0
    assert diagnostic["closed"]
    assert len(provider.calls) >= 2 and provider.calls[-1]
    assert provider.closes == 1
    assert len(inputs.calls) == 1
