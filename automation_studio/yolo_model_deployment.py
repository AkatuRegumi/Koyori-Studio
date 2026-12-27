from __future__ import annotations

import hashlib
import json
import os
import platform
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from automation_studio.runtime_adapters import (
    YOLO_HOST_BACKEND_ADAPTER_CONTRACT,
    YOLOBackendRegistry,
    YOLOBackendStatus,
)

YOLO_RUNTIME_CLOSURE_CONTRACT = "yolo_runtime_closure_model_deployment_profile_v0_1"
YOLO_MODEL_ARTIFACT_SCHEMA = "yolo_model_artifact_manifest_v0_1"
YOLO_MODEL_COMPATIBILITY_SCHEMA = "yolo_model_engine_compatibility_manifest_v0_1"
YOLO_MODEL_DEPLOYMENT_PROFILE_SCHEMA = "yolo_model_deployment_profile_v0_1"
YOLO_MODEL_STABLE_POINTER_SCHEMA = "yolo_model_stable_pointer_v0_1"
YOLO_MODEL_PROMOTION_RECORD_SCHEMA = "yolo_model_promotion_record_v0_1"
YOLO_MODEL_ROLLBACK_RESULT_SCHEMA = "yolo_model_rollback_result_v0_1"
YOLO_RUNTIME_CLOSURE_REPORT_SCHEMA = "yolo_runtime_closure_model_deployment_report_v0_1"

YOLO_DEPLOYMENT_PROFILE_DIR = "profiles"
YOLO_DEPLOYMENT_PROMOTION_DIR = "promotions"
YOLO_DEPLOYMENT_ROLLBACK_DIR = "rollbacks"
YOLO_STABLE_POINTER_FILE = "stable_model.json"
YOLO_RUNTIME_CLOSURE_JSON = "yolo_runtime_closure.json"
YOLO_RUNTIME_CLOSURE_TEXT = "yolo_runtime_closure.txt"

_RECOGNIZED_MODEL_SUFFIXES = {".pt", ".onnx", ".engine", ".torchscript", ".tflite", ".mlpackage"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _content_id(prefix: str, value: Any, length: int = 16) -> str:
    digest = hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()[: max(8, int(length))]
    return f"{prefix}_{digest}"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalize_labels(labels: Iterable[str] | None) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in labels or ():
        label = str(raw or "").strip()
        if not label or label in seen:
            continue
        seen.add(label)
        result.append(label)
    return result


def _path_reference(path: Path, project_root: Path) -> tuple[str, str]:
    resolved = path.resolve()
    root = project_root.resolve()
    try:
        relative = resolved.relative_to(root).as_posix()
        return relative, "project_relative"
    except ValueError:
        return str(resolved), "absolute"


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


@dataclass(slots=True)
class YOLODeploymentScenario:
    name: str
    ok: bool
    detail: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class YOLODeploymentResult:
    ok: bool
    mode: str
    deployment_root: str
    profile_path: str = ""
    stable_pointer_path: str = ""
    promotion_record_path: str = ""
    rollback_result_path: str = ""
    profile: dict[str, Any] = field(default_factory=dict)
    stable_pointer: dict[str, Any] = field(default_factory=dict)
    compatibility: dict[str, Any] = field(default_factory=dict)
    scenarios: list[YOLODeploymentScenario] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    schema_version: str = YOLO_RUNTIME_CLOSURE_REPORT_SCHEMA
    contract: str = YOLO_RUNTIME_CLOSURE_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "contract": self.contract,
            "ok": self.ok,
            "mode": self.mode,
            "deployment_root": self.deployment_root,
            "profile_path": self.profile_path,
            "stable_pointer_path": self.stable_pointer_path,
            "promotion_record_path": self.promotion_record_path,
            "rollback_result_path": self.rollback_result_path,
            "profile": dict(self.profile),
            "stable_pointer": dict(self.stable_pointer),
            "compatibility": dict(self.compatibility),
            "scenarios": [asdict(item) for item in self.scenarios],
            "errors": list(self.errors),
            "boundaries": {
                "offline_deployment_metadata_only": True,
                "blueprint_v2_schema_changed": False,
                "runtime_plan_schema_changed": False,
                "runner_semantics_changed": False,
                "runtime_consumes_profile_directly": False,
                "model_file_copied": False,
                "model_object_serialized": False,
                "stable_pointer_atomic": True,
                "rollback_guarded_by_active_profile": True,
                "auto_download": False,
                "training_workbench_active": False,
                "training_workbench_status": "FUTURE_CANDIDATE_NOT_SCHEDULED",
            },
        }


