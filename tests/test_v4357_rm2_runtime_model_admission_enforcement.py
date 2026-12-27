from __future__ import annotations

import json
import shutil
from pathlib import Path
from unittest.mock import patch

import pytest

from automation_studio.approved_model_runtime_product import (
    MODEL_RUNTIME_ADMISSION_BINDING_NOT_READY,
    MODEL_RUNTIME_ADMISSION_REQUIRED,
    MODEL_RUNTIME_ARTIFACT_HASH_MISMATCH,
    ApprovedModelRuntimeError,
)
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product, run_saved_blueprint_product
from automation_studio.generic_capture_source_window_binding_v4246 import _StaticProvider, _WindowService, _toy_window
from automation_studio.runtime_model_admission_product import (
    ADMISSION_ADMITTED,
    inspect_runtime_model_admission_context,
    submit_runtime_model_admission,
)
from automation_studio.runtime_plan.yolo_runtime import YOLOBackendResult

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples" / "reactive_approved_yolo_runtime_layer6a.blueprint_v2.json"
ARTIFACT = ROOT / "examples" / "models" / "layer6a_fake_yolo.pt"
TOY_TITLE = "Automation Studio V4.253 Approved Model Runtime Toy"


def _copy_rm2_fixture(root: Path) -> Path:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    profile = next(item for item in payload["resources"] if item["resource_type"] == "observer_profile")
    value = profile["value"]
    legacy = dict(value.pop("model_binding"))
    observer_id = str(value["observers"][0]["observer_id"])
    value["model_bindings"] = [{"observer_id": observer_id, **legacy}]
    models = root / "models"
    models.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ARTIFACT, models / ARTIFACT.name)
    target = root / "rm2_target.blueprint_v2.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def _admit_all(target: Path) -> list[dict]:
    context = inspect_runtime_model_admission_context(target)
    assert context["bindings"] and all(row["binding_status"] == "ready" for row in context["bindings"])
    committed: list[dict] = []
    for row in context["bindings"]:
        committed.append(
            submit_runtime_model_admission(
                target,
                action="admit",
                observer_profile_id=row["observer_profile_id"],
                observer_id=row["observer_id"],
                expected_target_blueprint_sha256=context["target_blueprint_sha256"],
                expected_model_resource_id=row["model_resource_id"],
                expected_resource_revision=row["resource_revision"],
                expected_artifact_sha256=row["artifact_sha256"],
                expected_admission_revision=int(row.get("admission_revision", 0) or 0),
                reason="RM2 focused runtime enforcement fixture",
            )
        )
    return committed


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
                {"label": "target", "class_id": 0, "confidence": 0.73, "box": {"x": 2, "y": 3, "width": 5, "height": 6}},
            ],
            backend_id="ultralytics",
            model_id=str(self.model_path),
            detail="rm2 fake persistent session",
            raw={"model_load_count": 1, "process_start_count": 1},
        )

    def close(self) -> None:
        self.closed = True

    def summary(self) -> dict:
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


def _run(target: Path, monkeypatch: pytest.MonkeyPatch):
    import automation_studio.approved_model_runtime_product as model_module

    provider = _StaticProvider("mss_window_client", width=16, height=16, rgb=bytes((0, 255, 0)) * 256)
    service = _WindowService([_toy_window(width=16, height=16, title=TOY_TITLE, hwnd=7357)])
    monkeypatch.setattr(model_module, "PersistentUltralyticsYOLOSession", _FakePersistentSession)
    with patch("automation_studio.capture_backend_product.create_explicit_mss_provider", return_value=provider):
        return run_saved_blueprint_product(
            target,
            services=RuntimeServiceBundle(capture_window_service=service),
            execution_settings={"real_input": False, "dry_run": True},
            max_steps=5000,
            run_timeout_ms=30000,
            skip_wait=True,
        )


def test_rm2_standard_compiler_keeps_existing_sanitized_binding_contract_without_artifact_path(tmp_path: Path) -> None:
    target = _copy_rm2_fixture(tmp_path)
    compiled = compile_saved_blueprint_product(target)
    bindings = compiled.plan.node_map()["scene_source"].params["compiled_model_bindings"]
    assert len(bindings) == 1
    assert bindings[0]["observer_id"] == "approved_yolo_target_model"
    serialized = json.dumps(compiled.plan.to_dict(), ensure_ascii=False, sort_keys=True)
    assert ARTIFACT.name not in serialized
    assert "artifact_sha256" not in serialized
    assert compiled.plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"


