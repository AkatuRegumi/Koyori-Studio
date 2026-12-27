from __future__ import annotations

"""Vision Model Deployment Wizard product seam — VD0/VD1 foundation.

This module turns one already-approved training-produced YOLO ModelResource
into a reusable, ordinary Saved Blueprint v2 observation target for the existing
TW4/TW6/RM1 model deployment chain.

It deliberately stops before binding, readiness mutation, admission, model load,
capture, inference, input, or Runner execution. The generated observation
Blueprint is authored from the existing ProductWindowTarget-primary WGC gameplay
observation path, carries an ordinary ObserverProfile resource plus one or more
yolo_detect observers, and is validated through the standard authoring contract
and canonical Saved-Blueprint compiler before commit.

The window binding supplies target identity. The authored observation
configuration supplies entity semantics.
"""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Mapping, Sequence
import uuid

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_v2.models import BlueprintV2Resource
from automation_studio.canonical_authoring_contract import (
    BlueprintAuthoringCompileError,
    compile_blueprint_authoring_preview,
    validate_blueprint_authoring_document,
)
from automation_studio.gameplay_io_profiles import GameplayIOProfileService
from automation_studio.model_resource_review_product import inspect_model_resource_review_context
from automation_studio.nodes.builtin import default_registry
from automation_studio.scene_profile_authoring import attach_scene_profile_resource
from automation_studio.unified_perception import (
    OBSERVER_SCENE_MODE,
    UNIFIED_PERCEPTION_PROFILE_SCHEMA_V2,
    YOLO_DETECT_OBSERVER,
)


VISION_MODEL_DEPLOYMENT_PLAN_SCHEMA = "vision_model_deployment_plan_v0_1"
VISION_MODEL_DEPLOYMENT_AUTHORING_SCHEMA = "vision_model_deployment_authoring_v0_1"
VISION_MODEL_DEPLOYMENT_CONTRACT = (
    "approved_yolo_modelresource_to_productwindowtarget_primary_wgc_saved_blueprint_"
    "observerprofile_yolo_detect_authoring_standard_validator_authoring_preview_and_"
    "canonical_saved_blueprint_compiler_no_binding_no_readiness_mutation_no_admission_"
    "no_model_load_no_capture_no_inference_no_input_no_runner_no_game_specific_logic_v0_1"
)

PRIMARY_WGC_PROVIDER_ID = "wgc_window"
_ALLOWED_ENTITY_ROLES = {"player", "target", "entity"}


class VisionModelDeploymentError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _hash12(value: Any) -> str:
    return sha256(_canonical_json(value).encode("utf-8")).hexdigest()[:12]