class _SelfTestAdapter:
    backend_id = "self_test"
    label = "Self-test YOLO Adapter"

    def probe(self) -> YOLOBackendStatus:
        return YOLOBackendStatus(
            backend_id=self.backend_id,
            label=self.label,
            available=True,
            detail="deterministic deployment-profile adapter",
            version="0.1-test",
            capabilities=("detect", "local_model_only", "bounded_png_frame"),
            devices=("auto", "cpu"),
        )

    def detect(self, _frame: Any, _request: Any) -> Any:
        raise AssertionError("deployment-profile self-test must not run inference")


def build_model_artifact_manifest(model_path: str | Path, *, project_root: str | Path) -> dict[str, Any]:
    path = Path(model_path).expanduser()
    root = Path(project_root).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"explicit local YOLO model not found: {path}")
    reference, path_mode = _path_reference(path, root)
    stat = path.stat()
    suffix = path.suffix.lower()
    return {
        "schema_version": YOLO_MODEL_ARTIFACT_SCHEMA,
        "path": reference,
        "path_mode": path_mode,
        "filename": path.name,
        "suffix": suffix,
        "format_recognized": suffix in _RECOGNIZED_MODEL_SUFFIXES,
        "size_bytes": int(stat.st_size),
        "sha256": _sha256_file(path),
        "local_file_required": True,
        "auto_download": False,
        "model_embedded": False,
    }


def build_engine_compatibility_manifest(
    *,
    registry: YOLOBackendRegistry,
    backend_id: str,
    device: str,
    artifact: dict[str, Any],
) -> dict[str, Any]:
    adapter, status = registry.resolve(backend_id)
    del adapter
    registry_manifest = registry.manifest()
    normalized_device = str(device or "auto").strip().lower() or "auto"
    device_declared = normalized_device in set(status.devices or ())
    checks = {
        "model_present": bool(artifact.get("sha256")) and int(artifact.get("size_bytes", 0) or 0) > 0,
        "model_format_recognized": bool(artifact.get("format_recognized", False)),
        "adapter_contract_matches": status.contract == YOLO_HOST_BACKEND_ADAPTER_CONTRACT,
        "backend_available": bool(status.available),
        "device_declared": bool(device_declared),
        "local_model_required": registry_manifest.get("local_model_required") is True,
        "auto_download_disabled": registry_manifest.get("auto_download") is False,
        "persistent_task_disabled": registry_manifest.get("persistent_task") is False,
        "hard_timeout_not_claimed": registry_manifest.get("hard_timeout_enforced") is False,
    }
    runtime_compatible = all(checks.values())
    return {
        "schema_version": YOLO_MODEL_COMPATIBILITY_SCHEMA,
        "adapter_contract": YOLO_HOST_BACKEND_ADAPTER_CONTRACT,
        "backend_requested": str(backend_id or "auto"),
        "backend_resolved": status.backend_id,
        "backend_label": status.label,
        "backend_available": bool(status.available),
        "backend_version": status.version,
        "backend_detail": status.detail,
        "backend_error_code": status.error_code,
        "capabilities": list(status.capabilities),
        "declared_devices": list(status.devices),
        "selected_device": normalized_device,
        "python_version": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "checks": checks,
        "runtime_compatible": runtime_compatible,
        "compatibility_is_preflight_only": True,
        "real_inference_verified": False,
        "real_inference_validation_command": "main.py yolo-real-model-validation --model <path> --image <path> --check",
    }


