from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from automation_studio.approved_model_runtime_product import (
    MODEL_RUNTIME_ARTIFACT_HASH_MISMATCH,
    MODEL_RUNTIME_ADMISSION_BINDING_NOT_READY,
    ApprovedModelRuntimeError,
)
from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_saved_blueprint_product,
)
from automation_studio.generic_capture_source_window_binding_v4246 import _StaticProvider, _WindowService, _toy_window
from automation_studio.model_resource_registry import MODEL_RESOURCE_NOT_APPROVED, ModelResourceContractError
from automation_studio.persistent_yolo_inference import PersistentUltralyticsYOLOSession
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendResult
from automation_studio.unified_perception import DeclarativeObserverProfile, YOLO_DETECT_OBSERVER
from tests.support.runtime_model_admission import admit_all_ready_runtime_model_bindings

FIXTURE = Path("examples/reactive_approved_yolo_runtime_layer6a.blueprint_v2.json")
ARTIFACT = Path("examples/models/layer6a_fake_yolo.pt")
TOY_TITLE = "Automation Studio V4.253 Approved Model Runtime Toy"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows named mapping reader")
def test_worker_attaches_a_read_only_view_of_the_host_mapping(monkeypatch):
    from multiprocessing import shared_memory
    import mmap

    from training_workers.ultralytics_yolo_persistent_worker import _WindowsSharedFrame

    segment = shared_memory.SharedMemory(create=True, size=6)
    segment.buf[:6] = bytes(range(6))

    def reject_mmap_reopen(*args, **kwargs):
        pytest.fail("The worker must read the existing view without reopening the named mmap")

    try:
        monkeypatch.setattr(mmap, "mmap", reject_mmap_reopen)
        view = _WindowsSharedFrame(segment.name)
        try:
            assert view.size >= 6 and view.buf.readonly
            assert view.buf[:6].tobytes() == bytes(range(6))
            segment.buf[0] = 12
            assert view.buf[:1].tobytes() == b"\x0c"
        finally:
            view.close()
    finally:
        segment.close()
        segment.unlink()


def _copy_fixture(root: Path) -> Path:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    # RM2 runtime consumption requires an exact observer slot.  Migrate this
    # historical runtime fixture from singular model_binding to the current
    # model_bindings[] shape without changing the underlying model capability.
    profile = next(item for item in payload["resources"] if item["resource_type"] == "observer_profile")
    value = profile["value"]
    legacy = dict(value.pop("model_binding"))
    value["model_bindings"] = [{"observer_id": value["observers"][0]["observer_id"], **legacy}]
    models = root / "models"
    models.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ARTIFACT, models / ARTIFACT.name)
    out = root / "project.blueprint_v2.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out


def _fake_worker_script(path: Path) -> Path:
    code = r'''
import hashlib,json,sys
READY='AUTOMATION_STUDIO_PERSISTENT_YOLO_READY_JSON='
RESULT='AUTOMATION_STUDIO_PERSISTENT_YOLO_RESULT_JSON='
init=json.loads(sys.stdin.readline())
model_path=init['model_path']
h=hashlib.sha256(open(model_path,'rb').read()).hexdigest()
print(READY+json.dumps({'schema':'ultralytics_yolo_persistent_ready_v0_1','ok':True,'metadata':{'model_sha256':h,'device':'cpu','cuda_available':False,'model_load_count':1,'auto_download':False}}),flush=True)
count=0
for line in sys.stdin:
    req=json.loads(line); rid=req.get('request_id','')
    if req.get('schema')=='ultralytics_yolo_persistent_shutdown_v0_1':
        print(RESULT+json.dumps({'schema':'ultralytics_yolo_persistent_result_v0_1','ok':True,'request_id':rid,'terminal':True,'metadata':{'infer_count':count,'model_load_count':1}}),flush=True); break
    count+=1
    print(RESULT+json.dumps({'schema':'ultralytics_yolo_persistent_result_v0_1','ok':True,'request_id':rid,'terminal':False,'detections':[{'label':'target','class_id':0,'confidence':0.9,'box':{'x':2,'y':3,'width':5,'height':6},'coordinate_space':'region'}],'metadata':{'model_sha256':h,'model_load_count':1,'infer_count':count,'inference_ms':1.25,'device':'cpu'}}),flush=True)
'''
    path.write_text(code, encoding="utf-8")
    return path


