"""Real CPU ONNX graphs, synthetic pixels, no downloads or training dependencies."""
from __future__ import annotations

import builtins
from dataclasses import replace
import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort
import pytest

from automation_studio.runtime_adapters.yolo_backend_registry import (
    OnnxRuntimeYOLOAdapter, YOLOBackendRegistry, YOLOImageFrame,
)
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendRequest, build_yolo_recognition_result


# Only varint and length-delimited fields from onnx/onnx.proto are needed for
# this two-op graph. This keeps the training/export package out of the CI venv.
def _varint(n):
    return bytes([n]) if n < 128 else bytes([128 | (n & 127)]) + _varint(n >> 7)


def _field(tag, value):
    if isinstance(value, int):
        return _varint(tag << 3) + _varint(value)
    raw = value.encode() if isinstance(value, str) else value
    return _varint(tag << 3 | 2) + _varint(len(raw)) + raw


def _tensor_info(name, shape):
    dims = b"".join(_field(1, _field(1, int(n))) for n in shape)
    return _field(1, name) + _field(2, _field(1, _field(1, 1) + _field(2, dims)))


_ROWS = [
    [32, 32, 16, 8, .9, .02], [33, 32, 16, 8, .81, .02],  # same object
    [32, 32, 16, 8, .05, .8], [50, 32, 8, 8, .3, .1],    # second class and below threshold
]


def _detector(path, *, rows=_ROWS, shape=(1, 3, 64, 64), transpose=True, names=True):
    """Create a real ModelProto. The brightest input sample scales all predictions."""
    array = np.asarray(rows, dtype="<f4")
    output = (array.T if transpose else array)[None]
    f = _field
    boxes = (b"".join(f(1, int(d)) for d in output.shape) + f(2, 1)
             + f(8, "boxes") + f(9, output.tobytes()))
    reduce = (f(1, "image") + f(2, "peak") + f(4, "ReduceMax")
              + f(5, f(1, "keepdims") + f(3, 0) + f(20, 2)))
    mul = f(1, "boxes") + f(1, "peak") + f(2, "detections") + f(4, "Mul")
    graph = (f(1, reduce) + f(1, mul) + f(2, "detector") + f(5, boxes)
             + f(11, _tensor_info("image", shape)) + f(12, _tensor_info("detections", output.shape)))
    model = f(1, 8) + f(7, graph) + f(8, f(2, 13))
    if names:
        model += f(14, f(1, "names") + f(2, "{0: 'pilot', 1: 'hazard'}"))
    path.write_bytes(model)
    return path


def _request(path, **options):
    return YOLOBackendRequest(
        node_id="camera", backend_id="onnx_yolo", model={"path": str(path), **options},
        region={"x": -180, "y": 20, "width": 128, "height": 64}, capture_source={},
        confidence_threshold=.5, iou_threshold=.45, class_filter=(), max_detections=10,
        selection_mode="best_confidence", coordinate_space="screen",
    )


def _frame(brightness=255):
    ok, png = cv2.imencode(".png", np.full((64, 128, 3), brightness, dtype=np.uint8))
    assert ok
    return YOLOImageFrame(png.tobytes(), 128, 64, frame_id="capture-1")