def build_deployment_profile(
    *,
    model_path: str | Path,
    project_root: str | Path,
    registry: YOLOBackendRegistry,
    resource_id: str = "yolo_model",
    backend_id: str = "auto",
    device: str = "auto",
    labels: Iterable[str] | None = None,
    confidence_threshold: float = 0.25,
    iou_threshold: float = 0.45,
    image_size: int = 640,
) -> dict[str, Any]:
    artifact = build_model_artifact_manifest(model_path, project_root=project_root)
    compatibility = build_engine_compatibility_manifest(
        registry=registry,
        backend_id=backend_id,
        device=device,
        artifact=artifact,
    )
    compatibility_identity = {
        "adapter_contract": compatibility.get("adapter_contract", ""),
        "backend_resolved": compatibility.get("backend_resolved", ""),
        "backend_version": compatibility.get("backend_version", ""),
        "selected_device": compatibility.get("selected_device", ""),
        "python_version": compatibility.get("python_version", ""),
        "python_implementation": compatibility.get("python_implementation", ""),
        "platform": compatibility.get("platform", ""),
    }
    identity_payload = {
        "resource_id": str(resource_id or "yolo_model"),
        "artifact_sha256": artifact["sha256"],
        "artifact_path": artifact["path"],
        "backend_id": str(backend_id or "auto"),
        "device": str(device or "auto"),
        "labels": _normalize_labels(labels),
        "confidence_threshold": round(max(0.0, min(1.0, float(confidence_threshold))), 6),
        "iou_threshold": round(max(0.0, min(1.0, float(iou_threshold))), 6),
        "image_size": max(32, int(image_size)),
        "compatibility_identity": compatibility_identity,
    }
    profile_id = _content_id("yolo_profile", identity_payload)
    return {
        "schema_version": YOLO_MODEL_DEPLOYMENT_PROFILE_SCHEMA,
        "contract": YOLO_RUNTIME_CLOSURE_CONTRACT,
        "profile_id": profile_id,
        "resource_id": identity_payload["resource_id"],
        "artifact": artifact,
        "backend": {
            "backend_id": identity_payload["backend_id"],
            "device": identity_payload["device"],
        },
        "labels": identity_payload["labels"],
        "runtime_defaults": {
            "confidence_threshold": identity_payload["confidence_threshold"],
            "iou_threshold": identity_payload["iou_threshold"],
            "image_size": identity_payload["image_size"],
        },
        "compatibility": compatibility,
        "identity_sha256": hashlib.sha256(_canonical_json(identity_payload).encode("utf-8")).hexdigest(),
        "immutable_profile": True,
        "runtime_consumes_profile_directly": False,
        "requires_explicit_yolo_model_resource_binding": True,
        "model_file_copied": False,
        "auto_download": False,
    }


def write_deployment_profile(profile: dict[str, Any], deployment_root: str | Path) -> Path:
    root = Path(deployment_root)
    profile_id = str(profile.get("profile_id", "") or "")
    if not profile_id:
        raise ValueError("deployment profile_id is required")
    path = root / YOLO_DEPLOYMENT_PROFILE_DIR / f"{profile_id}.json"
    if path.exists():
        existing = _read_json(path)
        if _canonical_json(existing) != _canonical_json(profile):
            raise ValueError(f"immutable deployment profile collision: {profile_id}")
        return path
    _atomic_write_json(path, profile)
    return path


def _stable_pointer_path(deployment_root: str | Path) -> Path:
    return Path(deployment_root) / YOLO_STABLE_POINTER_FILE


