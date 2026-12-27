from __future__ import annotations

"""VD4 one-shot SceneState verification for Vision Model Deployment.

This seam intentionally delegates the real observation to the already-existing
Desktop Shell -> Resident typed controls:

1. inspect the exact saved observation Blueprint through Gameplay I/O inspection;
2. configure that exact Blueprint as Resident ON_DEMAND observation;
3. request exactly one existing Resident Observe Once cycle.

No capture backend, model runtime, RuntimePlan, Runner, or input implementation is
created here. Runtime model admission remains enforced by the existing approved
model materializer when Resident materializes the shared read-only perception
product.
"""

from copy import deepcopy
from pathlib import Path
from typing import Any, Mapping

from automation_studio.vision_model_deployment_admission_product import (
    inspect_vision_model_admission_plan,
)


VISION_MODEL_OBSERVE_PLAN_SCHEMA = "vision_model_observe_plan_v0_1"
VISION_MODEL_OBSERVE_RESULT_SCHEMA = "vision_model_observe_result_v0_1"
VISION_MODEL_OBSERVE_CONTRACT = (
    "vd3_exact_admission_existing_gameplay_observation_inspection_then_resident_"
    "configure_on_demand_and_observe_once_with_exact_detached_visual_shared_readonly_perception_no_direct_"
    "capture_no_direct_model_runtime_no_input_no_second_runner_v0_2"
)