@pytest.fixture(autouse=True)
def _no_optional_imports(monkeypatch):
    original = builtins.__import__
    def checked(name, *args, **kwargs):
        if name.split(".")[0] in {"ultralytics", "torch"}:
            pytest.fail(f"ONNX must not import {name}")
        return original(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", checked)


def test_real_cpu_letterbox_roi_nms_class_filters_and_cached_session(tmp_path, monkeypatch):
    request = _request(_detector(tmp_path / "a.onnx"))
    calls = []
    monkeypatch.setattr("automation_studio.device_health_admission.require_device_health_admission",
                        lambda **kw: calls.append(kw))
    registry = YOLOBackendRegistry()
    first = registry.execute("auto", _frame(), request)
    assert first.ok, first.detail
    assert first.backend_id == "onnx_yolo" and first.raw["provider"] == "CPUExecutionProvider"
    assert first.raw["image_persisted"] is False and first.raw["model_cache_hit"] is False
    assert [item["label"] for item in first.detections] == ["pilot", "hazard"]
    assert first.detections[0]["box"] == dict(x=48, y=24, width=32, height=16)
    assert build_yolo_recognition_result(request, first)["point"] == {"x": -116, "y": 52}
    for label in ("1", "hazard"):
        selected = registry.execute("onnx_yolo", _frame(), replace(request, class_filter=(label,)))
        assert [d["class_id"] for d in selected.detections] == [1]
        assert selected.raw["model_cache_hit"] and selected.raw["model_load_count"] == 1
    dark = registry.execute("auto", _frame(0), request)
    assert dark.ok and not dark.detections
    assert calls == [dict(workload="model_materialization", device="cpu")]
    assert [p.name for p in tmp_path.iterdir()] == ["a.onnx"]


def test_objectness_explicit_names_and_bounded_eviction(tmp_path):
    adapter = OnnxRuntimeYOLOAdapter(model_cache_limit=1)
    registry = YOLOBackendRegistry([adapter])
    for count, filename in enumerate(("one.onnx", "two.onnx", "one.onnx"), 1):
        path = tmp_path / filename
        if count < 3:
            _detector(path, names=False, transpose=False,
                      rows=[[24, 30, 8, 4, .8, .9, .2], [12, 30, 4, 4, .1, .95, .2]])
        result = registry.execute("auto", _frame(), _request(path, class_names={"0": "human", "1": "sign"}))
        assert result.ok, result.detail
        assert result.raw["cache_size"] == 1 and result.raw["model_load_count"] == count
        assert len(result.detections) == 1 and result.detections[0]["label"] == "human"
        assert result.detections[0]["confidence"] == pytest.approx(.72)


@pytest.mark.parametrize("case,reason", [
    ("absent", "model_not_found"), ("extension", "LOCAL_ONNX_REQUIRED"),
    ("corrupt", "LOAD_FAILED"), ("rank", "INPUT_SHAPE_INVALID"), ("channels", "INPUT_SHAPE_INVALID"),
    ("bad_output", "OUTPUT_SHAPE_INVALID"), ("no_names", "CLASS_NAMES_REQUIRED"),
    ("cuda", "DEVICE_UNAVAILABLE"), ("dml", "DEVICE_UNAVAILABLE"), ("hash", "MODEL_HASH_MISMATCH"),
    ("nonfinite", "INVALID_PREDICTIONS"),
])
def test_invalid_model_and_unavailable_provider_fail_closed(tmp_path, case, reason, monkeypatch):
    path = tmp_path / ("file.pt" if case == "extension" else "file.onnx")
    monkeypatch.setattr(ort, "get_available_providers", lambda: ["CPUExecutionProvider"])
    options = {}
    if case == "corrupt":
        path.write_bytes(b"not an ONNX graph")
    elif case != "absent":
        if case == "bad_output":
            options["rows"] = [[4, 3, 2, 1]]
        if case == "nonfinite":
            options["rows"] = [[4, 3, 2, 1, float("nan"), .1]]
        if case in ("rank", "channels"):
            options["shape"] = (1, 64, 64) if case == "rank" else (1, 1, 64, 64)
        _detector(path, names=case != "no_names", **options)
    request = _request(path, device=case if case in ("cuda", "dml") else "cpu",
                       sha256="a" * 64 if case == "hash" else "")
    result = YOLOBackendRegistry().execute("onnx_yolo", _frame(), request)
    assert not result.ok and not result.detections and reason in result.detail, result.detail


@pytest.mark.parametrize("path", ["https://example.invalid/file.onnx", r"\\remote\share\file.onnx"])
def test_remote_models_rejected_before_filesystem_access(path, monkeypatch):
    monkeypatch.setattr(Path, "is_file", lambda *_: pytest.fail("remote path reached the filesystem"))
    result = YOLOBackendRegistry().execute("auto", _frame(), _request(path))
    assert not result.ok and result.raw["error_code"] == "model_required"


def test_accelerator_listed_but_session_fell_back_to_cpu_is_rejected(tmp_path, monkeypatch):
    path = _detector(tmp_path / "cpu_only.onnx")
    cpu = ort.InferenceSession(path.read_bytes(), providers=["CPUExecutionProvider"])
    monkeypatch.setattr(ort, "get_available_providers", lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"])

    def fallback(data, *, sess_options, providers):
        assert providers == ["CUDAExecutionProvider"]
        return cpu

    monkeypatch.setattr(ort, "InferenceSession", fallback)
    result = YOLOBackendRegistry().execute("auto", _frame(), _request(path, device="cuda"))
    assert not result.ok and "PROVIDER_NOT_ACTIVE:CUDAExecutionProvider" in result.detail


def test_rgb_letterbox_matches_png_for_odd_aspect_ratio(tmp_path, monkeypatch):
    path = _detector(tmp_path / "color.onnx", names=False)
    # A unit red peak preserves the fixture boxes and makes channel order observable.
    rgb = np.full((47, 119, 3), [255, 123, 10], dtype=np.uint8)
    ok, png = cv2.imencode(".png", rgb[:, :, ::-1])
    assert ok
    frame = YOLOImageFrame(png.tobytes(), 119, 47, frame_id="rgb")
    original_run = ort.InferenceSession.run
    tensors = []

    def trace(self, outputs, inputs):
        tensors.append(inputs["image"])
        return original_run(self, outputs, inputs)

    monkeypatch.setattr(ort.InferenceSession, "run", trace)
    registry = YOLOBackendRegistry()
    png_result = registry.execute("auto", frame, _request(path, labels=["pilot", "hazard"]))
    assert png_result.ok, png_result.detail
    session = OnnxRuntimeYOLOAdapter.open_session(path, device="cpu", sha256="", class_names=["pilot", "hazard"])
    raw_result = session.detect_rgb(rgb.tobytes(), width=119, height=47, frame_id="rgb",
                                    confidence_threshold=.5, iou_threshold=.45, max_detections=10, class_filter=())
    session.close()
    assert raw_result.detections == png_result.detections
    np.testing.assert_array_equal(*tensors)
    np.testing.assert_allclose(tensors[0][0, :, 32, 32], rgb[0, 0] / 255)
    np.testing.assert_allclose(tensors[0][0, :, 0, 0], 114 / 255)
    assert raw_result.detections[0]["box"] == dict(x=45, y=17, width=29, height=15)


def test_standalone_onnx_node_to_target_uses_capture_memory(tmp_path, monkeypatch):
    from tests.test_canonical_yolo_action_target_product import FrameProvider, _project, _run
    provider = FrameProvider()
    provider.image.paste((255, 255, 255), (0, 0, 80, 60))
    project = _project("vision.yolo_detect", class_filter=["pilot"])
    path = _detector(tmp_path / "model.onnx")
    next(n for n in project.nodes if n.id == "asset").params["path"] = path.name
    monkeypatch.setattr("automation_studio.canonical_yolo_product.frame_snapshot_to_png_bytes",
                        lambda *_: pytest.fail("ONNX must not encode the captured ROI as PNG"))
    run, inputs = _run(tmp_path, provider, OnnxRuntimeYOLOAdapter(), project, write_weights=False)
    assert run.receipt.ok and run.receipt.unique_runner, run.receipt.error
    target = run.result.data_outputs["target"]["target"]
    assert (target["x"], target["y"], target["coordinate_space"]) == (40, 31, "window_client")
    assert len(inputs.calls) == 1


def test_onnx_prelabels_use_declared_names_and_remain_review_proposals(tmp_path):
    from automation_studio.model_prelabeling import ModelPrelabelingSession, PrelabelParameters
    from tests.test_layer5e_yolo_prelabeling import _make_session

    store, original, blueprint, model_id, _ = _make_session(tmp_path)
    detector = _detector(blueprint.parent / "training.onnx", names=False)
    document = json.loads(blueprint.read_text(encoding="utf-8"))
    descriptor = document["resources"][0]["value"]["artifact_descriptor"]
    descriptor.update(backend_id="onnx_yolo", path=detector.name, class_names=["actor", "object"],
                      sha256=hashlib.sha256(detector.read_bytes()).hexdigest())
    blueprint.write_text(json.dumps(document), encoding="utf-8")
    session = ModelPrelabelingSession(store.root, blueprint, model_id)
    batch = session.generate(parameters=PrelabelParameters(max_frames=2, confidence_threshold=.5))
    assert batch.frame_count == batch.inference_count == 2
    assert [proposal.model_label for proposal in batch.proposals] == ["actor", "actor"]
    assert batch.unmapped_detection_count == 2
    after = store.load()
    assert (after.revision, after.annotations) == (original.revision, original.annotations)


def _observer_project(root):
    template = Path("examples/reactive_approved_yolo_runtime_layer6a.blueprint_v2.json")
    document = json.loads(template.read_text(encoding="utf-8"))
    resources = {item["resource_type"]: item["value"] for item in document["resources"]}
    path = _detector(root / "arena.onnx")
    resources["model_resource"]["artifact_descriptor"].update(
        path=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        backend_id="onnx_yolo", class_map={"0": 10, "1": 11},
    )
    profile = resources["observer_profile"]
    binding = profile.pop("model_binding")
    profile["model_bindings"] = []
    profile["observers"] = []
    for index, role in enumerate(("player", "hazard")):
        profile["model_bindings"].append({**binding, "observer_id": role})
        profile["observers"].append({
            "observer_id": role, "observer_type": "yolo_detect", "enabled": True,
            "params": {"confidence_threshold": .5, "iou_threshold": .45, "max_detections": 4,
                       "class_filter": [index]},
            "output": {"kind": "entity_position", "entity_role": role, "entity_id": role},
        })
    document["nodes"] = [n for n in document["nodes"] if n["id"] in {"start", "scene_source"}]
    document["nodes"].extend([
        {"id": "evade", "spec": "target.hazard_evasion_from_scene_state", "params": {}},
        {"id": "end", "spec": "core.log", "params": {"message": "evade"}},
    ])
    document["edges"] = [
        dict(id=key, kind=kind, src_node=src, src_port=out, dst_node=dest, dst_port=port)
        for key, kind, src, out, dest, port in [
            ("begin", "exec", "start", "success", "scene_source", "exec_in"),
            ("check", "exec", "scene_source", "success", "evade", "exec_in"),
            ("scene", "data", "scene_source", "scene_state", "evade", "scene_state"),
            ("danger", "exec", "evade", "evade_hazard", "end", "exec_in"),
        ]
    ]
    project = root / "arena.blueprint_v2.json"
    project.write_text(json.dumps(document), encoding="utf-8")
    return project


def test_approved_onnx_observers_to_scenestate_and_runner_evasion(tmp_path, monkeypatch):
    from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, run_saved_blueprint_product
    from automation_studio.generic_capture_source_window_binding_v4246 import _StaticProvider, _WindowService, _toy_window
    from tests.support.runtime_model_admission import admit_all_ready_runtime_model_bindings

    project = _observer_project(tmp_path)
    title = "Automation Studio V4.253 Approved Model Runtime Toy"
    provider = _StaticProvider("mss_window_client", width=16, height=16, rgb=bytes((0, 255, 0)) * 256)
    service = _WindowService([_toy_window(width=16, height=16, title=title, hwnd=6601)])
    monkeypatch.setattr("automation_studio.capture_backend_product.create_explicit_mss_provider",
                        lambda *a, **kw: provider)
    assert len(admit_all_ready_runtime_model_bindings(project)) == 2
    run = run_saved_blueprint_product(
        project, services=RuntimeServiceBundle(capture_window_service=service),
        execution_settings={"real_input": False, "dry_run": True}, skip_wait=True,
    )
    assert run.result.ok, run.result.log_lines
    model = run.service_diagnostics["approved_model_runtime"]
    assert not model["persistent_isolated_worker"] and model["model_load_count"] == 1
    assert model["inference_count"] == 2
    assert not model["runner_authority"] and not model["input_authority"]
    state = run.service_diagnostics["capture_backend_product"]["perception"]["last_scene_state"]
    assert {e["role"] for e in state["entities"] if e["visible"] and e["evidence_ids"]} == {"player", "hazard"}
    decision = run.result.data_outputs["evade"]
    assert decision["in_hazard"] and decision["decision"] == "EVADE_HAZARD"
    assert model["runtime_model_admission_enforced"] and len(model["runtime_admissions"]) == 2


@pytest.mark.parametrize("tamper", [False, True])
def test_admission_and_artifact_checks_precede_onnx_creation(tmp_path, monkeypatch, tamper):
    from automation_studio.approved_model_runtime_product import (
        ApprovedModelRuntimeError, MODEL_RUNTIME_ADMISSION_REQUIRED, MODEL_RUNTIME_ARTIFACT_HASH_MISMATCH,
    )
    from automation_studio.blueprint_runtime_product import run_saved_blueprint_product
    from tests.support.runtime_model_admission import admit_all_ready_runtime_model_bindings

    project = _observer_project(tmp_path)
    monkeypatch.setattr(ort, "InferenceSession", lambda *a, **kw: pytest.fail("unapproved model opened"))
    if tamper:
        admit_all_ready_runtime_model_bindings(project)
        (tmp_path / "arena.onnx").write_bytes(b"changed")
    with pytest.raises(ApprovedModelRuntimeError) as exc:
        run_saved_blueprint_product(project, max_steps=1, skip_wait=True)
    assert exc.value.code == (MODEL_RUNTIME_ARTIFACT_HASH_MISMATCH if tamper else MODEL_RUNTIME_ADMISSION_REQUIRED)


def test_device_health_can_block_onnx_before_session_creation(tmp_path, monkeypatch):
    from automation_studio.device_health_admission import DeviceHealthAdmissionError

    def reject(**kwargs):
        raise DeviceHealthAdmissionError({"reason": "HEALTH_BLOCKED"})

    monkeypatch.setattr("automation_studio.device_health_admission.require_device_health_admission", reject)
    monkeypatch.setattr(ort, "InferenceSession", lambda *a, **kw: pytest.fail("device gate bypassed"))
    request = _request(_detector(tmp_path / "a.onnx"))
    result = YOLOBackendRegistry().execute("auto", _frame(), request)
    assert not result.ok and not result.detections and "HEALTH_BLOCKED" in result.detail