def promote_deployment_profile(profile_path: str | Path, deployment_root: str | Path) -> tuple[Path, Path, dict[str, Any]]:
    root = Path(deployment_root)
    profile_file = Path(profile_path)
    profile = _read_json(profile_file)
    if profile.get("schema_version") != YOLO_MODEL_DEPLOYMENT_PROFILE_SCHEMA:
        raise ValueError("not a YOLO deployment profile")
    pointer_path = _stable_pointer_path(root)
    previous = _read_json(pointer_path) if pointer_path.exists() else {}
    profile_id = str(profile.get("profile_id", "") or "")
    artifact = dict(profile.get("artifact", {}))
    promotion_payload = {
        "schema_version": YOLO_MODEL_PROMOTION_RECORD_SCHEMA,
        "contract": YOLO_RUNTIME_CLOSURE_CONTRACT,
        "promoted_profile_id": profile_id,
        "promoted_profile_path": str(profile_file.resolve()),
        "promoted_model_path": str(artifact.get("path", "")),
        "promoted_model_sha256": str(artifact.get("sha256", "")),
        "previous_stable": previous,
    }
    promotion_id = _content_id("yolo_promotion", promotion_payload)
    promotion_payload.update({
        "promotion_id": promotion_id,
        "promoted_at": _utc_now(),
        "rollback_supported": bool(previous),
        "rollback_requires_active_profile_id": profile_id,
        "model_file_copied": False,
        "blueprint_resource_updated": False,
    })
    promotion_path = root / YOLO_DEPLOYMENT_PROMOTION_DIR / f"{promotion_id}.json"
    _atomic_write_json(promotion_path, promotion_payload)
    pointer = {
        "schema_version": YOLO_MODEL_STABLE_POINTER_SCHEMA,
        "contract": YOLO_RUNTIME_CLOSURE_CONTRACT,
        "active_profile_id": profile_id,
        "active_profile_path": str(profile_file.resolve()),
        "active_model_path": str(artifact.get("path", "")),
        "active_model_sha256": str(artifact.get("sha256", "")),
        "resource_id": str(profile.get("resource_id", "")),
        "promotion_id": promotion_id,
        "previous_profile_id": str(previous.get("active_profile_id", "")),
        "updated_at": _utc_now(),
        "model_file_copied": False,
        "blueprint_resource_updated": False,
    }
    _atomic_write_json(pointer_path, pointer)
    return pointer_path, promotion_path, pointer


def rollback_deployment_promotion(promotion_path: str | Path, deployment_root: str | Path) -> tuple[Path, dict[str, Any]]:
    root = Path(deployment_root)
    promotion_file = Path(promotion_path)
    promotion = _read_json(promotion_file)
    if promotion.get("schema_version") != YOLO_MODEL_PROMOTION_RECORD_SCHEMA:
        raise ValueError("not a YOLO model promotion record")
    pointer_path = _stable_pointer_path(root)
    if not pointer_path.exists():
        raise RuntimeError("stable model pointer does not exist")
    current = _read_json(pointer_path)
    required_active = str(promotion.get("rollback_requires_active_profile_id", "") or "")
    current_active = str(current.get("active_profile_id", "") or "")
    if not required_active or current_active != required_active:
        raise RuntimeError(
            f"stale rollback rejected: active_profile_id={current_active!r} expected={required_active!r}"
        )
    previous = promotion.get("previous_stable")
    if not isinstance(previous, dict) or not previous:
        raise RuntimeError("promotion record has no previous stable profile")
    _atomic_write_json(pointer_path, previous)
    result_payload = {
        "schema_version": YOLO_MODEL_ROLLBACK_RESULT_SCHEMA,
        "contract": YOLO_RUNTIME_CLOSURE_CONTRACT,
        "promotion_id": str(promotion.get("promotion_id", "")),
        "rolled_back_from_profile_id": required_active,
        "restored_profile_id": str(previous.get("active_profile_id", "")),
        "restored_model_sha256": str(previous.get("active_model_sha256", "")),
        "rolled_back_at": _utc_now(),
        "stable_pointer_path": str(pointer_path.resolve()),
        "model_file_copied": False,
        "blueprint_resource_updated": False,
    }
    rollback_id = _content_id("yolo_rollback", result_payload)
    result_payload["rollback_id"] = rollback_id
    result_path = root / YOLO_DEPLOYMENT_ROLLBACK_DIR / f"{rollback_id}.json"
    _atomic_write_json(result_path, result_payload)
    return result_path, result_payload