def test_persistent_host_starts_once_loads_once_and_serves_repeated_requests(tmp_path: Path):
    model = tmp_path / "model.pt"
    model.write_bytes(b"layer6a-persistent-model")
    sha = hashlib.sha256(model.read_bytes()).hexdigest()
    worker = _fake_worker_script(tmp_path / "fake_worker.py")
    session = PersistentUltralyticsYOLOSession(
        model_path=model,
        model_sha256=sha,
        device="cpu",
        training_python=sys.executable,
        project_root=tmp_path,
        worker_path_override=worker,
        startup_timeout_seconds=5,
        request_timeout_seconds=5,
    )
    try:
        for index in range(3):
            result = session.detect_rgb(bytes([1, 2, 3]) * 64, width=8, height=8, frame_id=f"frame-{index}")
            assert result.ok and len(result.detections) == 1
        summary = session.summary()
        assert summary["process_start_count"] == 1
        assert summary["model_load_count"] == 1
        assert summary["request_count"] == 3
        assert summary["worker_reverified_model_hash"] is True
        assert summary["worker_alive"] is True
    finally:
        session.close()
    assert session.summary()["closed"] is True



def test_real_persistent_smoke_rgb_payload_uses_existing_unicode_opencv_service(tmp_path: Path, monkeypatch):
    import types
    import automation_studio.services.opencv_image_io as image_io
    from automation_studio.layer6a_real_persistent_yolo_host_smoke import _rgb_payload

    class _FakeImage:
        shape = (3, 4, 3)
        def tobytes(self):
            return b"rgb" * 12

    fake_cv2 = types.ModuleType("cv2")
    fake_cv2.IMREAD_COLOR = 1
    fake_cv2.COLOR_BGR2RGB = 4
    fake_cv2.cvtColor = lambda image, code: image
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2)
    monkeypatch.setattr(image_io, "decode_cv_image_file", lambda path, **kwargs: _FakeImage())

    payload, width, height = _rgb_payload(tmp_path / "frame.png")
    assert payload == b"rgb" * 12
    assert (width, height) == (4, 3)

def test_yolo_observer_profile_is_typed_and_contains_no_runtime_model_secret():
    profile = DeclarativeObserverProfile.from_dict({
        "observer_id": "yolo",
        "observer_type": YOLO_DETECT_OBSERVER,
        "params": {"confidence_threshold": 0.3, "iou_threshold": 0.4, "max_detections": 12, "class_filter": [2, 0, 2]},
        "output": {"kind": "entity_position", "entity_role": "target", "entity_id": "target"},
    })
    assert profile.params["class_filter"] == [0, 2]
    with pytest.raises(ValueError, match="runtime/model secrets"):
        DeclarativeObserverProfile.from_dict({
            "observer_id": "bad", "observer_type": YOLO_DETECT_OBSERVER,
            "params": {"model_path": "bad.pt"},
            "output": {"kind": "entity_position", "entity_role": "target"},
        })


class _FakePersistentSession:
    instances: list["_FakePersistentSession"] = []

    def __init__(self, *, model_path, model_sha256, device="auto", project_root=None, **_kwargs):
        self.model_path = Path(model_path)
        self.model_sha256 = str(model_sha256)
        self.device = str(device)
        self.request_count = 0
        self.closed = False
        self.__class__.instances.append(self)

    def detect_rgb(self, _payload: bytes, **_kwargs) -> YOLOBackendResult:
        self.request_count += 1
        return YOLOBackendResult(
            ok=True,
            detections=[
                {"label": "target", "class_id": 0, "confidence": 0.91, "box": {"x": 2, "y": 3, "width": 5, "height": 6}},
                {"label": "target", "class_id": 0, "confidence": 0.87, "box": {"x": 9, "y": 8, "width": 4, "height": 5}},
            ],
            backend_id="ultralytics",
            model_id=str(self.model_path),
            detail="fake persistent session",
            raw={"model_load_count": 1, "process_start_count": 1},
        )

    def close(self):
        self.closed = True

    def summary(self):
        return {
            "process_start_count": 1,
            "model_load_count": 1,
            "request_count": self.request_count,
            "worker_reverified_model_hash": True,
            "worker_alive": not self.closed,
            "closed": self.closed,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "capture_session_authority": False,
            "model_approval_authority": False,
            "automatic_model_promotion": False,
        }