def test_rm2_ready_but_unadmitted_binding_fails_before_model_session_or_runner_use(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = _copy_rm2_fixture(tmp_path)
    _FakePersistentSession.instances.clear()
    with pytest.raises(ApprovedModelRuntimeError) as exc:
        _run(target, monkeypatch)
    assert exc.value.code == MODEL_RUNTIME_ADMISSION_REQUIRED
    assert _FakePersistentSession.instances == []


def test_rm2_exact_admission_allows_existing_canonical_model_runtime_and_projects_exact_identity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = _copy_rm2_fixture(tmp_path)
    committed = _admit_all(target)
    assert len(committed) == 1 and committed[0]["state"] == ADMISSION_ADMITTED
    _FakePersistentSession.instances.clear()
    run = _run(target, monkeypatch)
    assert run.result.ok, run.result.error
    model = dict(run.service_diagnostics["approved_model_runtime"])
    assert model["runtime_model_admission_enforced"] is True
    assert len(model["runtime_admissions"]) == 1
    proof = model["runtime_admissions"][0]
    assert proof["admission_id"] == committed[0]["admission_id"]
    assert proof["admission_revision"] == committed[0]["admission_revision"]
    assert proof["state"] == "admitted"
    assert proof["observer_id"] == "approved_yolo_target_model"
    assert proof["artifact_sha256"] == committed[0]["identity"]["artifact_sha256"]
    assert model["model_load_count"] == 1
    assert model["inference_count"] >= 1
    diagnostics = dict(model["observer_diagnostics"])
    assert diagnostics["schema"] == "approved_yolo_detection_diagnostics_v0_1"
    assert diagnostics["accepted_detection_count"] == 2
    assert diagnostics["worker_detection_count"] == 2
    assert diagnostics["canonical_detection_count"] == 1
    assert diagnostics["duplicate_suppressed_count"] == 1
    assert diagnostics["post_worker_duplicate_suppression"] is True
    assert diagnostics["duplicate_suppressions"][0]["iou"] == pytest.approx(1.0)
    assert diagnostics["highest_accepted_confidence"] == pytest.approx(0.91)
    assert diagnostics["accepted_detection_details"][0]["box"] == {
        "x": 2,
        "y": 3,
        "width": 5,
        "height": 6,
    }
    assert diagnostics["pre_threshold_candidates_available"] is False
    assert diagnostics["projected_detection_count"] == 1
    assert diagnostics["projection_rejected_count"] == 0
    assert model["model_output_direct_action"] is False
    assert model["real_input"] is False
    assert len(_FakePersistentSession.instances) == 1 and _FakePersistentSession.instances[0].closed is True


def test_rm2_revoke_blocks_next_canonical_run_before_model_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = _copy_rm2_fixture(tmp_path)
    _admit_all(target)
    context = inspect_runtime_model_admission_context(target)
    row = context["bindings"][0]
    revoked = submit_runtime_model_admission(
        target,
        action="revoke",
        observer_profile_id=row["observer_profile_id"],
        observer_id=row["observer_id"],
        expected_target_blueprint_sha256=context["target_blueprint_sha256"],
        expected_model_resource_id=row["model_resource_id"],
        expected_resource_revision=row["resource_revision"],
        expected_artifact_sha256=row["artifact_sha256"],
        expected_admission_revision=int(row["admission_revision"]),
        reason="RM2 revoke blocks next run",
    )
    assert revoked["state"] == "revoked"
    _FakePersistentSession.instances.clear()
    with pytest.raises(ApprovedModelRuntimeError) as exc:
        _run(target, monkeypatch)
    assert exc.value.code == MODEL_RUNTIME_ADMISSION_REQUIRED
    assert _FakePersistentSession.instances == []


def test_rm2_tampered_artifact_after_admission_fails_readiness_before_worker_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = _copy_rm2_fixture(tmp_path)
    _admit_all(target)
    (tmp_path / "models" / ARTIFACT.name).write_bytes(b"tampered-after-admission")
    _FakePersistentSession.instances.clear()
    with pytest.raises(ApprovedModelRuntimeError) as exc:
        _run(target, monkeypatch)
    assert exc.value.code == MODEL_RUNTIME_ARTIFACT_HASH_MISMATCH
    assert _FakePersistentSession.instances == []


def test_rm2_target_blueprint_drift_cannot_reuse_old_admission(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = _copy_rm2_fixture(tmp_path)
    _admit_all(target)
    payload = json.loads(target.read_text(encoding="utf-8"))
    payload["name"] = str(payload.get("name", "")) + " drift"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _FakePersistentSession.instances.clear()
    with pytest.raises(ApprovedModelRuntimeError) as exc:
        _run(target, monkeypatch)
    assert exc.value.code == MODEL_RUNTIME_ADMISSION_REQUIRED
    assert _FakePersistentSession.instances == []