def _scenario(name: str, ok: bool, detail: str = "", **metrics: Any) -> YOLODeploymentScenario:
    return YOLODeploymentScenario(name=name, ok=bool(ok), detail=detail, metrics=metrics)


def run_yolo_runtime_closure_self_test() -> YOLODeploymentResult:
    scenarios: list[YOLODeploymentScenario] = []
    errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="automation_studio_yolo_deployment_") as tmp:
        root = Path(tmp)
        project_root = root / "project"
        deployment_root = project_root / ".automation_studio" / "yolo_deployments"
        model_dir = project_root / "models"
        model_dir.mkdir(parents=True)
        model_a = model_dir / "stable_a.pt"
        model_b = model_dir / "candidate_b.pt"
        model_c = model_dir / "candidate_c.pt"
        model_a.write_bytes(b"automation-studio-yolo-model-a")
        model_b.write_bytes(b"automation-studio-yolo-model-b")
        model_c.write_bytes(b"automation-studio-yolo-model-c")
        registry = YOLOBackendRegistry([_SelfTestAdapter()])

        artifact_a = build_model_artifact_manifest(model_a, project_root=project_root)
        artifact_a_repeat = build_model_artifact_manifest(model_a, project_root=project_root)
        scenarios.append(_scenario(
            "artifact_manifest_reproducible",
            artifact_a == artifact_a_repeat and artifact_a["path"] == "models/stable_a.pt",
            sha256=artifact_a.get("sha256", ""),
            path=artifact_a.get("path", ""),
        ))

        profile_a = build_deployment_profile(
            model_path=model_a,
            project_root=project_root,
            registry=registry,
            resource_id="enemy_detector",
            backend_id="self_test",
            device="cpu",
            labels=["enemy", "boss", "enemy"],
        )
        profile_a_repeat = build_deployment_profile(
            model_path=model_a,
            project_root=project_root,
            registry=registry,
            resource_id="enemy_detector",
            backend_id="self_test",
            device="cpu",
            labels=["enemy", "boss"],
        )
        scenarios.append(_scenario(
            "deployment_profile_identity_deterministic",
            profile_a["profile_id"] == profile_a_repeat["profile_id"]
            and profile_a["identity_sha256"] == profile_a_repeat["identity_sha256"],
            profile_id=profile_a.get("profile_id", ""),
        ))

        compatibility = dict(profile_a.get("compatibility", {}))
        checks = dict(compatibility.get("checks", {}))
        scenarios.append(_scenario(
            "engine_compatibility_manifest_complete",
            compatibility.get("runtime_compatible") is True
            and compatibility.get("backend_resolved") == "self_test"
            and checks.get("adapter_contract_matches") is True
            and checks.get("auto_download_disabled") is True,
            backend=compatibility.get("backend_resolved", ""),
            checks=checks,
        ))

        profile_a_path = write_deployment_profile(profile_a, deployment_root)
        first_pointer_path, first_promotion_path, first_pointer = promote_deployment_profile(profile_a_path, deployment_root)
        scenarios.append(_scenario(
            "first_stable_promotion_is_atomic_metadata_only",
            first_pointer_path.is_file()
            and first_promotion_path.is_file()
            and first_pointer.get("active_profile_id") == profile_a.get("profile_id")
            and first_pointer.get("model_file_copied") is False
            and first_pointer.get("blueprint_resource_updated") is False,
            stable_profile=first_pointer.get("active_profile_id", ""),
        ))

        profile_b = build_deployment_profile(
            model_path=model_b,
            project_root=project_root,
            registry=registry,
            resource_id="enemy_detector",
            backend_id="self_test",
            device="cpu",
            labels=["enemy", "boss"],
        )
        profile_b_path = write_deployment_profile(profile_b, deployment_root)
        second_pointer_path, second_promotion_path, second_pointer = promote_deployment_profile(profile_b_path, deployment_root)
        second_promotion = _read_json(second_promotion_path)
        scenarios.append(_scenario(
            "promotion_records_previous_stable_rollback_target",
            second_pointer_path == first_pointer_path
            and second_pointer.get("active_profile_id") == profile_b.get("profile_id")
            and second_promotion.get("rollback_supported") is True
            and dict(second_promotion.get("previous_stable", {})).get("active_profile_id") == profile_a.get("profile_id"),
            previous_profile=dict(second_promotion.get("previous_stable", {})).get("active_profile_id", ""),
        ))

        rollback_path, rollback_result = rollback_deployment_promotion(second_promotion_path, deployment_root)
        restored_pointer = _read_json(first_pointer_path)
        scenarios.append(_scenario(
            "guarded_rollback_restores_previous_stable_profile",
            rollback_path.is_file()
            and rollback_result.get("restored_profile_id") == profile_a.get("profile_id")
            and restored_pointer.get("active_profile_id") == profile_a.get("profile_id"),
            restored_profile=restored_pointer.get("active_profile_id", ""),
        ))

        stale_rejected = False
        try:
            rollback_deployment_promotion(second_promotion_path, deployment_root)
        except RuntimeError as exc:
            stale_rejected = "stale rollback rejected" in str(exc)
        scenarios.append(_scenario(
            "stale_rollback_is_rejected",
            stale_rejected,
            active_profile=restored_pointer.get("active_profile_id", ""),
        ))

        profile_c = build_deployment_profile(
            model_path=model_c,
            project_root=project_root,
            registry=registry,
            resource_id="enemy_detector",
            backend_id="self_test",
            device="cpu",
            labels=["enemy", "boss", "loot"],
        )
        profile_c_path = write_deployment_profile(profile_c, deployment_root)
        _pointer_path, _promotion_path, pointer_c = promote_deployment_profile(profile_c_path, deployment_root)
        scenarios.append(_scenario(
            "stable_pointer_advances_without_mutating_old_profiles",
            pointer_c.get("active_profile_id") == profile_c.get("profile_id")
            and _read_json(profile_a_path).get("profile_id") == profile_a.get("profile_id")
            and _read_json(profile_b_path).get("profile_id") == profile_b.get("profile_id"),
            active_profile=pointer_c.get("active_profile_id", ""),
        ))

        missing_model_rejected = False
        try:
            build_deployment_profile(
                model_path=model_dir / "missing.pt",
                project_root=project_root,
                registry=registry,
            )
        except FileNotFoundError:
            missing_model_rejected = True
        scenarios.append(_scenario(
            "missing_model_fails_closed_without_download",
            missing_model_rejected,
            auto_download=False,
        ))

        profile_files = sorted((deployment_root / YOLO_DEPLOYMENT_PROFILE_DIR).glob("*.json"))
        promotion_files = sorted((deployment_root / YOLO_DEPLOYMENT_PROMOTION_DIR).glob("*.json"))
        rollback_files = sorted((deployment_root / YOLO_DEPLOYMENT_ROLLBACK_DIR).glob("*.json"))
        scenarios.append(_scenario(
            "deployment_store_is_bounded_to_metadata_and_outside_runtime_protocols",
            len(profile_files) == 3
            and len(promotion_files) == 3
            and len(rollback_files) == 1
            and all(path.suffix == ".json" for path in profile_files + promotion_files + rollback_files)
            and profile_a.get("runtime_consumes_profile_directly") is False,
            profiles=len(profile_files),
            promotions=len(promotion_files),
            rollbacks=len(rollback_files),
        ))

        scenarios.append(_scenario(
            "training_workbench_remains_future_candidate",
            True,
            status="FUTURE_CANDIDATE_NOT_SCHEDULED",
            active_roadmap=False,
            runtime_training_node=False,
        ))

        errors = [item.name for item in scenarios if not item.ok]
        return YOLODeploymentResult(
            ok=not errors,
            mode="self_test",
            deployment_root=str(deployment_root),
            profile_path=str(profile_c_path),
            stable_pointer_path=str(_stable_pointer_path(deployment_root)),
            promotion_record_path=str(_promotion_path),
            rollback_result_path=str(rollback_path),
            profile=profile_c,
            stable_pointer=pointer_c,
            compatibility=dict(profile_c.get("compatibility", {})),
            scenarios=scenarios,
            errors=errors,
        )