def test_approved_yolo_uses_canonical_capture_observer_detectionbus_scenestate_path(tmp_path: Path, monkeypatch):
    project = _copy_fixture(tmp_path)
    admit_all_ready_runtime_model_bindings(project, reason="Layer6A historical runtime fixture explicit admission")
    provider = _StaticProvider("mss_window_client", width=16, height=16, rgb=bytes((0, 255, 0)) * 256)
    service = _WindowService([_toy_window(width=16, height=16, title=TOY_TITLE, hwnd=6601)])
    import automation_studio.approved_model_runtime_product as model_module
    _FakePersistentSession.instances.clear()
    monkeypatch.setattr(model_module, "PersistentUltralyticsYOLOSession", _FakePersistentSession)
    with patch("automation_studio.capture_backend_product.create_explicit_mss_provider", return_value=provider):
        run = run_saved_blueprint_product(
            project,
            services=RuntimeServiceBundle(capture_window_service=service),
            execution_settings={"real_input": False, "dry_run": True},
            max_steps=5000,
            run_timeout_ms=30000,
            skip_wait=True,
        )
    model = dict(run.service_diagnostics.get("approved_model_runtime", {}) or {})
    perception = dict(run.service_diagnostics.get("capture_backend_product", {}).get("perception", {}) or {})
    cycle = dict(perception.get("last_cycle", {}) or {})
    scene = dict(perception.get("last_scene_state", {}) or {})
    assert run.result.ok
    assert model["persistent_isolated_worker"] is True
    assert model["process_start_count"] == 1 and model["model_load_count"] == 1
    assert model["inference_count"] >= 1 and model["detection_count"] >= 2
    assert cycle.get("published") and cycle.get("resolved_evidence")
    # The current SceneState exposes observed entities and a separate, fail-closed
    # navigation admission; the historical target_visible shortcut is not a
    # current authority. Two same-role YOLO detections are not unique targeting.
    observed_targets = [
        item for item in scene.get("entities", [])
        if item.get("role") == "target" and item.get("visible") is True
    ]
    assert len(observed_targets) >= 2
    assert all(item.get("evidence_ids") for item in observed_targets)
    assert scene.get("navigation", {}).get("control_readiness", {}).get("ok") is False
    assert all(item.get("envelope", {}).get("source_op") == "yolo_detect" for item in cycle.get("published", []))
    assert model["model_output_direct_action"] is False and model["real_input"] is False
    assert model["runner_authority"] is False and model["input_authority"] is False
    assert perception.get("active_lease_count") == 0
    assert len(_FakePersistentSession.instances) == 1 and _FakePersistentSession.instances[0].closed is True


def test_draft_yolo_model_fails_closed_in_standard_compiler(tmp_path: Path):
    project = _copy_fixture(tmp_path)
    payload = json.loads(project.read_text(encoding="utf-8"))
    resource = next(item for item in payload["resources"] if item["resource_type"] == "model_resource")
    resource["value"]["approval_status"] = "draft"
    resource["value"]["approval_source"] = ""
    project.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(ValueError) as exc:
        compile_saved_blueprint_product(project)
    assert MODEL_RESOURCE_NOT_APPROVED in str(exc.value)


def test_yolo_artifact_hash_mismatch_fails_before_worker_start(tmp_path: Path, monkeypatch):
    project = _copy_fixture(tmp_path)
    admit_all_ready_runtime_model_bindings(project, reason="Layer6A tamper fixture explicit admission")
    (tmp_path / "models" / ARTIFACT.name).write_bytes(b"tampered")
    started = False
    class _MustNotStart:
        def __init__(self, **_kwargs):
            nonlocal started
            started = True
    import automation_studio.approved_model_runtime_product as model_module
    monkeypatch.setattr(model_module, "PersistentUltralyticsYOLOSession", _MustNotStart)
    with pytest.raises(ApprovedModelRuntimeError) as exc:
        run_saved_blueprint_product(project, max_steps=1, skip_wait=True)
    assert exc.value.code == MODEL_RUNTIME_ARTIFACT_HASH_MISMATCH
    assert started is False