class VisionModelObserveError(RuntimeError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise VisionModelObserveError(code, type(value).__name__)
    return deepcopy(dict(value))


def _call(controller: Any, method_name: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
    method = getattr(controller, method_name, None)
    if not callable(method):
        raise VisionModelObserveError(
            "VISION_OBSERVE_TYPED_CONTROL_REQUIRED",
            method_name,
        )
    try:
        return _mapping(
            method(*args, **kwargs),
            code=f"VISION_OBSERVE_{method_name.upper()}_RESULT_INVALID",
        )
    except VisionModelObserveError:
        raise
    except Exception as exc:
        raise VisionModelObserveError(
            f"VISION_OBSERVE_{method_name.upper()}_FAILED",
            f"{type(exc).__name__}:{exc}",
        ) from exc


def inspect_vision_model_observe_plan(
    controller: Any,
    target_blueprint_path: str | Path,
) -> dict[str, Any]:
    """Read-only VD4 preflight over VD3 admission + formal observation graph."""

    target = Path(target_blueprint_path).expanduser().resolve(strict=False)
    if not target.is_file():
        raise VisionModelObserveError(
            "VISION_OBSERVE_TARGET_BLUEPRINT_NOT_FOUND",
            str(target),
        )

    admission = inspect_vision_model_admission_plan(target)
    if int(admission.get("ready_unadmitted_count", 0) or 0) != 0:
        raise VisionModelObserveError(
            "VISION_OBSERVE_EXACT_RUNTIME_ADMISSION_REQUIRED",
            f"pending={admission.get('ready_unadmitted_count')!r}",
        )

    inspection = _call(
        controller,
        "inspect_gameplay_observation_blueprint",
        source_blueprint_path=target,
    )
    inspected_path = str(inspection.get("blueprint_path", "") or "").strip()
    if inspected_path:
        try:
            same_path = Path(inspected_path).expanduser().resolve(strict=False) == target
        except Exception:
            same_path = False
        if not same_path:
            raise VisionModelObserveError(
                "VISION_OBSERVE_INSPECTION_TARGET_MISMATCH",
                f"expected={target}; actual={inspected_path}",
            )

    provider_id = str(inspection.get("provider_id", "") or "")
    target_role = str(inspection.get("target_role", "") or "")
    if provider_id != "wgc_window":
        raise VisionModelObserveError(
            "VISION_OBSERVE_PRIMARY_WGC_REQUIRED",
            f"provider_id={provider_id!r}",
        )
    if target_role != "primary":
        raise VisionModelObserveError(
            "VISION_OBSERVE_PRIMARY_TARGET_REQUIRED",
            f"target_role={target_role!r}",
        )
    if not bool(inspection.get("observer_attached", False)):
        raise VisionModelObserveError("VISION_OBSERVE_OBSERVER_PROFILE_REQUIRED")
    if not bool(inspection.get("resource_graph_capture_parity", False)):
        raise VisionModelObserveError("VISION_OBSERVE_CAPTURE_RESOURCE_GRAPH_REQUIRED")
    if not bool(inspection.get("resource_graph_observer_parity", False)):
        raise VisionModelObserveError("VISION_OBSERVE_OBSERVER_RESOURCE_GRAPH_REQUIRED")

    target_snapshot: dict[str, Any] = {}
    # KoyoriDesktopShellController exposes the Resident-owned ProductWindowTarget
    # snapshot as window_target_status().  Keep this projection diagnostics-only:
    # the actual observation path still resolves/validates the exact runtime lease.
    method = getattr(controller, "window_target_status", None)
    if callable(method):
        try:
            raw = method()
            if isinstance(raw, Mapping):
                target_snapshot = deepcopy(dict(raw))
        except Exception:
            # ProductWindowTarget materialization remains enforced by the actual
            # observation path. Snapshot projection is diagnostics only.
            target_snapshot = {}

    return {
        "schema": VISION_MODEL_OBSERVE_PLAN_SCHEMA,
        "contract": VISION_MODEL_OBSERVE_CONTRACT,
        "ok": True,
        "target_blueprint_path": str(target),
        "model_resource_id": str(admission.get("model_resource_id", "") or ""),
        "models": deepcopy(list(admission.get("models", []) or [])),
        "resource_revision": str(admission.get("resource_revision", "") or ""),
        "observer_profile_id": str(admission.get("observer_profile_id", "") or ""),
        "observer_ids": list(admission.get("observer_ids", []) or []),
        "all_expected_slots_admitted": True,
        "observation_graph": inspection,
        "provider_id": provider_id,
        "target_role": target_role,
        "window_target_snapshot": target_snapshot,
        "next_transition": "RESIDENT_CONFIGURE_ON_DEMAND_THEN_OBSERVE_ONCE",
        "direct_capture_authority": False,
        "direct_model_runtime_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "second_capture_producer": False,
    }


def observe_vision_model_deployment_once(
    controller: Any,
    target_blueprint_path: str | Path,
) -> dict[str, Any]:
    """Configure exact VD4 target and request one existing Resident observation."""

    plan = inspect_vision_model_observe_plan(controller, target_blueprint_path)
    target = Path(str(plan["target_blueprint_path"])).resolve(strict=False)

    configured = _call(
        controller,
        "configure_observation",
        source_blueprint_path=target,
        mode="ON_DEMAND",
    )
    configured_path = str(configured.get("source_blueprint_path", "") or "").strip()
    if configured_path:
        try:
            same_path = Path(configured_path).expanduser().resolve(strict=False) == target
        except Exception:
            same_path = False
        if not same_path:
            raise VisionModelObserveError(
                "VISION_OBSERVE_CONFIGURED_SOURCE_MISMATCH",
                f"expected={target}; actual={configured_path}",
            )
    configured_mode = str(configured.get("configured_mode", "") or "").upper()
    if configured_mode and configured_mode != "ON_DEMAND":
        raise VisionModelObserveError(
            "VISION_OBSERVE_ON_DEMAND_CONFIGURATION_REQUIRED",
            configured_mode,
        )

    visual_packet: dict[str, Any] = {}
    visual_method = getattr(controller, "observe_once_with_visual", None)
    if callable(visual_method):
        visual_packet = _call(controller, "observe_once_with_visual")
        if not bool(visual_packet.get("ok", False)):
            raise VisionModelObserveError(
                "VISION_OBSERVE_RESIDENT_VISUAL_CYCLE_FAILED",
                str(visual_packet.get("reason", "") or "unknown"),
            )
        observed_raw = visual_packet.get("observation", {})
        observed = _mapping(
            observed_raw,
            code="VISION_OBSERVE_PAIRED_OBSERVATION_RESULT_INVALID",
        )
    else:
        # Compatibility for narrow test doubles/older shell adapters only.
        # Product Desktop Shell exposes observe_once_with_visual.
        observed = _call(controller, "observe_once")

    observed_source = str(observed.get("source_blueprint_path", "") or "").strip()
    if observed_source:
        try:
            same_source = Path(observed_source).expanduser().resolve(strict=False) == target
        except Exception:
            same_source = False
        if not same_source:
            raise VisionModelObserveError(
                "VISION_OBSERVE_RESULT_SOURCE_MISMATCH",
                f"expected={target}; actual={observed_source}",
            )
    if not bool(observed.get("ok", False)):
        raise VisionModelObserveError(
            "VISION_OBSERVE_RESIDENT_CYCLE_FAILED",
            str(observed.get("reason", "") or "unknown"),
        )

    scene = observed.get("scene_state", {})
    if not isinstance(scene, Mapping):
        raise VisionModelObserveError(
            "VISION_OBSERVE_SCENESTATE_MAPPING_REQUIRED",
            type(scene).__name__,
        )
    summary_raw = observed.get("session_summary", {})
    summary = deepcopy(dict(summary_raw)) if isinstance(summary_raw, Mapping) else {}
    model_summary_raw = summary.get("approved_model_runtime", {})
    model_summary = (
        deepcopy(dict(model_summary_raw))
        if isinstance(model_summary_raw, Mapping)
        else {}
    )
    diagnostics_raw = model_summary.get("observer_diagnostics", {})
    detection_diagnostics: list[dict[str, Any]] = []
    if isinstance(diagnostics_raw, Mapping):
        if str(diagnostics_raw.get("schema", "") or "").startswith(
            "approved_yolo_detection_diagnostics_"
        ):
            detection_diagnostics.append(deepcopy(dict(diagnostics_raw)))
        else:
            for _observer_id, value in sorted(
                diagnostics_raw.items(), key=lambda item: str(item[0])
            ):
                if isinstance(value, Mapping):
                    detection_diagnostics.append(deepcopy(dict(value)))
    scene_entities_raw = scene.get("entities", [])
    if isinstance(scene_entities_raw, list):
        scene_entity_count = len(scene_entities_raw)
    elif isinstance(scene_entities_raw, Mapping):
        scene_entity_count = len(scene_entities_raw)
    else:
        scene_entity_count = 0
    highest_accepted_confidence = max(
        (
            float(item.get("highest_accepted_confidence", 0.0) or 0.0)
            for item in detection_diagnostics
        ),
        default=0.0,
    )
    accepted_detection_count = sum(
        int(item.get("accepted_detection_count", 0) or 0)
        for item in detection_diagnostics
    )
    worker_detection_count = sum(
        int(
            item.get(
                "worker_detection_count",
                item.get("accepted_detection_count", 0),
            )
            or 0
        )
        for item in detection_diagnostics
    )
    canonical_detection_count = sum(
        int(
            item.get(
                "canonical_detection_count",
                item.get("projected_detection_count", 0),
            )
            or 0
        )
        for item in detection_diagnostics
    )
    duplicate_suppressed_count = sum(
        int(item.get("duplicate_suppressed_count", 0) or 0)
        for item in detection_diagnostics
    )

    return {
        "schema": VISION_MODEL_OBSERVE_RESULT_SCHEMA,
        "contract": VISION_MODEL_OBSERVE_CONTRACT,
        "ok": True,
        "status": "SCENESTATE_OBSERVED",
        "target_blueprint_path": str(target),
        "model_resource_id": str(plan.get("model_resource_id", "") or ""),
        "configured_models": deepcopy(list(plan.get("models", []) or [])),
        "model_runtime_state": model_summary,
        "observer_profile_id": str(plan.get("observer_profile_id", "") or ""),
        "observer_ids": list(plan.get("observer_ids", []) or []),
        "configured_observation": configured,
        "observation_graph": deepcopy(dict(plan.get("observation_graph", {}) or {})),
        "resident_observation": observed,
        "visual_artifact": deepcopy(
            dict(visual_packet.get("artifact", {}) or {})
            if isinstance(visual_packet.get("artifact", {}), Mapping)
            else {}
        ),
        "visual_artifacts": [
            deepcopy(dict(item))
            for item in list(visual_packet.get("artifacts", []) or [])
            if isinstance(item, Mapping)
        ],
        "single_detached_source_frame": bool(
            visual_packet.get("single_detached_source_frame", False)
        ),
        "scene_state": deepcopy(dict(scene)),
        "observation_session_id": str(observed.get("observation_session_id", "") or ""),
        "observed_at_ms": int(observed.get("observed_at_ms", 0) or 0),
        "approved_model_runtime_present": bool(
            summary.get("approved_model_runtime_present", False)
        ),
        "model_runtime_summary": model_summary,
        "inference_count": int(model_summary.get("inference_count", 0) or 0),
        "detection_count": int(model_summary.get("detection_count", 0) or 0),
        "worker_detection_count": int(worker_detection_count),
        "accepted_detection_count": int(accepted_detection_count),
        "canonical_detection_count": int(canonical_detection_count),
        "duplicate_suppressed_count": int(duplicate_suppressed_count),
        "highest_accepted_confidence": float(highest_accepted_confidence),
        "detection_diagnostics": detection_diagnostics,
        "scene_entity_count": int(scene_entity_count),
        "runtime_model_admission_enforced": bool(
            model_summary.get("runtime_model_admission_enforced", False)
        ),
        "scene_match_required_for_success": False,
        "no_detection_is_not_transport_failure": True,
        "direct_capture": False,
        "direct_model_runtime": False,
        "runtime_plan_handbuilt": False,
        "runner_started_by_wizard": False,
        "input_sent": False,
        "second_capture_producer": False,
    }


def vision_model_observe_authority_facts() -> dict[str, bool]:
    return {
        "existing_resident_observation_route_only": True,
        "existing_gameplay_observation_inspection_only": True,
        "exact_runtime_admission_required": True,
        "configure_on_demand_via_typed_control": True,
        "observe_once_via_typed_control": True,
        "exact_detached_visual_via_existing_resident_pairing": True,
        "visual_artifact_projection_only": True,
        "accepted_detection_diagnostics_projection_only": True,
        "pre_threshold_candidate_inference": False,
        "direct_capture_authority": False,
        "direct_model_runtime_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "second_capture_producer": False,
    }


__all__ = [
    "VISION_MODEL_OBSERVE_PLAN_SCHEMA",
    "VISION_MODEL_OBSERVE_RESULT_SCHEMA",
    "VISION_MODEL_OBSERVE_CONTRACT",
    "VisionModelObserveError",
    "inspect_vision_model_observe_plan",
    "observe_vision_model_deployment_once",
    "vision_model_observe_authority_facts",
]