def run_yolo_model_deployment(
    *,
    model_path: str | Path,
    project_root: str | Path,
    deployment_root: str | Path,
    resource_id: str,
    backend_id: str,
    device: str,
    labels: Iterable[str] | None,
    confidence_threshold: float,
    iou_threshold: float,
    image_size: int,
    promote: bool,
    registry: YOLOBackendRegistry | None = None,
) -> YOLODeploymentResult:
    registry = registry or YOLOBackendRegistry()
    scenarios: list[YOLODeploymentScenario] = []
    errors: list[str] = []
    profile_path = ""
    pointer_path = ""
    promotion_path = ""
    profile: dict[str, Any] = {}
    pointer: dict[str, Any] = {}
    compatibility: dict[str, Any] = {}
    try:
        profile = build_deployment_profile(
            model_path=model_path,
            project_root=project_root,
            registry=registry,
            resource_id=resource_id,
            backend_id=backend_id,
            device=device,
            labels=labels,
            confidence_threshold=confidence_threshold,
            iou_threshold=iou_threshold,
            image_size=image_size,
        )
        compatibility = dict(profile.get("compatibility", {}))
        profile_file = write_deployment_profile(profile, deployment_root)
        profile_path = str(profile_file)
        scenarios.append(_scenario(
            "deployment_profile_written",
            profile_file.is_file(),
            profile_id=profile.get("profile_id", ""),
        ))
        scenarios.append(_scenario(
            "compatibility_preflight",
            compatibility.get("runtime_compatible") is True,
            backend=compatibility.get("backend_resolved", ""),
            detail=compatibility.get("backend_detail", ""),
        ))
        if promote:
            promotion_eligible = compatibility.get("runtime_compatible") is True
            scenarios.append(_scenario(
                "stable_profile_promotion_preflight",
                promotion_eligible,
                backend=compatibility.get("backend_resolved", ""),
                runtime_compatible=compatibility.get("runtime_compatible", False),
            ))
            if promotion_eligible:
                pointer_file, promotion_file, pointer = promote_deployment_profile(profile_file, deployment_root)
                pointer_path = str(pointer_file)
                promotion_path = str(promotion_file)
                scenarios.append(_scenario(
                    "stable_profile_promoted",
                    pointer.get("active_profile_id") == profile.get("profile_id"),
                    active_profile=pointer.get("active_profile_id", ""),
                ))
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
    errors.extend(item.name for item in scenarios if not item.ok)
    return YOLODeploymentResult(
        ok=not errors,
        mode="explicit_local_model",
        deployment_root=str(Path(deployment_root)),
        profile_path=profile_path,
        stable_pointer_path=pointer_path,
        promotion_record_path=promotion_path,
        profile=profile,
        stable_pointer=pointer,
        compatibility=compatibility,
        scenarios=scenarios,
        errors=list(dict.fromkeys(errors)),
    )