def _sha256_file(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _slug(value: str, *, fallback: str = "vision") -> str:
    text = re.sub(r"[^0-9A-Za-z._-]+", "_", str(value or "")).strip("._-")
    return text[:72] or fallback


def _normalized_class_names(review: Mapping[str, Any]) -> tuple[str, ...]:
    names = tuple(
        str(item or "").strip()
        for item in list(review.get("class_names", []) or [])
    )
    if names and all(names):
        return names

    descriptor = review.get("artifact_descriptor", {})
    descriptor = dict(descriptor) if isinstance(descriptor, Mapping) else {}
    class_map = descriptor.get("class_map", {})
    class_map = dict(class_map) if isinstance(class_map, Mapping) else {}
    if not class_map:
        return ()
    numeric_ids: list[int] = []
    for key in class_map:
        try:
            numeric_ids.append(int(key))
        except (TypeError, ValueError):
            continue
    if not numeric_ids:
        return ()
    maximum = max(numeric_ids)
    return tuple(f"class_{index}" for index in range(maximum + 1))


def _normalize_class_mappings(
    class_names: Sequence[str],
    mappings: Sequence[Mapping[str, Any]] | None,
) -> tuple[dict[str, Any], ...]:
    names = tuple(str(item or "").strip() for item in class_names)
    if not mappings:
        if len(names) != 1:
            raise VisionModelDeploymentError(
                "VISION_DEPLOY_CLASS_MAPPING_REQUIRED",
                "multi-class YOLO models require explicit class-to-entity mapping",
            )
        mappings = (
            {
                "class_id": 0,
                "class_name": names[0],
                "entity_role": "target",
                "entity_id": names[0] or "target",
            },
        )

    normalized: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for raw in mappings:
        if not isinstance(raw, Mapping):
            raise VisionModelDeploymentError(
                "VISION_DEPLOY_CLASS_MAPPING_INVALID",
                "each class mapping must be an object",
            )
        try:
            class_id = int(raw.get("class_id", -1))
        except (TypeError, ValueError) as exc:
            raise VisionModelDeploymentError(
                "VISION_DEPLOY_CLASS_MAPPING_INVALID",
                "class_id must be an integer",
            ) from exc
        if class_id < 0 or class_id >= len(names):
            raise VisionModelDeploymentError(
                "VISION_DEPLOY_CLASS_MAPPING_INVALID",
                f"class_id {class_id} is outside trained classes 0..{max(-1, len(names) - 1)}",
            )
        if class_id in seen_ids:
            raise VisionModelDeploymentError(
                "VISION_DEPLOY_CLASS_MAPPING_DUPLICATE",
                f"class_id {class_id} was mapped more than once",
            )
        seen_ids.add(class_id)
        role = str(raw.get("entity_role", "target") or "target").strip()
        if role not in _ALLOWED_ENTITY_ROLES:
            raise VisionModelDeploymentError(
                "VISION_DEPLOY_ENTITY_ROLE_INVALID",
                f"entity_role must be one of {sorted(_ALLOWED_ENTITY_ROLES)}",
            )
        class_name = str(raw.get("class_name", names[class_id]) or names[class_id]).strip()
        if class_name != names[class_id]:
            raise VisionModelDeploymentError(
                "VISION_DEPLOY_CLASS_NAME_MISMATCH",
                f"class_id {class_id}: expected {names[class_id]!r}; got {class_name!r}",
            )
        entity_id = str(raw.get("entity_id", class_name) or class_name).strip()
        if not entity_id:
            raise VisionModelDeploymentError(
                "VISION_DEPLOY_ENTITY_ID_REQUIRED",
                f"class_id {class_id} requires a non-empty entity_id",
            )
        normalized.append(
            {
                "class_id": class_id,
                "class_name": class_name,
                "entity_role": role,
                "entity_id": entity_id,
            }
        )
    normalized.sort(key=lambda item: int(item["class_id"]))
    return tuple(normalized)


def inspect_vision_model_deployment_plan(
    model_blueprint_path: str | Path,
    *,
    model_resource_id: str = "",
    project_root: str | Path | None = None,
    provider_id: str = PRIMARY_WGC_PROVIDER_ID,
) -> dict[str, Any]:
    """Build a read-only deployment plan from one exact approved ModelResource."""

    source = Path(model_blueprint_path).expanduser().resolve(strict=False)
    if not source.is_file():
        raise VisionModelDeploymentError(
            "VISION_DEPLOY_MODEL_BLUEPRINT_NOT_FOUND",
            str(source),
        )

    review = inspect_model_resource_review_context(
        source,
        model_resource_id=str(model_resource_id or ""),
    )
    if str(review.get("approval_status", "") or "") != "approved":
        raise VisionModelDeploymentError(
            "VISION_DEPLOY_MODEL_NOT_APPROVED",
            f"approval_status={review.get('approval_status')!r}",
        )
    compatible = {
        str(item or "").strip()
        for item in list(review.get("compatible_observer_types", []) or [])
        if str(item or "").strip()
    }
    if YOLO_DETECT_OBSERVER not in compatible:
        raise VisionModelDeploymentError(
            "VISION_DEPLOY_YOLO_OBSERVER_INCOMPATIBLE",
            f"compatible_observer_types={sorted(compatible)!r}",
        )

    descriptor = review.get("artifact_descriptor", {})
    descriptor = dict(descriptor) if isinstance(descriptor, Mapping) else {}
    if str(descriptor.get("kind", "") or "") != "yolo_local_artifact_v0_1":
        raise VisionModelDeploymentError(
            "VISION_DEPLOY_YOLO_ARTIFACT_REQUIRED",
            f"artifact kind={descriptor.get('kind')!r}",
        )

    class_names = _normalized_class_names(review)
    # A portable bound stack contains its ModelResources/artifacts, but need not
    # contain the original TrainingJob directory. Retain the author's class
    # labels only for the exact immutable model identity; never infer approval.
    if not review.get("class_names"):
        saved = load_blueprint_v2(source).meta.get("vision_model_deployment", {})
        for row in saved.get("models", []) if isinstance(saved, Mapping) else []:
            if all(str(row.get(k, "")) == str(review.get(k, "")) for k in
                   ("model_resource_id", "resource_revision", "artifact_sha256")):
                labels = tuple(str(x) for x in row.get("class_names", []))
                if len(labels) == len(class_names) and all(labels):
                    class_names = labels
    if not class_names:
        raise VisionModelDeploymentError(
            "VISION_DEPLOY_CLASS_METADATA_REQUIRED",
            "training class_names/class_map are unavailable",
        )

    root = (
        Path(project_root).expanduser().resolve(strict=False)
        if project_root is not None
        else Path.cwd().resolve(strict=False)
    )
    service = GameplayIOProfileService(
        project_root=root,
        node_registry=default_registry(),
    )
    catalog = service.catalog()
    provider = next(
        (
            dict(item)
            for item in list(catalog.get("capture_providers", []) or [])
            if str(item.get("provider_id", "") or "") == str(provider_id)
        ),
        None,
    )
    if provider is None:
        raise VisionModelDeploymentError(
            "VISION_DEPLOY_CAPTURE_PROVIDER_NOT_FOUND",
            str(provider_id),
        )
    if not bool(provider.get("bound_window_compatible", False)):
        raise VisionModelDeploymentError(
            "VISION_DEPLOY_CAPTURE_PROVIDER_NOT_PRIMARY_WINDOW_COMPATIBLE",
            str(provider_id),
        )

    automatic_mapping = (
        [
            {
                "class_id": 0,
                "class_name": class_names[0],
                "entity_role": "target",
                "entity_id": class_names[0],
            }
        ]
        if len(class_names) == 1
        else []
    )
    return {
        "schema": VISION_MODEL_DEPLOYMENT_PLAN_SCHEMA,
        "contract": VISION_MODEL_DEPLOYMENT_CONTRACT,
        "ok": True,
        "model": {
            "blueprint_path": str(source),
            "model_resource_id": str(review.get("model_resource_id", "") or ""),
            "model_role": str(review.get("model_role", "") or ""),
            "resource_revision": str(review.get("resource_revision", "") or ""),
            "artifact_path": str(review.get("artifact_path", "") or ""),
            "artifact_sha256": str(review.get("artifact_sha256", "") or ""),
            "approval_status": "approved",
            "compatible_observer_types": sorted(compatible),
            "class_names": list(class_names),
            "provenance_scope": deepcopy(dict(review.get("scope", {}) or {})),
        },
        "environment": {
            "provider_id": str(provider_id),
            "target_role": "primary",
            "coordinate_space": "window_client",
            "product_window_target_required": True,
            "automatic_backend_selection": False,
            "fallback": False,
        },
        "mapping_required": len(class_names) != 1,
        "automatic_class_mappings": automatic_mapping,
        "runtime_scope_inferred_from_training_provenance": False,
        "observer_profile_scope": {},
        "next_transition": "AUTHOR_OR_REUSE_PRIMARY_WGC_OBSERVATION_BLUEPRINT",
        "binding_authority": False,
        "readiness_mutation_authority": False,
        "admission_authority": False,
        "model_load_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "runner_authority": False,
    }


def _observer_profile_payload(
    *,
    identity_hash: str,
    class_mappings: Sequence[Mapping[str, Any]],
    confidence_threshold: float,
    iou_threshold: float,
    max_detections: int,
) -> tuple[str, str, dict[str, Any]]:
    profile_id = f"observer_profile:vision_model:{identity_hash}"
    resource_id = f"observer_profile_vision_model_{identity_hash}"
    observers: list[dict[str, Any]] = []
    for mapping in class_mappings:
        class_id = int(mapping["class_id"])
        role = str(mapping["entity_role"])
        entity_id = str(mapping["entity_id"])
        observer_id = (
            "yolo_"
            + _slug(str(mapping["class_name"]), fallback=f"class_{class_id}")
            + f"_{class_id}"
        )
        observers.append(
            {
                "observer_id": observer_id,
                "observer_type": YOLO_DETECT_OBSERVER,
                "params": {
                    "confidence_threshold": float(confidence_threshold),
                    "iou_threshold": float(iou_threshold),
                    "max_detections": int(max_detections),
                    "class_filter": [class_id],
                },
                "output": {
                    "kind": "entity_position",
                    "entity_role": role,
                    "entity_id": entity_id,
                    "scene_path": "",
                    "present_value": True,
                    "measurement_unit": "ratio",
                },
                "enabled": True,
            }
        )
    profile = {
        "schema_version": UNIFIED_PERCEPTION_PROFILE_SCHEMA_V2,
        "profile_id": profile_id,
        "source_id": f"vision_model_primary_wgc_{identity_hash}",
        "observation_mode": OBSERVER_SCENE_MODE,
        "observer_evaluation_mode": "all",
        "coordinate_space": "window_client",
        "frame_max_age_ms": 1000,
        "event_ttl_ms": 1000,
        "state_ttl_ms": 1000,
        "target_loss_tolerance_frames": 0,
        "minimum_confidence": float(confidence_threshold),
        "diagnostics": {},
        "capture_backend": {},
        "scope": {},
        "model_binding": {},
        "model_bindings": [],
        "context_activation": {},
        "observers": observers,
    }
    return resource_id, profile_id, profile


def _validate_and_compile_before_commit(project: Any, *, target_path: Path) -> dict[str, Any]:
    registry = default_registry()
    validation = validate_blueprint_authoring_document(
        project,
        registry,
        source_path=target_path,
    )
    if not validation.ok:
        raise VisionModelDeploymentError(
            "VISION_DEPLOY_STANDARD_VALIDATION_FAILED",
            "; ".join(str(item) for item in validation.errors[:20]),
        )
    try:
        preview = compile_blueprint_authoring_preview(
            project,
            registry,
            source_path=target_path,
        )
    except BlueprintAuthoringCompileError as exc:
        raise VisionModelDeploymentError(
            "VISION_DEPLOY_STANDARD_COMPILE_PREVIEW_FAILED",
            f"{exc.code}:{exc}",
        ) from exc

    target_path.parent.mkdir(parents=True, exist_ok=True)
    staging = target_path.with_name(f".{target_path.name}.{uuid.uuid4().hex}.staging")
    try:
        save_blueprint_v2(project, staging)
        compiled = compile_saved_blueprint_product(staging, registry=registry)
        os.replace(staging, target_path)
    except Exception as exc:
        try:
            staging.unlink(missing_ok=True)
        except Exception:
            pass
        if isinstance(exc, VisionModelDeploymentError):
            raise
        raise VisionModelDeploymentError(
            "VISION_DEPLOY_CANONICAL_SAVED_BLUEPRINT_COMPILE_FAILED",
            f"{type(exc).__name__}:{exc}",
        ) from exc

    return {
        "standard_validation_ok": True,
        "standard_compile_preview_ok": True,
        "canonical_saved_blueprint_compile_ok": True,
        "runtime_node_count": len(list(getattr(compiled.plan, "nodes", []) or [])),
        "runtime_edge_count": len(list(getattr(compiled.plan, "edges", []) or [])),
        "runtime_plan_handbuilt": bool(
            dict(getattr(compiled.plan, "meta", {}) or {}).get("runtime_plan_handbuilt", True)
        ),
        "product_path": str(
            dict(getattr(compiled.plan, "meta", {}) or {}).get("product_path", "")
        ),
        "authoring_preview_runtime_node_count": len(
            list(getattr(preview, "nodes", []) or [])
        ),
    }


def author_or_reuse_primary_wgc_observation_blueprint(
    model_blueprint_path: str | Path,
    *,
    model_resource_id: str = "",
    project_root: str | Path | None = None,
    template_root: str | Path | None = None,
    class_mappings: Sequence[Mapping[str, Any]] | None = None,
    confidence_threshold: float = 0.25,
    iou_threshold: float = 0.45,
    max_detections: int = 100,
) -> dict[str, Any]:
    """Author or reuse one deterministic formal Primary-WGC observation Blueprint.

    This is the VD1 hard stop. The target contains the formal capture resource
    graph and yolo ObserverProfile, but no ModelResource binding yet.
    """

    threshold = max(0.0, min(1.0, float(confidence_threshold)))
    iou = max(0.0, min(1.0, float(iou_threshold)))
    maximum = max(1, min(2000, int(max_detections)))

    root = (
        Path(project_root).expanduser().resolve(strict=False)
        if project_root is not None
        else Path.cwd().resolve(strict=False)
    )
    plan = inspect_vision_model_deployment_plan(
        model_blueprint_path,
        model_resource_id=model_resource_id,
        project_root=root,
        provider_id=PRIMARY_WGC_PROVIDER_ID,
    )
    model = dict(plan["model"])
    normalized_mappings = _normalize_class_mappings(
        list(model.get("class_names", []) or []),
        class_mappings,
    )

    service = GameplayIOProfileService(
        project_root=root,
        template_root=template_root,
        node_registry=default_registry(),
    )
    base = service.author_observation_profile(provider_id=PRIMARY_WGC_PROVIDER_ID)
    base_path = Path(str(base.get("blueprint_path", "") or "")).resolve(strict=False)
    if not base_path.is_file():
        raise VisionModelDeploymentError(
            "VISION_DEPLOY_PRIMARY_WGC_AUTHORING_FAILED",
            str(base_path),
        )
    base_inspection = service.inspect_observation_blueprint(
        source_blueprint_path=base_path,
    )
    if str(base_inspection.get("provider_id", "") or "") != PRIMARY_WGC_PROVIDER_ID:
        raise VisionModelDeploymentError(
            "VISION_DEPLOY_PRIMARY_WGC_PROVIDER_MISMATCH",
            str(base_inspection.get("provider_id", "") or ""),
        )
    if str(base_inspection.get("target_role", "") or "") != "primary":
        raise VisionModelDeploymentError(
            "VISION_DEPLOY_PRIMARY_TARGET_ROLE_REQUIRED",
            str(base_inspection.get("target_role", "") or ""),
        )

    identity = {
        "schema": VISION_MODEL_DEPLOYMENT_AUTHORING_SCHEMA,
        "base_blueprint_sha256": _sha256_file(base_path),
        "provider_id": PRIMARY_WGC_PROVIDER_ID,
        "model_resource_id": str(model["model_resource_id"]),
        "resource_revision": str(model["resource_revision"]),
        "artifact_sha256": str(model["artifact_sha256"]),
        "class_mappings": [dict(item) for item in normalized_mappings],
        "confidence_threshold": threshold,
        "iou_threshold": iou,
        "max_detections": maximum,
    }
    identity_hash = _hash12(identity)
    target = (
        root
        / "generated_blueprints"
        / "vision_model_deployment"
        / f"primary_wgc_yolo.{identity_hash}.blueprint_v2.json"
    ).resolve(strict=False)

    if target.is_file():
        existing = load_blueprint_v2(target)
        meta = dict(getattr(existing, "meta", {}) or {})
        authored_meta = meta.get("vision_model_deployment")
        authored_meta = (
            dict(authored_meta)
            if isinstance(authored_meta, Mapping)
            else {}
        )
        if str(authored_meta.get("identity_hash", "") or "") != identity_hash:
            raise VisionModelDeploymentError(
                "VISION_DEPLOY_REUSE_IDENTITY_MISMATCH",
                str(target),
            )
        inspection = service.inspect_observation_blueprint(
            source_blueprint_path=target,
        )
        if not bool(inspection.get("observer_attached", False)):
            raise VisionModelDeploymentError(
                "VISION_DEPLOY_REUSE_OBSERVER_MISSING",
                str(target),
            )
        return {
            "schema": VISION_MODEL_DEPLOYMENT_AUTHORING_SCHEMA,
            "contract": VISION_MODEL_DEPLOYMENT_CONTRACT,
            "ok": True,
            "reused": True,
            "blueprint_path": str(target),
            "identity_hash": identity_hash,
            "model_resource_id": str(model["model_resource_id"]),
            "resource_revision": str(model["resource_revision"]),
            "class_mappings": [dict(item) for item in normalized_mappings],
            "confidence_threshold": threshold,
            "iou_threshold": iou,
            "max_detections": maximum,
            "observation_graph": inspection,
            "next_transition": "TW4_EXPLICIT_BINDING",
            "binding_present": bool(
                any(
                    getattr(resource, "resource_type", "") == "model_resource"
                    and str(dict(getattr(resource, "value", {}) or {}).get("model_resource_id", "") or "")
                    == str(model["model_resource_id"])
                    for resource in list(getattr(existing, "resources", []) or [])
                )
            ),
            "runner_authority": False,
            "capture_authority": False,
            "input_authority": False,
        }

    base_project = load_blueprint_v2(base_path)
    authored = deepcopy(base_project)
    resource_id, profile_id, profile = _observer_profile_payload(
        identity_hash=identity_hash,
        class_mappings=normalized_mappings,
        confidence_threshold=threshold,
        iou_threshold=iou,
        max_detections=maximum,
    )
    if any(str(item.id) == resource_id for item in list(authored.resources or [])):
        raise VisionModelDeploymentError(
            "VISION_DEPLOY_OBSERVER_PROFILE_RESOURCE_COLLISION",
            resource_id,
        )
    authored.resources.append(
        BlueprintV2Resource(
            id=resource_id,
            resource_type="observer_profile",
            name="Vision Model · Primary WGC ObserverProfile",
            value=deepcopy(profile),
            note="Generated by the normal Vision Model Deployment Wizard authoring seam.",
        )
    )
    authored.name = (
        f"Vision Model Primary WGC · {model['model_resource_id']} · "
        f"{model['resource_revision']}"
    )
    authored.meta.setdefault("vision_model_deployment", {})
    authored.meta["vision_model_deployment"] = {
        **deepcopy(identity),
        "identity_hash": identity_hash,
        "observer_profile_resource_id": resource_id,
        "observer_profile_id": profile_id,
        "observer_ids": [
            str(item["observer_id"])
            for item in list(profile.get("observers", []) or [])
        ],
        "runtime_scope_inferred_from_training_provenance": False,
        "binding_authority": False,
        "admission_authority": False,
    }
    authored.meta["gameplay_observation_authoring_mode"] = (
        "vision_model_deployment_primary_wgc"
    )
    try:
        attachment = attach_scene_profile_resource(
            authored,
            resource_id=resource_id,
            registry=default_registry(),
        )
    except Exception as exc:
        raise VisionModelDeploymentError(
            "VISION_DEPLOY_OBSERVER_PROFILE_ATTACHMENT_FAILED",
            f"{type(exc).__name__}:{exc}",
        ) from exc

    compile_evidence = _validate_and_compile_before_commit(
        authored,
        target_path=target,
    )
    inspection = service.inspect_observation_blueprint(
        source_blueprint_path=target,
    )
    if not bool(inspection.get("observer_attached", False)):
        raise VisionModelDeploymentError(
            "VISION_DEPLOY_AUTHORED_OBSERVER_MISSING",
            str(target),
        )

    return {
        "schema": VISION_MODEL_DEPLOYMENT_AUTHORING_SCHEMA,
        "contract": VISION_MODEL_DEPLOYMENT_CONTRACT,
        "ok": True,
        "reused": False,
        "blueprint_path": str(target),
        "identity_hash": identity_hash,
        "model_resource_id": str(model["model_resource_id"]),
        "resource_revision": str(model["resource_revision"]),
        "class_mappings": [dict(item) for item in normalized_mappings],
        "confidence_threshold": threshold,
        "iou_threshold": iou,
        "max_detections": maximum,
        "observer_profile_resource_id": resource_id,
        "observer_profile_id": profile_id,
        "observer_ids": [
            str(item["observer_id"])
            for item in list(profile.get("observers", []) or [])
        ],
        "observation_graph": inspection,
        "scene_profile_attachment": attachment,
        **compile_evidence,
        "next_transition": "TW4_EXPLICIT_BINDING",
        "binding_present": False,
        "runner_authority": False,
        "capture_authority": False,
        "input_authority": False,
    }


def deployment_model_rows(metadata: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Authoring identity projection, not a registry or runtime permission."""
    rows = deepcopy(list(metadata.get("models", []) or [dict(metadata)]))
    ids, observers = set(), set()
    for row in rows:
        for key in ("model_resource_id", "resource_revision", "artifact_sha256", "observer_ids"):
            if not row.get(key):
                raise VisionModelDeploymentError("VISION_STACK_MODEL_IDENTITY_REQUIRED", key)
        mid = row["model_resource_id"]
        if mid in ids:
            raise VisionModelDeploymentError("VISION_STACK_DUPLICATE_MODEL_ID", mid)
        ids.add(mid)
        for oid in row["observer_ids"]:
            if not oid or oid in observers:
                raise VisionModelDeploymentError("VISION_STACK_DUPLICATE_OBSERVER_ID", str(oid))
            observers.add(oid)
    if observers != set(metadata.get("observer_ids", [])):
        raise VisionModelDeploymentError("VISION_STACK_OBSERVER_TOPOLOGY_DRIFT")
    return rows


def author_multi_yolo_observation_blueprint(selections: Sequence[Mapping[str, Any]], *,
                                           project_root: str | Path,
                                           template_root: str | Path | None = None) -> dict[str, Any]:
    """Create a NEW normal observation definition; never replace an active one.

    Models stay unbound/unadmitted until separate TW4/RM1 human confirmations.
    All models share the one existing Primary-WGC capture resource graph.
    """
    if not selections:
        raise VisionModelDeploymentError("VISION_STACK_MODELS_REQUIRED")
    root = Path(project_root).resolve()
    rows, observers, models_seen = [], [], set()
    for selection in selections:
        plan = inspect_vision_model_deployment_plan(selection["model_blueprint_path"],
            model_resource_id=selection.get("model_resource_id", ""), project_root=root)
        model = dict(plan["model"])
        for key in ("resource_revision", "artifact_sha256"):
            if selection.get(key) and selection[key] != model[key]:
                raise VisionModelDeploymentError("VISION_STACK_MODEL_IDENTITY_DRIFT", model["model_resource_id"]+":"+key)
        mid = model["model_resource_id"]
        if mid in models_seen:
            raise VisionModelDeploymentError("VISION_STACK_DUPLICATE_MODEL_ID", mid)
        models_seen.add(mid)
        mappings = _normalize_class_mappings(model["class_names"], selection.get("class_mappings"))
        threshold = float(selection.get("confidence_threshold", .25))
        iou = float(selection.get("iou_threshold", .45))
        maximum = int(selection.get("max_detections", 100))
        if not 0 < threshold <= 1 or not 0 <= iou <= 1 or not 1 <= maximum <= 2000:
            raise VisionModelDeploymentError("VISION_STACK_OBSERVER_LIMITS_INVALID", mid)
        _, _, sub = _observer_profile_payload(identity_hash=_hash12(mid), class_mappings=mappings,
            confidence_threshold=threshold, iou_threshold=iou, max_detections=maximum)
        for observer in sub["observers"]:
            observer["observer_id"] = "model_"+_hash12(mid)+"_"+observer["observer_id"]
        observers.extend(sub["observers"])
        rows.append({**model, "class_mappings":list(mappings), "confidence_threshold":threshold,
                     "iou_threshold":iou, "max_detections":maximum,
                     "observer_ids":[o["observer_id"] for o in sub["observers"]]})
    service = GameplayIOProfileService(project_root=root, template_root=template_root, node_registry=default_registry())
    base = service.author_observation_profile(provider_id=PRIMARY_WGC_PROVIDER_ID)
    project = load_blueprint_v2(base["blueprint_path"])
    # A failed multi-model observation must be an explicit failed product run,
    # not the capture template's informational failure log ending successfully.
    scene_ids={n.id for n in project.nodes if n.spec=="orchestrator.scene_state_source"}
    failure_ids={e.dst_node for e in project.edges if e.kind=="exec" and e.src_node in scene_ids and e.src_port=="failure"}
    for node in project.nodes:
        if node.id in failure_ids and node.spec=="core.log":
            node.spec="core.fail"
            node.params={"reason":"MULTI_YOLO_OBSERVATION_FAILED — inspect exact observer/model diagnostics; no input authorized"}
    from automation_studio.project_editing_identity import assign_new_project_editing_identity
    assign_new_project_editing_identity(project)
    token = uuid.uuid4().hex
    rid, pid, profile = _observer_profile_payload(identity_hash=token, class_mappings=rows[0]["class_mappings"],
        confidence_threshold=.25, iou_threshold=.45, max_detections=100)
    profile.update(observers=observers, minimum_confidence=min(r["confidence_threshold"] for r in rows))
    project.resources.append(BlueprintV2Resource(rid, "observer_profile", name="Multi-YOLO Observer Stack", value=profile))
    attach_scene_profile_resource(project, resource_id=rid, registry=default_registry())
    # Use the existing temporal Owner to give current-frame entities proper
    # track/source lineage. This does not grant room identity or input authority.
    from automation_studio.formal_resource_authoring import default_formal_resource_value
    temporal_id="temporal_multi_yolo_"+token
    temporal=default_formal_resource_value("temporal_scene_profile",temporal_id)
    temporal.update(enabled=True,loss_tolerance_frames=0,reset_on_source_identity_change=True)
    project.resources.append(BlueprintV2Resource(temporal_id,"temporal_scene_profile",value=temporal))
    attach_scene_profile_resource(project,resource_id=temporal_id,registry=default_registry())
    project.name = "Multi-YOLO Observer Stack · "+str(len(rows))+" models"
    target = root/"generated_blueprints"/"vision_model_deployment"/f"multi_yolo.{token}.blueprint_v2.json"
    # Source paths are authoring locators only. After TW4 imports the immutable
    # resources, reopening prefers those portable copies in the saved definition.
    for row in rows:
        source = row.pop("blueprint_path")
        try:row["model_blueprint_path"] = os.path.relpath(source, target.parent)
        except ValueError:
            # TW4 explicitly copies/verifies immutable artifacts at Bind; this
            # is an external authoring locator until that confirmed import.
            row["model_blueprint_path"] = source
        row.pop("artifact_path", None)
    metadata = dict(identity_hash=token, models=rows, observer_profile_id=pid,
                    observer_profile_resource_id=rid, observer_ids=[o["observer_id"] for o in observers])
    deployment_model_rows(metadata)
    project.meta["vision_model_deployment"] = metadata
    project.meta["gameplay_observation_authoring_mode"] = "multi_yolo_primary_wgc"
    target.parent.mkdir(parents=True, exist_ok=True)
    # Reuse standard authoring validation/compile, then no-clobber publication.
    with tempfile.TemporaryDirectory(prefix=".multi-yolo-", dir=target.parent) as temp:
        staged = Path(temp)/target.name
        evidence = _validate_and_compile_before_commit(project, target_path=staged)
        os.link(staged, target)
    return dict(schema=VISION_MODEL_DEPLOYMENT_AUTHORING_SCHEMA,contract=VISION_MODEL_DEPLOYMENT_CONTRACT,
                ok=True, blueprint_path=str(target), model_count=len(rows), models=rows,
                observer_profile_id=pid, observer_ids=metadata["observer_ids"],
                input_authority=False, model_loaded=False, runtime_model_admitted=False, **evidence)


def inspect_multi_yolo_configuration(target_blueprint_path: str | Path) -> dict[str, Any]:
    """Reopen a draft/bound stack, including existing non-wizard bound profiles."""
    target = Path(target_blueprint_path).resolve()
    project = load_blueprint_v2(target)
    metadata = project.meta.get("vision_model_deployment", {})
    if metadata.get("models"):
        rows = deployment_model_rows(metadata)
        profile_id=metadata["observer_profile_id"]
        profiles=[r.value for r in project.resources if r.resource_type=="observer_profile"
                  and r.value.get("profile_id")==metadata["observer_profile_id"]]
        if len(profiles)!=1:raise VisionModelDeploymentError("VISION_STACK_EXACT_PROFILE_REQUIRED")
        by_id={o["observer_id"]:o for o in profiles[0].get("observers", [])}
        if set(by_id)!=set(metadata["observer_ids"]):
            raise VisionModelDeploymentError("VISION_STACK_OBSERVER_TOPOLOGY_DRIFT")
        for row in rows:
            mappings=[];limits=[]
            for oid in row["observer_ids"]:
                observer=by_id[oid];params=observer.get("params",{})
                if observer.get("observer_type")!=YOLO_DETECT_OBSERVER:
                    raise VisionModelDeploymentError("VISION_STACK_YOLO_SLOT_REQUIRED",oid)
                for cid in params.get("class_filter",[]):
                    if not 0<=cid<len(row["class_names"]):
                        raise VisionModelDeploymentError("VISION_STACK_CLASS_MAPPING_INVALID",oid)
                    mappings.append(dict(class_id=cid,class_name=row["class_names"][cid],
                        entity_role=observer["output"]["entity_role"],entity_id=observer["output"]["entity_id"]))
                limits.append(tuple(params.get(k,v) for k,v in
                    [("confidence_threshold",.25),("iou_threshold",.45),("max_detections",100)]))
            if len(set(limits))!=1:
                raise VisionModelDeploymentError("VISION_STACK_PER_OBSERVER_LIMITS_REQUIRE_ADVANCED",row["model_resource_id"])
            row.update(class_mappings=mappings,**dict(zip(
                ["confidence_threshold","iou_threshold","max_detections"],limits[0])))
    else:
        # Existing observation definitions remain usable; model bindings and
        # profile outputs, not Project's single default model, define the stack.
        profiles = [r.value for r in project.resources if r.resource_type == "observer_profile"]
        if len(profiles) != 1:
            raise VisionModelDeploymentError("VISION_STACK_EXACT_PROFILE_REQUIRED")
        profile = profiles[0]; grouped = {};profile_id=profile["profile_id"]
        by_id = {o["observer_id"]:o for o in profile.get("observers", [])}
        for binding in profile.get("model_bindings", []):
            observer = by_id[binding["observer_id"]]
            if observer.get("observer_type") != YOLO_DETECT_OBSERVER:continue
            mid = binding["model_resource_id"]
            model = inspect_vision_model_deployment_plan(target, model_resource_id=mid)["model"]
            row = grouped.setdefault(mid, {**model, "model_blueprint_path":str(target),
                "class_mappings":[], "observer_ids":[], **{k:observer.get("params", {}).get(k, v)
                for k,v in [("confidence_threshold",.25),("iou_threshold",.45),("max_detections",100)]}})
            for cid in observer.get("params", {}).get("class_filter", []):
                row["class_mappings"].append(dict(class_id=cid, class_name=model["class_names"][cid],
                    entity_role=observer["output"]["entity_role"], entity_id=observer["output"]["entity_id"]))
            row["observer_ids"].append(observer["observer_id"])
        rows = list(grouped.values())
        covered={oid for r in rows for oid in r["observer_ids"]}
        expected={o["observer_id"] for o in profile.get("observers",[]) if o.get("observer_type")==YOLO_DETECT_OBSERVER}
        if covered!=expected:
            raise VisionModelDeploymentError("VISION_STACK_UNBOUND_SLOT_REQUIRES_MODEL_SELECTION",str(sorted(expected-covered)))
    resource_ids = {r.value.get("model_resource_id") for r in project.resources if r.resource_type=="model_resource"}
    configurations=[]
    for row in rows:
        source = target if row["model_resource_id"] in resource_ids else target.parent/row["model_blueprint_path"]
        configurations.append({**row, "model_blueprint_path":str(source.resolve())})
    return dict(schema=VISION_MODEL_DEPLOYMENT_PLAN_SCHEMA,contract=VISION_MODEL_DEPLOYMENT_CONTRACT,
                blueprint_path=str(target), models=configurations,
                observer_profile_id=profile_id,observer_ids=[o for r in rows for o in r["observer_ids"]],
                target_blueprint_sha256=_sha256_file(target), model_count=len(configurations))


def inspect_vision_deployment_identity(target: Path) -> dict[str, Any]:
    """Reuse ordinary bound definitions; wizard metadata grants no authority."""
    raw=load_blueprint_v2(target).meta.get("vision_model_deployment",{})
    if raw:return deepcopy(dict(raw))
    configuration=inspect_multi_yolo_configuration(target)
    if not configuration["models"]:
        raise VisionModelDeploymentError("VISION_STACK_BOUND_MODELS_REQUIRED")
    return dict(models=configuration["models"],identity_hash=configuration["target_blueprint_sha256"],
                observer_profile_id=configuration["observer_profile_id"],observer_ids=configuration["observer_ids"])


def vision_model_deployment_authority_facts() -> dict[str, bool]:
    return {
        "read_only_deployment_planning": True,
        "primary_wgc_observation_blueprint_authoring": True,
        "ordinary_observer_profile_authoring": True,
        "yolo_detect_observer_authoring": True,
        "standard_validator_required": True,
        "canonical_saved_blueprint_compiler_required": True,
        "model_approval_authority": False,
        "observer_profile_binding_authority": False,
        "binding_readiness_mutation_authority": False,
        "runtime_model_admission_authority": False,
        "runtime_model_replacement_authority": False,
        "model_load_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "game_specific_logic": False,
    }


__all__ = [
    "VISION_MODEL_DEPLOYMENT_PLAN_SCHEMA",
    "VISION_MODEL_DEPLOYMENT_AUTHORING_SCHEMA",
    "VISION_MODEL_DEPLOYMENT_CONTRACT",
    "PRIMARY_WGC_PROVIDER_ID",
    "VisionModelDeploymentError",
    "inspect_vision_model_deployment_plan",
    "author_or_reuse_primary_wgc_observation_blueprint",
    "author_multi_yolo_observation_blueprint",
    "inspect_multi_yolo_configuration",
    "vision_model_deployment_authority_facts",
]