def run_yolo_model_rollback(
    *,
    promotion_path: str | Path,
    deployment_root: str | Path,
) -> YOLODeploymentResult:
    scenarios: list[YOLODeploymentScenario] = []
    errors: list[str] = []
    stable_pointer: dict[str, Any] = {}
    rollback_result_path = ""
    pointer_path = _stable_pointer_path(deployment_root)
    try:
        result_path, rollback_result = rollback_deployment_promotion(promotion_path, deployment_root)
        rollback_result_path = str(result_path)
        stable_pointer = _read_json(pointer_path)
        scenarios.append(_scenario(
            "stable_profile_rollback_completed",
            rollback_result.get("restored_profile_id") == stable_pointer.get("active_profile_id"),
            restored_profile=stable_pointer.get("active_profile_id", ""),
            rollback_id=rollback_result.get("rollback_id", ""),
        ))
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
    errors.extend(item.name for item in scenarios if not item.ok)
    return YOLODeploymentResult(
        ok=not errors,
        mode="explicit_rollback",
        deployment_root=str(Path(deployment_root)),
        stable_pointer_path=str(pointer_path),
        promotion_record_path=str(Path(promotion_path)),
        rollback_result_path=rollback_result_path,
        stable_pointer=stable_pointer,
        scenarios=scenarios,
        errors=list(dict.fromkeys(errors)),
    )


def validate_yolo_runtime_closure(result: YOLODeploymentResult) -> list[str]:
    errors = list(result.errors)
    if result.schema_version != YOLO_RUNTIME_CLOSURE_REPORT_SCHEMA:
        errors.append("unexpected YOLO runtime closure report schema")
    if result.contract != YOLO_RUNTIME_CLOSURE_CONTRACT:
        errors.append("unexpected YOLO runtime closure contract")
    if result.mode == "self_test" and len(result.scenarios) != 11:
        errors.append(f"expected 11 self-test scenarios, got {len(result.scenarios)}")
    if not result.deployment_root:
        errors.append("deployment_root is required")
    return list(dict.fromkeys(errors))


def render_yolo_runtime_closure(result: YOLODeploymentResult) -> str:
    lines = [
        "Automation Studio V4.36.11 YOLO Runtime Closure & Model Deployment Profile",
        "=" * 84,
        f"Schema: {result.schema_version}",
        f"Contract: {result.contract}",
        f"OK: {result.ok}",
        f"Mode: {result.mode}",
        f"Deployment root: {result.deployment_root}",
        f"Profile: {result.profile_path or '-'}",
        f"Stable pointer: {result.stable_pointer_path or '-'}",
        f"Promotion record: {result.promotion_record_path or '-'}",
        "",
        "Scenarios:",
    ]
    for item in result.scenarios:
        lines.append(f"  [{'OK' if item.ok else 'FAILED'}] {item.name} — {item.detail or item.metrics}")
    lines.extend([
        "",
        "Boundaries:",
        "  offline_deployment_metadata_only=True",
        "  runtime_consumes_profile_directly=False",
        "  blueprint_v2_schema_changed=False",
        "  runtime_plan_schema_changed=False",
        "  runner_semantics_changed=False",
        "  model_file_copied=False",
        "  stable_pointer_atomic=True",
        "  rollback_guarded_by_active_profile=True",
        "  auto_download=False",
        "  training_workbench_status=FUTURE_CANDIDATE_NOT_SCHEDULED",
    ])
    if result.errors:
        lines.extend(["", "Errors:"] + [f"  - {item}" for item in result.errors])
    return "\n".join(lines) + "\n"


def write_yolo_runtime_closure(result: YOLODeploymentResult, output_dir: str | Path) -> tuple[Path, Path]:
    dest = Path(output_dir)
    dest.mkdir(parents=True, exist_ok=True)
    json_path = dest / YOLO_RUNTIME_CLOSURE_JSON
    text_path = dest / YOLO_RUNTIME_CLOSURE_TEXT
    json_path.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_yolo_runtime_closure(result), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "YOLO_RUNTIME_CLOSURE_CONTRACT",
    "YOLO_MODEL_ARTIFACT_SCHEMA",
    "YOLO_MODEL_COMPATIBILITY_SCHEMA",
    "YOLO_MODEL_DEPLOYMENT_PROFILE_SCHEMA",
    "YOLO_MODEL_STABLE_POINTER_SCHEMA",
    "YOLO_MODEL_PROMOTION_RECORD_SCHEMA",
    "YOLO_MODEL_ROLLBACK_RESULT_SCHEMA",
    "YOLO_RUNTIME_CLOSURE_REPORT_SCHEMA",
    "YOLODeploymentScenario",
    "YOLODeploymentResult",
    "build_model_artifact_manifest",
    "build_engine_compatibility_manifest",
    "build_deployment_profile",
    "write_deployment_profile",
    "promote_deployment_profile",
    "rollback_deployment_promotion",
    "run_yolo_runtime_closure_self_test",
    "run_yolo_model_deployment",
    "run_yolo_model_rollback",
    "validate_yolo_runtime_closure",
    "render_yolo_runtime_closure",
    "write_yolo_runtime_closure",
]
