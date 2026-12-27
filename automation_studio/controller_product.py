from __future__ import annotations

import re
import math
import threading
import time
from collections import deque
from copy import deepcopy
from dataclasses import dataclass, field, replace
from statistics import median
from types import MappingProxyType, SimpleNamespace
from typing import Any, Callable, Mapping

from automation_studio.game_control_profile import (
    GAME_CONTROL_PROFILE_RESOURCE_TYPE,
    MOUSE_WHEEL_BINDINGS,
    GameControlProfile,
    SemanticControlAction,
)
from automation_studio.active_goal_dispatch import (
    ExecutorBinding,
    GoalDispatchReceipt,
    normalize_executor_binding,
    normalize_goal_dispatch_receipt,
)
from automation_studio.action_effect_verification import (
    causal_effect_verdict,
    causal_scene_boundary,
)
from automation_studio.semantic_action_executor import SemanticActionExecutor, VerificationSpec
from automation_studio.output_dispatch_final_admission import (
    OUTPUT_DISPATCH_FINAL_ADMISSION_CONTRACT,
    evaluate_output_dispatch_final_admission,
)
from automation_studio.intent_arbiter import scene_identity_from_scene_state
from automation_studio.nodes.task_flow import (
    TIMED_DIRECTIONAL_ACTION,
    TIMED_DIRECTIONAL_ACTION_MODES,
    TIMED_DIRECTIONAL_BINDING_PARAM,
    TIMED_DIRECTIONAL_DEFAULT_TAP_GAP_MS,
    TIMED_DIRECTIONAL_DEFAULT_TAP_HOLD_MS,
    TIMED_DIRECTIONAL_EXECUTOR_REF,
    WEIGHTED_ACTION_POOL_ACTION,
    WEIGHTED_ACTION_POOL_BINDING_PARAM,
    WEIGHTED_ACTION_POOL_DEFAULT_IDLE_POLL_MS,
    WEIGHTED_ACTION_POOL_EXECUTOR_REF,
    resolve_timed_directional_controller_params,
)
from automation_studio.output_dispatch_lifecycle import (
    output_dispatch_issued,
    output_dispatch_lifecycle_snapshot,
)
from automation_studio.weighted_action_pool import (
    ENGAGEMENT_RADIUS_FIELDS,
    FACING_TAP_MS,
    apply_weighted_action_pool_strategy_overrides,
    limit_pool_engagement,
    normalize_engagement_overrides,
    parse_spatial_condition,
    revalidate_spatial_action,
    select_action as select_weighted_pool_action,
)
from automation_studio.position_reference import PIXEL_POSITION_SPACES
from automation_studio.target_bound_semantics import (
    TARGET_BOUND_VERIFICATION_SCOPE,
    normalize_semantic_action_target_binding,
    verification_observation,
)
from automation_studio.runtime_plan.controller_task import RuntimeControllerTaskResult
from automation_studio.runtime_plan.inflight_task import (
    TASK_SIGNAL_HEARTBEAT,
    TASK_SIGNAL_PROGRESS,
    ControllerTaskCancellationToken,
)

CONTROLLER_PROFILE_RESOURCE_TYPE = "controller_profile"
CONTROLLER_PRODUCT_SCHEMA = "generic_controller_product_v0_1"
CONTROLLER_PRODUCT_CONTRACT = (
    "saved_controller_profile_to_immutable_controller_executor_registry_v0_1"
)
AUTHORABLE_VERIFIED_ACTION_CONTROLLER_CONTRACT = (
    "saved_blueprint_node_authored_bounded_verified_action_existing_controller_registry_v0_1"
)
BOUNDED_VERIFIED_ACTION_CONTROLLER_KIND = "bounded_verified_action"
BOUNDED_VERIFIED_ACTION_EXECUTOR_REF = "executor.bounded_verified_action"
AUTHORABLE_BOUNDED_VERIFIED_ACTION_SPEC = "controller.bounded_verified_action_task"
CONTINUOUS_MOVE_TO_CONTROLLER_KIND = "continuous_move_to"
CONTINUOUS_MOVE_TO_EXECUTOR_REF = "executor.continuous_move_to"
AUTHORABLE_CONTINUOUS_MOVE_TO_SPEC = "controller.continuous_move_to_task"
CONTINUOUS_STATEFUL_REAL_CONTROLLER_CONTRACT = (
    "normal_saved_blueprint_runner_managed_continuous_scene_observe_semantic_pulse_"
    "newer_frame_progress_terminal_cleanup_v0_1"
)
BOUNDED_SINGLE_PROJECT_RECOVERY_CONTRACT = (
    "normal_saved_blueprint_bounded_controller_failure_detection_scene_fact_invalidation_"
    "allowlisted_semantic_recovery_newer_scene_revalidation_resume_or_terminal_failure_v0_1"
)

_FORBIDDEN_PROFILE_KEYS = {
    "hwnd",
    "pid",
    "window_handle",
    "capture_backend",
    "input_backend",
    "physical_key",
    "key",
    "authorization",
    "authorization_token",
    "callable",
    "python_callable",
    "module",
    "module_path",
    "import_path",
    "code",
    "eval",
    "expression",
    "dedupe_key",
}


class ControllerProductError(RuntimeError):
    pass


def _reject_forbidden(value: Any, *, path: str = "controller_profile") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key or "").strip().lower()
            if normalized in _FORBIDDEN_PROFILE_KEYS:
                raise ValueError(f"forbidden ControllerProfile field: {path}.{key}")
            _reject_forbidden(child, path=f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            _reject_forbidden(child, path=f"{path}[{index}]")


@dataclass(frozen=True)
class ControllerProfileResource:
    profile_id: str
    controller_kind: str
    executor_ref: str
    enabled: bool = True
    max_attempts: int = 1
    max_duration_ms: int = 2000
    required_newer_scene: bool = True
    verification: dict[str, Any] = field(default_factory=dict)
    schema_version: str = "controller_profile_resource_v0_1"

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "ControllerProfileResource":
        payload = dict(value or {})
        _reject_forbidden(payload)
        profile_id = str(payload.get("profile_id", "") or "").strip()
        controller_kind = str(payload.get("controller_kind", "") or "").strip()
        executor_ref = str(payload.get("executor_ref", "") or "").strip()
        if not profile_id or not controller_kind or not executor_ref:
            raise ValueError("ControllerProfile requires profile_id, controller_kind and executor_ref")
        max_attempts = int(payload.get("max_attempts", 1) or 1)
        max_duration_ms = int(payload.get("max_duration_ms", 2000) or 2000)
        if max_attempts < 1 or max_attempts > 16:
            raise ValueError("ControllerProfile max_attempts must be within 1..16")
        if max_duration_ms < 1 or max_duration_ms > 120000:
            raise ValueError("ControllerProfile max_duration_ms must be within 1..120000")
        verification = dict(payload.get("verification", {}) or {})
        if controller_kind == BOUNDED_VERIFIED_ACTION_CONTROLLER_KIND:
            if not verification:
                raise ValueError("bounded_verified_action ControllerProfile requires declarative verification")
            if not str(verification.get("path", "") or "").strip():
                raise ValueError("ControllerProfile verification.path is required")
        return cls(
            profile_id=profile_id,
            controller_kind=controller_kind,
            executor_ref=executor_ref,
            enabled=bool(payload.get("enabled", True)),
            max_attempts=max_attempts,
            max_duration_ms=max_duration_ms,
            required_newer_scene=bool(payload.get("required_newer_scene", True)),
            verification=verification,
            schema_version=str(payload.get("schema_version", "controller_profile_resource_v0_1") or "controller_profile_resource_v0_1"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "profile_id": self.profile_id,
            "controller_kind": self.controller_kind,
            "executor_ref": self.executor_ref,
            "enabled": self.enabled,
            "max_attempts": self.max_attempts,
            "max_duration_ms": self.max_duration_ms,
            "required_newer_scene": self.required_newer_scene,
            "verification": dict(self.verification),
        }


def _read_path(payload: dict[str, Any], path: str) -> Any:
    current: Any = payload
    for part in [piece for piece in str(path or "").split(".") if piece]:
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _compare(rule: dict[str, Any], *, before: Any, after: Any) -> bool:
    operator = str(rule.get("operator", "eq") or "eq").lower()
    expected = rule.get("expected")
    if operator == "eq":
        return after == expected
    if operator == "ne":
        return after != expected
    if operator == "changed":
        return after != before
    if operator == "gt_before":
        try:
            return float(after) > float(before)
        except (TypeError, ValueError):
            return False
    if operator == "lt_before":
        try:
            return float(after) < float(before)
        except (TypeError, ValueError):
            return False
    if operator == "truthy":
        return bool(after)
    if operator == "falsy":
        return not bool(after)
    try:
        left = float(after)
        right = float(expected)
    except (TypeError, ValueError):
        return False
    if operator == "gt":
        return left > right
    if operator == "gte":
        return left >= right
    if operator == "lt":
        return left < right
    if operator == "lte":
        return left <= right
    return False


def _issued_movement_intervals_ms(input_receipts) -> dict[str, float]:
    """Call-return intervals from successful down/up pairs, not requested sleep.

    These are response-estimation samples, not OS timing/physical-motion proof.
    In particular, pre-issue window activation is outside the down-return anchor.
    """
    pending = {}
    intervals = {}
    for row in input_receipts:
        if row.get('ok') is not True:
            continue
        key = (row.get('semantic_action'), row.get('physical_key'))
        at = row.get('dispatch_returned_monotonic', 0)
        if row.get('phase') == 'key_down':
            pending[key] = at
        elif row.get('phase') == 'key_up' and key in pending:
            start = pending.pop(key)
            if at > start > 0:
                intervals[key[0]] = (at-start)*1000
    return intervals


def _scene_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        if isinstance(value.get("scene_state"), dict):
            return dict(value["scene_state"])
        return dict(value)
    if hasattr(value, "to_dict"):
        payload = value.to_dict()
        if isinstance(payload, dict) and isinstance(payload.get("scene_state"), dict):
            return dict(payload["scene_state"])
        return dict(payload) if isinstance(payload, dict) else {}
    return {}


def _scene_order(scene: dict[str, Any]) -> tuple[int, int]:
    frame = scene.get("frame_id", scene.get("sequence", scene.get("scene_sequence", -1)))
    stamp = scene.get("observed_at_ms", scene.get("timestamp_ms", scene.get("captured_at_ms", -1)))
    try:
        frame_value = int(frame)
    except (TypeError, ValueError):
        match = re.search(r"(\d+)$", str(frame or ""))
        frame_value = int(match.group(1)) if match else -1
    try:
        stamp_value = int(stamp)
    except (TypeError, ValueError):
        stamp_value = -1
    return frame_value, stamp_value


def _is_newer(before: dict[str, Any], after: dict[str, Any]) -> bool:
    before_order = _scene_order(before)
    after_order = _scene_order(after)
    if after_order[0] >= 0 and before_order[0] >= 0:
        return after_order[0] > before_order[0]
    if after_order[1] >= 0 and before_order[1] >= 0:
        return after_order[1] > before_order[1]
    return False


def _is_capture_idle_scene(scene: Mapping[str, Any]) -> bool:
    perception = scene.get("perception") if isinstance(scene, Mapping) else {}
    return bool(isinstance(perception, Mapping) and perception.get("capture_idle") is True)


def _scene_captured_at_monotonic(scene: Mapping[str, Any]) -> float:
    perception = scene.get("perception") if isinstance(scene, Mapping) else {}
    manifest = perception.get("frame_manifest") if isinstance(perception, Mapping) else {}
    if not isinstance(manifest, Mapping):
        return 0.0
    try:
        return float(manifest.get("captured_at_monotonic", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _scene_is_fresh(scene: Mapping[str, Any] | None) -> bool:
    # Freshness is authoritative only when the producer explicitly says True.
    # Missing/None values are UNKNOWN and must fail closed at action boundaries.
    return bool(isinstance(scene, Mapping) and scene and scene.get("fresh") is True)


def _scene_can_reuse_admitted_request(
    scene: Mapping[str, Any], request_metadata: Mapping[str, Any], *, now_ms: int
) -> bool:
    if not _scene_is_fresh(scene):
        return False
    try:
        expires_at_ms = int(scene.get("expires_at_ms", 0) or 0)
    except (TypeError, ValueError):
        expires_at_ms = 0
    if expires_at_ms > 0 and int(now_ms) >= expires_at_ms:
        return False
    expected_identity = {
        key: request_metadata.get(key)
        for key in (
            "materialization_id",
            "source_generation",
            "backend_generation",
            "device_generation",
            "window_generation",
            "coordinate_space",
        )
        if request_metadata.get(key) not in (None, "")
    }
    actual_identity = scene_identity_from_scene_state(scene)
    for key, expected in expected_identity.items():
        if str(actual_identity.get(key, "")) != str(expected):
            return False
    try:
        request_captured = float(request_metadata.get("source_frame_captured_at_monotonic", 0.0) or 0.0)
    except (TypeError, ValueError):
        request_captured = 0.0
    scene_captured = _scene_captured_at_monotonic(scene)
    if request_captured > 0.0 and scene_captured > 0.0 and scene_captured + 1e-9 < request_captured:
        return False
    return True



def _recognition_action_target_exact_guard_valid(
    metadata: Mapping[str, Any],
) -> bool:
    """Validate the sealed direct recognition ActionTarget safety envelope.

    This is intentionally narrower than generic intent dispatch admission.
    It accepts only an identity-bound recognition target carrying the existing
    transport-neutral exact-issue Final Admission contract plus the P2S12
    nonblocking newer-scene position brake.  It grants no input authority.
    """

    target_reference_kind = str(
        metadata.get("target_reference_kind", "") or ""
    ).strip().lower()
    target_identity = str(metadata.get("target_identity", "") or "").strip()
    if target_reference_kind != "entity" or not target_identity:
        return False

    policy = (
        dict(metadata.get("dispatch_final_admission", {}) or {})
        if isinstance(metadata.get("dispatch_final_admission"), Mapping)
        else {}
    )
    if (
        str(policy.get("contract", "") or "")
        != OUTPUT_DISPATCH_FINAL_ADMISSION_CONTRACT
        or policy.get("required") is not True
        or str(policy.get("target_identity", "") or "") != target_identity
    ):
        return False

    try:
        max_age_ms = float(policy.get("max_source_frame_age_ms", 0.0) or 0.0)
        captured_at = float(
            policy.get("source_frame_captured_at_monotonic", 0.0) or 0.0
        )
    except (TypeError, ValueError):
        return False
    if max_age_ms <= 0.0 or captured_at <= 0.0:
        return False

    position = (
        dict(policy.get("position_revalidation", {}) or {})
        if isinstance(policy.get("position_revalidation"), Mapping)
        else {}
    )
    if (
        position.get("configured") is not True
        or position.get("blocking_wait_allowed") is not False
        or position.get("automatic_coordinate_refresh") is not False
    ):
        return False

    scene_identity = (
        dict(policy.get("scene_identity", {}) or {})
        if isinstance(policy.get("scene_identity"), Mapping)
        else {}
    )
    if (
        not str(scene_identity.get("materialization_id", "") or "")
        or int(scene_identity.get("source_generation", 0) or 0) <= 0
        or int(scene_identity.get("backend_generation", 0) or 0) <= 0
        or int(scene_identity.get("device_generation", 0) or 0) <= 0
    ):
        return False

    priority = (
        dict(policy.get("priority_revalidation", {}) or {})
        if isinstance(policy.get("priority_revalidation"), Mapping)
        else {}
    )
    if priority.get("configured") is True:
        return False

    return True


def _spatial_action_target_exact_guard_valid(
    metadata: Mapping[str, Any],
) -> bool:
    """Validate a sealed spatial ActionTarget (e.g., authored minimap doorway).

    Requires the existing transport-neutral Output Final Admission contract with
    bounded frame freshness and scene identity, while carrying no fake entity
    identity and forbidding blocking waits or automatic coordinate refresh.
    """
    target_reference_kind = str(
        metadata.get("target_reference_kind", "") or ""
    ).strip().lower()
    waypoint_id = str(metadata.get("target_waypoint_id", "") or "").strip()
    if target_reference_kind != "spatial" or not waypoint_id:
        return False
    policy = (
        dict(metadata.get("dispatch_final_admission", {}) or {})
        if isinstance(metadata.get("dispatch_final_admission"), Mapping)
        else {}
    )
    if (
        str(policy.get("contract", "") or "")
        != OUTPUT_DISPATCH_FINAL_ADMISSION_CONTRACT
        or policy.get("required") is not True
        or str(policy.get("target_identity", "") or "") != ""
    ):
        return False
    try:
        max_age_ms = float(policy.get("max_source_frame_age_ms", 0.0) or 0.0)
        captured_at = float(
            policy.get("source_frame_captured_at_monotonic", 0.0) or 0.0
        )
    except (TypeError, ValueError):
        return False
    if max_age_ms <= 0.0 or captured_at <= 0.0:
        return False
    position = (
        dict(policy.get("position_revalidation", {}) or {})
        if isinstance(policy.get("position_revalidation"), Mapping)
        else {}
    )
    if (
        position.get("configured") is True
        or position.get("blocking_wait_allowed") is not False
        or position.get("automatic_coordinate_refresh") is not False
    ):
        return False
    scene_identity = (
        dict(policy.get("scene_identity", {}) or {})
        if isinstance(policy.get("scene_identity"), Mapping)
        else {}
    )
    if not scene_identity.get("coordinate_space"):
        return False
    return True

def _node_authored_verification(params: Mapping[str, Any]) -> dict[str, Any]:
    explicit = dict(params.get("verification", {}) or {})
    path = str(params.get("verification_path", explicit.get("path", "")) or "").strip()
    operator = str(params.get("verification_operator", explicit.get("operator", "eq")) or "eq").strip().lower()
    if path:
        explicit["path"] = path
    explicit["operator"] = operator
    if "verification_expected" in params:
        explicit["expected"] = params.get("verification_expected")
    return explicit


def _validate_authorable_verified_action_params(params: Mapping[str, Any]) -> None:
    semantic_action_mode = str(
        params.get("semantic_action_mode", "fixed") or "fixed"
    ).strip().lower()
    if semantic_action_mode not in {"fixed", "admitted_request"}:
        raise ControllerProductError(
            f"AUTHORABLE_VERIFIED_ACTION_MODE_UNSUPPORTED: {semantic_action_mode}"
        )
    if semantic_action_mode == "fixed":
        semantic_action = str(params.get("semantic_action", "") or "").strip()
        if not semantic_action:
            raise ControllerProductError("AUTHORABLE_VERIFIED_ACTION_SEMANTIC_ACTION_REQUIRED")
        try:
            SemanticControlAction.parse(semantic_action)
        except ValueError as exc:
            raise ControllerProductError(
                f"AUTHORABLE_VERIFIED_ACTION_SEMANTIC_ACTION_UNSUPPORTED: {semantic_action}"
            ) from exc
        verification = _node_authored_verification(params)
        if not str(verification.get("path", "") or "").strip():
            raise ControllerProductError("AUTHORABLE_VERIFIED_ACTION_VERIFICATION_PATH_REQUIRED")
        operator = str(verification.get("operator", "eq") or "eq").lower()
        if operator not in {"eq", "ne", "changed", "truthy", "falsy", "gt", "gte", "lt", "lte", "gt_before", "lt_before"}:
            raise ControllerProductError(f"AUTHORABLE_VERIFIED_ACTION_OPERATOR_UNSUPPORTED: {operator}")
    max_attempts = int(params.get("max_attempts", 2) or 2)
    max_duration_ms = int(params.get("max_duration_ms", 3000) or 3000)
    press_ms = int(params.get("press_ms", 60) or 60)
    post_action_verify_attempts = int(params.get("post_action_verify_attempts", 6) or 6)
    post_action_verify_interval_ms = int(params.get("post_action_verify_interval_ms", 80) or 0)
    if not 1 <= max_attempts <= 16:
        raise ControllerProductError("AUTHORABLE_VERIFIED_ACTION_MAX_ATTEMPTS_OUT_OF_RANGE")
    if not 1 <= max_duration_ms <= 120000:
        raise ControllerProductError("AUTHORABLE_VERIFIED_ACTION_MAX_DURATION_OUT_OF_RANGE")
    if not 1 <= press_ms <= 10000:
        raise ControllerProductError("AUTHORABLE_VERIFIED_ACTION_PRESS_MS_OUT_OF_RANGE")
    if not 1 <= post_action_verify_attempts <= 20:
        raise ControllerProductError("AUTHORABLE_VERIFIED_ACTION_POST_VERIFY_ATTEMPTS_OUT_OF_RANGE")
    if not 0 <= post_action_verify_interval_ms <= 1000:
        raise ControllerProductError("AUTHORABLE_VERIFIED_ACTION_POST_VERIFY_INTERVAL_OUT_OF_RANGE")
    retry_policy = str(params.get("retry_policy", "until_verified") or "until_verified")
    if retry_policy not in {"until_verified", "single_attempt"}:
        raise ControllerProductError(f"AUTHORABLE_VERIFIED_ACTION_RETRY_POLICY_UNSUPPORTED: {retry_policy}")


def _direct_profile_from_node(node: Any) -> ControllerProfileResource:
    params = dict(getattr(node, "params", {}) or {})
    _validate_authorable_verified_action_params(params)
    semantic_action_mode = str(
        params.get("semantic_action_mode", "fixed") or "fixed"
    ).strip().lower()
    return ControllerProfileResource(
        profile_id=f"authorable_verified_action:{str(getattr(node, 'id', '') or 'node')}",
        controller_kind=BOUNDED_VERIFIED_ACTION_CONTROLLER_KIND,
        executor_ref=BOUNDED_VERIFIED_ACTION_EXECUTOR_REF,
        enabled=True,
        max_attempts=int(params.get("max_attempts", 2) or 2),
        max_duration_ms=int(params.get("max_duration_ms", 3000) or 3000),
        required_newer_scene=bool(params.get("required_newer_scene", True)),
        verification=(
            _node_authored_verification(params)
            if semantic_action_mode == "fixed"
            else {}
        ),
        schema_version="authorable_verified_action_profile_v0_1",
    )


def _concurrent_action_from_params(params):
    raw = params.get('concurrent_action', {})
    if not raw:
        return {}
    if not isinstance(raw, Mapping):
        raise ControllerProductError('CONCURRENT_ACTION_MUST_BE_OBJECT')
    semantic = SemanticControlAction.parse(raw.get('semantic_action', ''))
    verification = VerificationSpec.from_value(raw.get('verification'))
    duration = int(raw.get('press_ms', 0))
    after = int(raw.get('after_move_pulses', 1))
    if not 1 <= duration <= int(params.get('pulse_ms', 70)) or not 0 <= after < 256:
        raise ControllerProductError('CONCURRENT_ACTION_BUDGET_OUT_OF_RANGE')
    if (params.get('target_mode', 'scene_path') != 'scene_path' or not params.get('require_entity_evidence', False)
            or not verification.required_fresh or verification.scope != 'scene'):
        raise ControllerProductError('CONCURRENT_ACTION_REQUIRES_CURRENT_ENTITY_AND_FRESH_SCENE_EFFECT')
    return dict(raw, semantic_action=semantic.value, press_ms=duration, after_move_pulses=after)


def _validate_authorable_continuous_move_to_params(params: Mapping[str, Any]) -> None:
    target_mode = str(params.get("target_mode", "scene_path") or "scene_path").strip().lower()
    if target_mode not in {"scene_path", "action_target", "spatial_action_target"}:
        raise ControllerProductError(f"CONTINUOUS_MOVE_TO_TARGET_MODE_UNSUPPORTED: {target_mode}")
    player_path = str(params.get("player_path", "player.position.x") or "").strip()
    target_path = str(params.get("target_path", "navigation.target_position.x") or "").strip()
    if not player_path:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_PLAYER_PATH_REQUIRED")
    if target_mode == "scene_path" and not target_path:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_SCENE_TARGET_PATH_REQUIRED")
    if target_mode == "spatial_action_target" and not params.get("require_entity_evidence", False):
        raise ControllerProductError("CONTINUOUS_MOVE_TO_SPATIAL_TARGET_REQUIRES_ENTITY_EVIDENCE")
    if params.get("require_entity_evidence", False):
        if target_mode == "scene_path":
            if player_path != "player.position.x" or target_path != "navigation.target_position.x":
                raise ControllerProductError("CONTINUOUS_MOVE_TO_ENTITY_EVIDENCE_PATHS_REQUIRED")
        elif target_mode == "spatial_action_target":
            if player_path != "player.position.x":
                raise ControllerProductError("CONTINUOUS_MOVE_TO_ENTITY_EVIDENCE_PATHS_REQUIRED")
        else:
            raise ControllerProductError("CONTINUOUS_MOVE_TO_ENTITY_EVIDENCE_PATHS_REQUIRED")
    if params.get("require_scene_context", False) and not params.get("require_entity_evidence", False):
        raise ControllerProductError("CONTINUOUS_MOVE_TO_SCENE_CONTEXT_REQUIRES_ENTITY_EVIDENCE")
    plane = str(params.get("movement_plane", "horizontal"))
    if plane not in {"horizontal", "xy"}:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_PLANE_UNSUPPORTED")
    if params.get("latch_target_on_occlusion") and (
        plane != "xy" or target_mode != "scene_path" or not params.get("require_entity_evidence")
        or params.get("__bound_engagement")
    ):
        raise ControllerProductError("CONTINUOUS_MOVE_TO_LATCH_REQUIRES_TRACKED_XY_TARGET")
    if params.get("calibrate_stationary_target_velocity") and (
        plane != "xy" or target_mode != "scene_path" or not params.get("require_entity_evidence")
    ):
        raise ControllerProductError("CONTINUOUS_MOVE_TO_VELOCITY_REQUIRES_TRACKED_XY_REFERENCE")
    if plane == "xy":
        if target_mode not in {"scene_path", "spatial_action_target"} or not params.get("require_entity_evidence", False):
            raise ControllerProductError("CONTINUOUS_MOVE_TO_XY_REQUIRES_ENTITY_SCENE_PATH")
        if params.get("player_y_path", "player.position.y") != "player.position.y":
            raise ControllerProductError("CONTINUOUS_MOVE_TO_XY_ENTITY_PATHS_REQUIRED")
        if target_mode == "scene_path" and params.get("target_y_path", "navigation.target_position.y") != "navigation.target_position.y":
            raise ControllerProductError("CONTINUOUS_MOVE_TO_XY_ENTITY_PATHS_REQUIRED")
        deadzone = float(params.get("axis_deadzone", 6.0))
        radius = float(params.get("stop_radius", 18.0))
        uses_box = any(params.get(field) is not None for field in ENGAGEMENT_RADIUS_FIELDS) or params.get("__bound_engagement")
        if not math.isfinite(deadzone) or not 0 <= deadzone or (not uses_box and deadzone > radius / math.sqrt(2)):
            raise ControllerProductError("CONTINUOUS_MOVE_TO_AXIS_DEADZONE_OUT_OF_RANGE")
        xy_recovery = _recovery_policy_from_params(params)
        if xy_recovery.get("enabled") and (
            target_mode != "scene_path"
            or xy_recovery["semantic_action"] not in {"move_left", "move_right", "move_up", "move_down"}
        ):
            raise ControllerProductError("CONTINUOUS_MOVE_TO_XY_RECOVERY_REQUIRES_DIRECTIONAL_SCENE_PATH")
    limits = {field: params[field] for field in ENGAGEMENT_RADIUS_FIELDS if params.get(field) is not None}
    normalize_engagement_overrides(limits)
    if (limits or params.get("face_target_on_arrival")) and params.get("movement_plane") != "xy":
        raise ControllerProductError("CONTINUOUS_MOVE_TO_ENGAGEMENT_REQUIRES_XY")
    hold_mode = str(params.get("hold_mode", "discrete_pulse") or "discrete_pulse").strip().lower()
    if hold_mode not in {"discrete_pulse", "continuous_differential"}:
        raise ControllerProductError(f"CONTINUOUS_MOVE_TO_HOLD_MODE_UNSUPPORTED: {hold_mode}")
    unstick_attempts = params.get("unstick_max_attempts", 0)
    unstick_pulse = params.get("unstick_pulse_ms", 240)
    if (type(unstick_attempts) is not int or not 0 <= unstick_attempts <= 4
            or type(unstick_pulse) is not int or not 60 <= unstick_pulse <= 1000):
        raise ControllerProductError("CONTINUOUS_MOVE_TO_UNSTICK_BUDGET_INVALID")
    if unstick_attempts and (plane != "xy" or hold_mode != "continuous_differential"):
        raise ControllerProductError("CONTINUOUS_MOVE_TO_UNSTICK_REQUIRES_XY_DIFFERENTIAL")
    selector = params.get("entity_selector", "")
    arrival_action = str(params.get("on_arrival_semantic_action", "") or "").strip()
    if selector not in {"", "nearest_to_player"}:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_ENTITY_SELECTOR_UNSUPPORTED")
    if (selector or arrival_action) and (target_mode != "scene_path" or not params.get("require_entity_evidence")):
        raise ControllerProductError("CONTINUOUS_MOVE_TO_SELECTION_REQUIRES_TRACKED_TARGET")
    if arrival_action:
        SemanticControlAction.parse(arrival_action)
        attempts = params.get("on_arrival_max_presses", 1)
        press_ms = params.get("on_arrival_press_ms", 80)
        if (type(attempts) is not int or not 1 <= attempts <= 5
                or type(press_ms) is not int or not 1 <= press_ms <= 1000):
            raise ControllerProductError("CONTINUOUS_MOVE_TO_ARRIVAL_ACTION_BUDGET_INVALID")
    occlusion_hold_ms = params.get("player_occlusion_hold_ms", 0)
    occlusion_max_frames = params.get("player_occlusion_hold_max_frames", 4)
    if (type(occlusion_hold_ms) is not int or not 0 <= occlusion_hold_ms <= 450
            or type(occlusion_max_frames) is not int or not 1 <= occlusion_max_frames <= 8):
        raise ControllerProductError("CONTINUOUS_MOVE_TO_PLAYER_OCCLUSION_HOLD_OUT_OF_RANGE")
    if occlusion_hold_ms and hold_mode != "continuous_differential":
        raise ControllerProductError("CONTINUOUS_MOVE_TO_PLAYER_OCCLUSION_REQUIRES_DIFFERENTIAL_HOLD")
    if hold_mode == "continuous_differential":
        if target_mode != "scene_path" or not params.get("require_entity_evidence", False):
            raise ControllerProductError("CONTINUOUS_MOVE_TO_DIFFERENTIAL_HOLD_REQUIRES_ENTITY_SCENE_PATH")
        if params.get("concurrent_action"):
            raise ControllerProductError("CONTINUOUS_MOVE_TO_DIFFERENTIAL_HOLD_CONCURRENT_ACTION_UNSUPPORTED")
        if _recovery_policy_from_params(params).get("enabled", False):
            raise ControllerProductError("CONTINUOUS_MOVE_TO_DIFFERENTIAL_HOLD_RECOVERY_UNSUPPORTED")
        if "hold_lease_ms" in params and params.get("hold_lease_ms") is not None:
            lease_ms = int(params.get("hold_lease_ms"))
            if not 40 <= lease_ms <= 2000:
                raise ControllerProductError("CONTINUOUS_MOVE_TO_HOLD_LEASE_OUT_OF_RANGE")
    stop_radius = float(params.get("stop_radius", 18.0))
    max_ticks = int(params.get("max_ticks", 24))
    max_duration_ms = int(params.get("max_duration_ms", 15000))
    pulse_ms = int(params.get("pulse_ms", 70))
    preemption_probe_interval_ms = int(params.get("preemption_probe_interval_ms", 16))
    arrival_confirmation_frames = int(params.get("arrival_confirmation_frames", 2))
    minimum_progress = float(params.get("minimum_progress", 1.0))
    stuck_tick_limit = int(params.get("stuck_tick_limit", 3))
    max_direction_changes = int(params.get("max_direction_changes", 8))
    post_action_verify_attempts = int(params.get("post_action_verify_attempts", 5))
    post_action_verify_interval_ms = int(params.get("post_action_verify_interval_ms", 60))
    _concurrent_action_from_params(params)
    reacquire_timeout_ms = int(params.get('reacquire_timeout_ms', 0))
    if not 0 <= reacquire_timeout_ms <= 120000:
        raise ControllerProductError('CONTINUOUS_MOVE_TO_REACQUIRE_TIMEOUT_OUT_OF_RANGE')
    if reacquire_timeout_ms and (target_mode != 'scene_path' or not params.get('require_entity_evidence', False)):
        raise ControllerProductError('CONTINUOUS_MOVE_TO_REACQUIRE_REQUIRES_ENTITY_SCENE_PATH')
    if not 0.0 <= stop_radius <= 10000.0:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_STOP_RADIUS_OUT_OF_RANGE")
    max_ticks_ceiling = 2048 if hold_mode == "continuous_differential" else 256
    if not 1 <= max_ticks <= max_ticks_ceiling:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_MAX_TICKS_OUT_OF_RANGE")
    if not 1 <= max_duration_ms <= 120000:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_MAX_DURATION_OUT_OF_RANGE")
    if not 1 <= pulse_ms <= 10000:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_PULSE_MS_OUT_OF_RANGE")
    if not 1 <= preemption_probe_interval_ms <= 1000:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_PREEMPTION_PROBE_INTERVAL_OUT_OF_RANGE")
    if not 1 <= arrival_confirmation_frames <= 16:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_ARRIVAL_CONFIRMATION_OUT_OF_RANGE")
    if not 0.0 <= minimum_progress <= 10000.0:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_MINIMUM_PROGRESS_OUT_OF_RANGE")
    if not 1 <= stuck_tick_limit <= 64:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_STUCK_TICK_LIMIT_OUT_OF_RANGE")
    if not 0 <= max_direction_changes <= 128:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_DIRECTION_CHANGE_LIMIT_OUT_OF_RANGE")
    if not 1 <= post_action_verify_attempts <= 20:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_POST_VERIFY_ATTEMPTS_OUT_OF_RANGE")
    if not 0 <= post_action_verify_interval_ms <= 1000:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_POST_VERIFY_INTERVAL_OUT_OF_RANGE")
    recovery = _recovery_policy_from_params(params)
    if params.get("require_entity_evidence", False) and recovery.get("enabled", False) and plane != "xy":
        # Recovery invalidates the old facts and dispatches another semantic
        # action. That path has no task-bound entity proof; never bypass the
        # strict movement guard by selecting a recovery action instead.
        raise ControllerProductError("CONTINUOUS_MOVE_TO_ENTITY_RECOVERY_NOT_PROVEN")




def _recovery_policy_from_params(params: Mapping[str, Any]) -> dict[str, Any]:
    raw = params.get("recovery_policy", {})
    if raw in (None, ""):
        return {"enabled": False}
    if not isinstance(raw, Mapping):
        raise ControllerProductError("CONTINUOUS_MOVE_TO_RECOVERY_POLICY_MUST_BE_OBJECT")
    policy = dict(raw)
    enabled = bool(policy.get("enabled", False))
    if not enabled:
        return {"enabled": False}
    triggers = [str(item or "").strip() for item in list(policy.get("triggers", ["atomic_action_no_progress"]) or [])]
    strategies = [str(item or "").strip() for item in list(policy.get("strategy_allowlist", ["semantic_action"]) or [])]
    if not triggers or any(item != "atomic_action_no_progress" for item in triggers):
        raise ControllerProductError("CONTINUOUS_MOVE_TO_RECOVERY_TRIGGER_UNSUPPORTED")
    if strategies != ["semantic_action"]:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_RECOVERY_STRATEGY_UNSUPPORTED")
    semantic_name = str(policy.get("semantic_action", "interact") or "interact").strip().lower()
    try:
        SemanticControlAction.parse(semantic_name)
    except ValueError as exc:
        raise ControllerProductError(f"CONTINUOUS_MOVE_TO_RECOVERY_SEMANTIC_ACTION_INVALID: {semantic_name}") from exc
    max_attempts = int(policy.get("max_attempts", 1) or 1)
    max_duration_ms = int(policy.get("max_duration_ms", 5000) or 5000)
    verify_attempts = int(policy.get("post_recovery_verify_attempts", 6) or 6)
    verify_interval_ms = int(policy.get("post_recovery_verify_interval_ms", 80) or 0)
    path = str(policy.get("verification_path", "facts.recovery_ready") or "").strip()
    operator = str(policy.get("verification_operator", "eq") or "eq").strip().lower()
    if not 1 <= max_attempts <= 8:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_RECOVERY_MAX_ATTEMPTS_OUT_OF_RANGE")
    if not 1 <= max_duration_ms <= 30000:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_RECOVERY_MAX_DURATION_OUT_OF_RANGE")
    if not 1 <= verify_attempts <= 20:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_RECOVERY_VERIFY_ATTEMPTS_OUT_OF_RANGE")
    if not 0 <= verify_interval_ms <= 1000:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_RECOVERY_VERIFY_INTERVAL_OUT_OF_RANGE")
    if not path:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_RECOVERY_VERIFICATION_PATH_REQUIRED")
    if operator not in {"eq", "ne", "changed", "truthy", "falsy", "gt", "gte", "lt", "lte"}:
        raise ControllerProductError("CONTINUOUS_MOVE_TO_RECOVERY_VERIFICATION_OPERATOR_UNSUPPORTED")
    return {
        "enabled": True,
        "triggers": triggers,
        "strategy_allowlist": strategies,
        "semantic_action": semantic_name,
        "max_attempts": max_attempts,
        "max_duration_ms": max_duration_ms,
        "post_recovery_verify_attempts": verify_attempts,
        "post_recovery_verify_interval_ms": verify_interval_ms,
        "verification_path": path,
        "verification_operator": operator,
        "verification_expected": policy.get("verification_expected", True),
    }

def _direct_continuous_profile_from_node(node: Any) -> ControllerProfileResource:
    params = dict(getattr(node, "params", {}) or {})
    _validate_authorable_continuous_move_to_params(params)
    return ControllerProfileResource(
        profile_id=f"authorable_continuous_move_to:{str(getattr(node, 'id', '') or 'node')}",
        controller_kind=CONTINUOUS_MOVE_TO_CONTROLLER_KIND,
        executor_ref=CONTINUOUS_MOVE_TO_EXECUTOR_REF,
        enabled=True,
        max_attempts=1,
        max_duration_ms=int(params.get("max_duration_ms", 15000) or 15000),
        required_newer_scene=True,
        verification={
            "player_path": str(params.get("player_path", "player.position.x") or "player.position.x"),
            "target_path": str(params.get("target_path", "navigation.target_position.x") or "navigation.target_position.x"),
        },
        schema_version="authorable_continuous_move_to_profile_v0_1",
    )


class BoundedVerifiedActionControllerExecutor:
    """One bounded observe-action-observe ControllerTask implementation.

    It may invoke exactly one Semantic Atomic Action per attempt.  It never
    calls an input backend, captures frames, chooses a goal, or interprets a
    business workflow.
    """

    def __init__(
        self,
        *,
        profile: ControllerProfileResource,
        atomic_executor: Callable[..., Any],
        scene_state_provider: Callable[..., Any],
        latest_scene_state_peek: Callable[[], Any] | None = None,
        scene_state_prefetcher: Callable[[Mapping[str, Any] | None], Any] | None = None,
        now_ms: Callable[[], int] | None = None,
        replay_monotonic_fn: Callable[[], float] | None = None,
        strategy_utility_projector: Callable[..., Any] | None = None,
    ) -> None:
        self.profile = profile
        self.atomic_executor = atomic_executor
        self.scene_state_provider = scene_state_provider
        self.latest_scene_state_peek = latest_scene_state_peek
        self.scene_state_prefetcher = scene_state_prefetcher
        self.monotonic = replay_monotonic_fn or time.monotonic
        self.now_ms = now_ms or (lambda: int(self.monotonic() * 1000))
        self.strategy_utility_projector = strategy_utility_projector
        self.invocation_count = 0

    def _observe(self, *, phase: str, envelope: dict[str, Any]) -> dict[str, Any]:
        return _scene_dict(self.scene_state_provider(phase=phase, envelope=dict(envelope)))

    def __call__(
        self,
        *,
        node: Any,
        plan: Any,
        run_control: Any,
        event_callback: Callable[[dict[str, Any]], None],
        task_cancellation: ControllerTaskCancellationToken | None = None,
    ) -> RuntimeControllerTaskResult:
        self.invocation_count += 1
        started_at = self.now_ms()
        attempts: list[dict[str, Any]] = []
        action_count = 0
        pre_observed_scene_reuse_count = 0
        latest_scene_peek_reuse_count = 0
        terminal_scene_prefetch_attempt_count = 0
        terminal_scene_prefetch_success_count = 0
        terminal_scene_state: dict[str, Any] = {}
        input_clean = True
        real_input = False
        terminal_reason = "BOUNDED_VERIFIED_ACTION_EXHAUSTED"
        outcome = "failure"
        ok = False
        params = dict(node.params or {})
        semantic_action_mode = str(
            params.get("semantic_action_mode", "fixed") or "fixed"
        ).strip().lower()
        semantic_action_request = (
            dict(params.get("__bound_semantic_action_request", {}) or {})
            if semantic_action_mode == "admitted_request"
            else {}
        )
        final_admission_check_count = 0
        last_final_admission: dict[str, Any] = {}
        cancelled_before_issue = False

        bound_target: dict[str, Any] = {}
        if semantic_action_mode == "admitted_request":
            request_schema = str(semantic_action_request.get("schema_version", "") or "")
            if (
                request_schema not in {"semantic_action_request_v0_1", "semantic_action_request_v0_2"}
                or semantic_action_request.get("ok") is not True
            ):
                return RuntimeControllerTaskResult(
                    ok=False,
                    outcome="failure",
                    detail="BOUNDED_VERIFIED_ACTION_SEMANTIC_REQUEST_INVALID",
                    diagnostics={"input_clean": True, "runner_owned": True},
                )
            request_metadata = dict(semantic_action_request.get("metadata", {}) or {})
            target_reference_kind = str(request_metadata.get("target_reference_kind", "") or "")
            allowed_request_kinds = {"semantic"} if request_schema == "semantic_action_request_v0_1" else {"semantic", "entity"}
            if target_reference_kind not in allowed_request_kinds:
                return RuntimeControllerTaskResult(
                    ok=False,
                    outcome="failure",
                    detail="BOUNDED_VERIFIED_ACTION_SEMANTIC_REQUEST_KIND_INVALID",
                    diagnostics={"input_clean": True, "runner_owned": True},
                )
            if target_reference_kind == "entity":
                bound_target = normalize_semantic_action_target_binding(
                    semantic_action_request.get("target")
                )
                if not bound_target:
                    return RuntimeControllerTaskResult(
                        ok=False,
                        outcome="failure",
                        detail="BOUNDED_VERIFIED_ACTION_BOUND_TARGET_INVALID",
                        diagnostics={"input_clean": True, "runner_owned": True},
                    )
                if str(request_metadata.get("target_identity", "") or "") != str(
                    bound_target.get("target_identity", "") or ""
                ):
                    return RuntimeControllerTaskResult(
                        ok=False,
                        outcome="failure",
                        detail="BOUNDED_VERIFIED_ACTION_BOUND_TARGET_IDENTITY_MISMATCH",
                        diagnostics={"input_clean": True, "runner_owned": True},
                    )
            if not str(request_metadata.get("dispatch_admission_contract", "") or ""):
                return RuntimeControllerTaskResult(
                    ok=False,
                    outcome="failure",
                    detail="BOUNDED_VERIFIED_ACTION_SEMANTIC_REQUEST_ADMISSION_REQUIRED",
                    diagnostics={"input_clean": True, "runner_owned": True},
                )
            final_policy = dict(request_metadata.get("dispatch_final_admission", {}) or {})
            priority_policy = dict(final_policy.get("priority_revalidation", {}) or {})
            revalidation_context = dict(priority_policy.get("revalidation_context", {}) or {})
            if (
                not bool(priority_policy.get("configured", False))
                or str(priority_policy.get("revalidation_context_kind", "") or "")
                != "decision_profile_stack"
                or str(revalidation_context.get("schema_version", "") or "")
                != "decision_profile_stack_revalidation_context_v0_1"
            ):
                return RuntimeControllerTaskResult(
                    ok=False,
                    outcome="failure",
                    detail="BOUNDED_VERIFIED_ACTION_SEMANTIC_REQUEST_EXACT_REVALIDATION_REQUIRED",
                    diagnostics={"input_clean": True, "runner_owned": True},
                )
            semantic_action = str(
                semantic_action_request.get("semantic_action", "") or ""
            ).strip()
            verification = dict(semantic_action_request.get("verification", {}) or {})
            if target_reference_kind == "entity" and str(verification.get("scope", "") or "").strip().lower() != TARGET_BOUND_VERIFICATION_SCOPE:
                return RuntimeControllerTaskResult(
                    ok=False,
                    outcome="failure",
                    detail="BOUNDED_VERIFIED_ACTION_BOUND_TARGET_VERIFICATION_REQUIRED",
                    diagnostics={"input_clean": True, "runner_owned": True},
                )
            try:
                SemanticControlAction.parse(semantic_action)
            except ValueError:
                semantic_action = ""
            verification_path = str(verification.get("path", "") or "").strip()
            verification_operator = str(
                verification.get("operator", "eq") or "eq"
            ).strip().lower()
            if (
                not semantic_action
                or not verification_path
                or verification_operator
                not in {"eq", "ne", "changed", "truthy", "falsy", "gt", "gte", "lt", "lte", "gt_before", "lt_before"}
            ):
                return RuntimeControllerTaskResult(
                    ok=False,
                    outcome="failure",
                    detail="BOUNDED_VERIFIED_ACTION_SEMANTIC_REQUEST_PAYLOAD_INVALID",
                    diagnostics={"input_clean": True, "runner_owned": True},
                )
        else:
            verification = dict(self.profile.verification)
            verification.update(_node_authored_verification(params))
            semantic_action = str(params.get("semantic_action", "") or "").strip()

        retry_policy = str(node.params.get("retry_policy", "until_verified") or "until_verified")
        max_attempts = int(node.params.get("max_attempts", self.profile.max_attempts) or self.profile.max_attempts)
        if retry_policy == "single_attempt":
            max_attempts = 1
        max_duration_ms = int(node.params.get("max_duration_ms", self.profile.max_duration_ms) or self.profile.max_duration_ms)
        required_newer_scene = bool(node.params.get("required_newer_scene", self.profile.required_newer_scene))
        if not semantic_action:
            return RuntimeControllerTaskResult(
                ok=False,
                outcome="failure",
                detail="BOUNDED_VERIFIED_ACTION_SEMANTIC_ACTION_REQUIRED",
                diagnostics={"input_clean": True, "runner_owned": True},
            )

        for attempt_index in range(1, max_attempts + 1):
            if task_cancellation is not None and task_cancellation.requested:
                outcome = "cancelled"
                terminal_reason = "CONTROLLER_TASK_REPLACEMENT_CANCELLED"
                break
            interrupt = run_control.checkpoint(
                node_id=node.id,
                detail="bounded_verified_action_precheck",
            ) if run_control is not None else ""
            if interrupt:
                outcome = "cancelled" if interrupt != "stopped" else "failure"
                terminal_reason = f"RUN_CONTROL_{str(interrupt).upper()}"
                break
            if self.now_ms() - started_at > max_duration_ms:
                outcome = "timeout"
                terminal_reason = "BOUNDED_VERIFIED_ACTION_DEADLINE_EXCEEDED"
                break

            controller_envelope = {
                "dispatch_id": str(node.params.get("dispatch_id", node.id) or node.id),
                "goal_id": str(node.params.get("active_goal_id", "") or f"goal:{node.id}"),
                "intent_id": str(node.params.get("active_intent_id", "") or f"intent:{node.id}"),
                "binding_id": str(node.params.get("executor_binding_id", "") or f"binding:{node.id}"),
                "executor_ref": str(node.params.get("atomic_executor_ref", "executor.semantic_action") or "executor.semantic_action"),
                "executor_kind": "atomic_executor",
                "task_type": "action",
                "intent_kind": str(node.params.get("controller_kind", "verified_action") or "verified_action"),
                "payload": {
                    "semantic_action": semantic_action,
                    "press_ms": max(1, int(node.params.get("press_ms", 60) or 60)),
                    "verification": dict(verification),
                    "bound_target": dict(bound_target),
                    "action_target": params.get("__bound_action_target"),
                    "max_verify_attempts": max(
                        1, int(node.params.get("post_action_verify_attempts", 6) or 6)
                    ),
                    "verify_interval_ms": max(
                        0, int(node.params.get("post_action_verify_interval_ms", 80) or 0)
                    ),
                },
            }
            before_scene: dict[str, Any] = {}
            if (
                semantic_action_mode == "admitted_request"
                and not bound_target
                and callable(self.latest_scene_state_peek)
            ):
                try:
                    peek_scene = _scene_dict(self.latest_scene_state_peek())
                except Exception:
                    peek_scene = {}
                peek_observation = verification_observation(
                    peek_scene, verification, bound_target=bound_target
                )
                peek_value = peek_observation.value
                if (
                    peek_value is not None
                    and _scene_can_reuse_admitted_request(
                        peek_scene, request_metadata, now_ms=self.now_ms()
                    )
                ):
                    before_scene = peek_scene
                    latest_scene_peek_reuse_count += 1
            if not before_scene:
                before_scene = self._observe(phase="controller_precheck", envelope=controller_envelope)
            if before_scene:
                terminal_scene_state = dict(before_scene)
            before_observation = verification_observation(
                before_scene, verification, bound_target=bound_target
            )
            before_value = before_observation.value
            verification_requires_fresh = bool(verification.get("required_fresh", True))
            if verification_requires_fresh and not _scene_is_fresh(before_scene):
                outcome = "cancelled"
                cancelled_before_issue = True
                terminal_reason = "BOUNDED_VERIFIED_ACTION_SCENE_NOT_FRESH_BEFORE_INPUT"
                break
            verification_scope = str(
                verification.get("scope", "scene") or "scene"
            ).strip().lower()
            if (
                verification_scope == TARGET_BOUND_VERIFICATION_SCOPE
                and not before_observation.lineage_compatible
            ):
                outcome = "cancelled"
                cancelled_before_issue = True
                terminal_reason = "BOUNDED_VERIFIED_ACTION_BOUND_TARGET_LINEAGE_CHANGED_BEFORE_INPUT"
                break
            # For target-bound verification, an absent/replaced target is the
            # more specific fail-closed cause.  Its verification path commonly
            # disappears with the entity, so checking path presence first hides
            # the actual target-lifecycle failure behind a generic observation
            # error.  No input is issued in either case.
            if (
                verification_scope == TARGET_BOUND_VERIFICATION_SCOPE
                and not before_observation.target_present
            ):
                outcome = "cancelled"
                cancelled_before_issue = True
                terminal_reason = "BOUNDED_VERIFIED_ACTION_BOUND_TARGET_NOT_PRESENT_BEFORE_INPUT"
                break
            if not before_observation.path_present:
                outcome = "cancelled"
                cancelled_before_issue = True
                terminal_reason = "BOUNDED_VERIFIED_ACTION_VERIFICATION_PATH_UNOBSERVED_BEFORE_INPUT"
                break
            reusable_pre_observation = bool(
                before_scene
                and (not verification_requires_fresh or _scene_is_fresh(before_scene))
                and before_observation.path_present
            )
            if reusable_pre_observation:
                controller_envelope["payload"]["_controller_pre_observed_scene"] = before_scene
                pre_observed_scene_reuse_count += 1
            if _compare(verification, before=before_value, after=before_value):
                ok = True
                outcome = "success"
                terminal_reason = "bounded_verified_action_precheck_already_satisfied"
                event_callback({"event_type": "precheck_satisfied", "status": "COMPLETED", "attempt": attempt_index})
                break

            if semantic_action_mode == "admitted_request":
                final_admission = evaluate_output_dispatch_final_admission(
                    {"semantic_action_request": semantic_action_request},
                    latest_scene_state=before_scene,
                    issue_boundary_monotonic=self.monotonic(),
                    strategy_utility_projector=self.strategy_utility_projector,
                )
                final_admission_check_count += 1
                last_final_admission = final_admission.to_dict()
                event_callback({
                    "event_type": "bounded_verified_action_final_admission",
                    "status": "COMPLETED" if final_admission.admitted else "CANCELLED",
                    "attempt": attempt_index,
                    "semantic_action": semantic_action,
                    "admitted": bool(final_admission.admitted),
                    "reason": str(final_admission.reason),
                })
                if not final_admission.admitted:
                    cancelled_before_issue = bool(
                        final_admission.outcome == "cancelled_before_issue"
                    )
                    outcome = "cancelled" if cancelled_before_issue else "failure"
                    terminal_reason = (
                        "BOUNDED_VERIFIED_ACTION_FINAL_ADMISSION_REJECTED:"
                        f"{final_admission.reason}"
                    )
                    break

            event_callback({
                "event_type": "atomic_action_dispatch",
                "status": "RUNNING",
                "attempt": attempt_index,
                "semantic_action": semantic_action,
                "task_signal": {
                    "signal_kind": TASK_SIGNAL_HEARTBEAT,
                    "sequence": attempt_index * 2 - 1,
                    "detail": "bounded_verified_action_atomic_dispatch",
                    "payload": {"attempt": attempt_index},
                },
            })
            receipt = normalize_goal_dispatch_receipt(
                self.atomic_executor(
                    envelope=controller_envelope,
                    node=node,
                    plan=plan,
                    run_control=run_control,
                )
            )
            action_count += 1
            receipt_payload = dict(receipt.payload or {})
            input_clean = (receipt_payload.get("input_clean") is True) and input_clean
            real_input = bool(receipt.real_input) or real_input
            semantic_result = dict(receipt_payload.get("semantic_action_result", {}) or {})
            observed_before_scene = _scene_dict(semantic_result.get("before_scene", {})) or before_scene
            observed_before_observation = verification_observation(
                observed_before_scene, verification, bound_target=bound_target
            )
            observed_before_value = observed_before_observation.value
            after_scene = _scene_dict(semantic_result.get("after_scene", {}))
            if not after_scene:
                after_scene = self._observe(phase="controller_post_action", envelope=controller_envelope)
            if after_scene:
                terminal_scene_state = dict(after_scene)
            after_observation = verification_observation(
                after_scene, verification, bound_target=bound_target
            )
            after_value = after_observation.value
            newer = _is_newer(observed_before_scene, after_scene)
            target_lineage_ok = bool(
                str(verification.get("scope", "scene") or "scene").strip().lower()
                != TARGET_BOUND_VERIFICATION_SCOPE
                or (
                    observed_before_observation.lineage_compatible
                    and after_observation.lineage_compatible
                )
            )
            verified = bool(
                receipt.status == "SUCCEEDED"
                and (not required_newer_scene or newer)
                and target_lineage_ok
                and _compare(verification, before=observed_before_value, after=after_value)
            )
            attempt_record = {
                "attempt": attempt_index,
                "atomic_action_count": 1,
                "pre_observed_scene_reused": reusable_pre_observation,
                "receipt": receipt.to_dict(),
                "before_scene_order": _scene_order(observed_before_scene),
                "after_scene_order": _scene_order(after_scene),
                "newer_scene": newer,
                "verified": verified,
                "target_identity": str(bound_target.get("target_identity", "") or ""),
                "before_target_present": bool(observed_before_observation.target_present),
                "after_target_present": bool(after_observation.target_present),
                "before_target_lineage_compatible": bool(observed_before_observation.lineage_compatible),
                "after_target_lineage_compatible": bool(after_observation.lineage_compatible),
            }
            attempts.append(attempt_record)
            event_callback({
                "event_type": "post_action_verification",
                "status": "RUNNING" if not verified else "COMPLETED",
                "attempt": attempt_index,
                "verified": verified,
                "newer_scene": newer,
                "task_signal": {
                    "signal_kind": TASK_SIGNAL_PROGRESS if verified else TASK_SIGNAL_HEARTBEAT,
                    "sequence": attempt_index * 2,
                    "detail": "bounded_verified_action_verified" if verified else "bounded_verified_action_retry",
                    "payload": {"attempt": attempt_index, "verified": verified},
                },
            })
            if not input_clean:
                terminal_reason = "BOUNDED_VERIFIED_ACTION_INPUT_NOT_CLEAN"
                break
            if verified:
                ok = True
                outcome = "success"
                terminal_reason = "bounded_verified_action_post_observation_verified"
                break
            terminal_reason = "BOUNDED_VERIFIED_ACTION_RETRY_EXHAUSTED"

        if terminal_scene_state and _scene_is_fresh(terminal_scene_state):
            prefetcher = self.scene_state_prefetcher
            if callable(prefetcher):
                terminal_scene_prefetch_attempt_count += 1
                try:
                    if bool(prefetcher(terminal_scene_state)):
                        terminal_scene_prefetch_success_count += 1
                except Exception:
                    # Prefetch is an optimization/handoff only. The next
                    # SceneStateSource still owns strict freshness admission.
                    pass

        return RuntimeControllerTaskResult(
            ok=ok,
            outcome=outcome,
            detail=terminal_reason,
            controller_result={
                "schema_version": "bounded_verified_action_controller_result_v0_1",
                "controller_id": str(node.params.get("controller_id", node.id) or node.id),
                "controller_kind": BOUNDED_VERIFIED_ACTION_CONTROLLER_KIND,
                "profile_id": self.profile.profile_id,
                "status": "COMPLETED" if ok else "CANCELLED" if outcome == "cancelled" else "FAILED",
                "ok": ok,
                "outcome": outcome,
                "reason": terminal_reason,
                "attempt_count": len(attempts),
                "max_attempts": max_attempts,
                "max_duration_ms": max_duration_ms,
                "retry_policy": retry_policy,
                "required_newer_scene": required_newer_scene,
                "semantic_action_mode": semantic_action_mode,
                "semantic_action": semantic_action,
                "verification": dict(verification),
                "atomic_action_count": action_count,
                "final_admission_check_count": final_admission_check_count,
                "last_final_admission": dict(last_final_admission),
                "cancelled_before_issue": cancelled_before_issue,
                "semantic_action_request": (
                    dict(semantic_action_request)
                    if semantic_action_mode == "admitted_request"
                    else {}
                ),
                "bound_target": dict(bound_target),
                "target_identity": str(bound_target.get("target_identity", "") or ""),
                "pre_observed_scene_reuse_count": pre_observed_scene_reuse_count,
                "latest_scene_peek_reuse_count": latest_scene_peek_reuse_count,
                "terminal_scene_prefetch_attempt_count": terminal_scene_prefetch_attempt_count,
                "terminal_scene_prefetch_success_count": terminal_scene_prefetch_success_count,
                "terminal_scene_frame_id": str(terminal_scene_state.get("frame_id", "") or ""),
                "exactly_one_action_per_attempt": all(item.get("atomic_action_count") == 1 for item in attempts),
                "input_clean": input_clean,
                "real_input": real_input,
                "attempts": attempts,
            },
            diagnostics={
                "runner_owned": True,
                "controller_kind": BOUNDED_VERIFIED_ACTION_CONTROLLER_KIND,
                "profile_id": self.profile.profile_id,
                "bounded": True,
                "arbitrary_flow": False,
                "direct_input_backend": False,
                "direct_capture": False,
                "input_clean": input_clean,
                "pre_observed_scene_reuse_count": pre_observed_scene_reuse_count,
                "latest_scene_peek_reuse_count": latest_scene_peek_reuse_count,
                "terminal_scene_prefetch_attempt_count": terminal_scene_prefetch_attempt_count,
                "terminal_scene_prefetch_success_count": terminal_scene_prefetch_success_count,
            },
        )


class SupervisedSemanticPulseDriver:
    """Map semantic controls to the already-materialized supervised input runtime.

    This adapter owns no behavior loop, window resolution, output backend or
    authorization.  It receives one host-owned input capability and translates
    a GameControlProfile binding into bounded key_down/key_up or key_press
    requests or pointer requests scoped by a supplied ActionTarget. The
    supervised runtime remains the sole InputOwnership and
    dispatch authority.
    """

    def __init__(
        self,
        *,
        profile: GameControlProfile,
        supervised_runtime: Any,
        plan: Any,
        owner: str,
        sleep_fn: Callable[[float], None] = time.sleep,
        compiled_output_transport: Mapping[str, Any] | None = None,
        monotonic_fn: Callable[[], float] = time.monotonic,
        replay_monotonic_fn: Callable[[], float] | None = None,
    ) -> None:
        self.profile = profile
        self.supervised_runtime = supervised_runtime
        self.plan = plan
        self.owner = str(owner or "continuous_semantic_pulse")
        self.compiled_output_transport = dict(compiled_output_transport or {})
        self.sleep_fn = sleep_fn
        self.monotonic_fn = replay_monotonic_fn or monotonic_fn
        self.replay = replay_monotonic_fn is not None
        self._receipts: list[dict[str, Any]] = []
        self._task_cancellation: ControllerTaskCancellationToken | None = None
        self._hold_guard: Callable[[], bool] | None = None
        self._hold_guard_interval_ms: int = 0
        self._scene_issue_guard: Callable[[float], Mapping[str, Any]] | None = None
        self._pulse_deadline: float | None = None
        self._pulse_preparation_deadline: float | None = None
        self._pulse_ready_at: float | None = None
        self._pulse_duration_s: float = 0.0
        self._enforce_hold_deadline_before_issue: bool = True
        self._driver_lock = threading.RLock()
        self._held_bindings: dict[SemanticControlAction, Any] = {}
        self._hold_lease_deadline: float | None = None
        self._hold_lease_timer: threading.Timer | None = None
        self._hold_lease_generation: int = 0
        self._lease_expired_release_count: int = 0
        self._lease_expired_pending_notice: bool = False
        self._cleanup_failed = False

    def _cancel_hold_lease_timer(self) -> None:
        timer = self._hold_lease_timer
        self._hold_lease_timer = None
        if timer is not None:
            timer.cancel()

    def _arm_hold_lease_timer(self, lease_ms: float) -> None:
        self._cancel_hold_lease_timer()
        if not self._held_bindings or self.replay:
            return
        self._hold_lease_generation += 1
        generation = self._hold_lease_generation
        delay_s = max(0.001, int(lease_ms) / 1000.0)
        timer = threading.Timer(delay_s, self._on_hold_lease_timer, args=(generation,))
        timer.daemon = True
        self._hold_lease_timer = timer
        timer.start()

    def _on_hold_lease_timer(self, generation: int) -> None:
        with self._driver_lock:
            if generation != self._hold_lease_generation or not self._held_bindings:
                return
            self._hold_lease_timer = None
            self._lease_expired_release_count += 1
            self._lease_expired_pending_notice = True
            self.release_held_actions("continuous_differential_lease_expired")

    @property
    def lease_expired_release_count(self) -> int:
        with self._driver_lock:
            return int(self._lease_expired_release_count)

    def consume_lease_expired_notice(self) -> bool:
        with self._driver_lock:
            if self.replay and self.hold_lease_expired:
                self._on_hold_lease_timer(self._hold_lease_generation)
            noticed = self._lease_expired_pending_notice
            self._lease_expired_pending_notice = False
            return noticed

    @property
    def held_actions(self) -> tuple[SemanticControlAction, ...]:
        with self._driver_lock:
            return tuple(self._held_bindings.keys())

    @property
    def hold_lease_expired(self) -> bool:
        with self._driver_lock:
            return (
                bool(self._held_bindings)
                and self._hold_lease_deadline is not None
                and self.monotonic_fn() >= self._hold_lease_deadline
            )

    def limit_held_actions_lease(self, deadline: float) -> float | None:
        """Shorten an existing hold without issuing keys or renewing its lease."""
        with self._driver_lock:
            current = self._hold_lease_deadline
            now = self.monotonic_fn()
            if not self._held_bindings or current is None or now >= min(current, deadline):
                return None
            if not {binding.binding for binding in self._held_bindings.values()}.issubset(
                self.supervised_runtime._held_keys()
            ):
                return None
            if deadline < current:
                self._hold_lease_deadline = deadline
                self._arm_hold_lease_timer((deadline - now) * 1000.0)
            return self._hold_lease_deadline

    @property
    def real_input(self) -> bool:
        return bool(getattr(self.supervised_runtime, "real_input", False))

    @property
    def input_clean(self) -> bool:
        ownership = getattr(self.supervised_runtime, "ownership", None)
        return bool(getattr(ownership, "clean", True)) and not self._cleanup_failed

    @property
    def receipts(self) -> list[dict[str, Any]]:
        with self._driver_lock:
            return list(self._receipts)

    @property
    def receipt_count(self) -> int:
        with self._driver_lock:
            return len(self._receipts)

    def receipts_since(self, checkpoint: int) -> list[dict[str, Any]]:
        with self._driver_lock:
            start = max(0, min(len(self._receipts), int(checkpoint or 0)))
            return [dict(item) for item in self._receipts[start:]]

    @property
    def latest_receipt(self) -> dict[str, Any]:
        with self._driver_lock:
            return dict(self._receipts[-1]) if self._receipts else {}

    def bind_task_cancellation(self, token: ControllerTaskCancellationToken | None) -> None:
        self._task_cancellation = token

    def bind_hold_guard(self, guard: Callable[[], bool] | None, *, interval_ms: int = 0) -> None:
        """Bind a controller-owned guard for an already-held semantic pulse.

        The driver remains input-only: it never interprets SceneState or behavior.
        The owning Controller may provide a cheap bounded guard that asks whether
        the current admitted action is still safe to continue while the key is
        physically held.  This decouples normal pulse length from preemption
        latency without a second scheduler or benchmark-specific branch.
        """

        self._hold_guard = guard
        self._hold_guard_interval_ms = max(0, int(interval_ms or 0))

    def bind_scene_issue_guard(self, guard: Callable[[float], Mapping[str, Any]] | None) -> None:
        """Private, task-scoped restriction composed with original IO admission."""
        self._scene_issue_guard = guard

    def _record_pulse_cancellation(self, binding, *, phase: str) -> None:
        physical_field = "physical_button" if binding.device_type == "mouse" else "physical_key"
        self._receipts.append(
            {
                "semantic_action": binding.semantic_action.value,
                physical_field: binding.binding,
                "phase": str(phase),
                "reason": "controller_task_cancellation",
                "dispatch_detail": "CONTROLLER_TASK_REPLACEMENT_CANCELLED_DURING_PULSE",
                "ok": False,
                "real_input": bool(self.real_input),
                "input_result": {},
            }
        )

    def _dispatch(self, action: str, *, key: str = "", button: str = "", press_ms: int = 0,
                  action_target: Mapping[str, Any] | None = None, clicks: int = 0,
                  semantic: SemanticControlAction, reason: str) -> bool:
        runtime_node = SimpleNamespace(
            id=f"{self.owner}:{semantic.value}:{action}",
            op=str(action),
            params={
                "key": str(key),
                **({"duration": press_ms / 1000} if press_ms else {}),
                "coordinate_space": action_target["coordinate_space"] if action_target else "screen",
                **({"x": action_target["x"], "y": action_target["y"],
                    "target_mode": "action_target_v1"} if action_target else {}),
                **({"button": button} if button else {}),
                **(
                    {"compiled_output_transport": dict(self.compiled_output_transport)}
                    if self.compiled_output_transport
                    else {}
                ),
                "__output_metadata": {
                    "continuous_stateful_controller": True,
                    "semantic_action": semantic.value,
                    "game_control_profile_id": self.profile.profile_id,
                    "controller_owner": self.owner,
                    "reason": str(reason),
                    **({"action_target": dict(action_target)} if action_target else {}),
                    **({"clicks": clicks} if clicks else {}),
                    **({"hold_ms": 0} if action == "mouse_click" else {}),
                },
            },
        )
        # Never guard releases: expiry must still allow the held input to end.
        if action not in {"key_up", "mouse_up"}:
            scene_guard = self._scene_issue_guard
            if self._pulse_preparation_deadline is not None:
                def preparation_completed(issue_boundary_monotonic):
                    now = self.monotonic_fn()
                    if self._task_cancellation is not None and self._task_cancellation.requested:
                        return {"admitted": False, "reason": "CONTROLLER_TASK_CANCELLED_BEFORE_ISSUE",
                                "outcome": "cancelled_before_issue"}
                    for name in ('cancel_requested', 'emergency_stop_requested', 'human_takeover_requested'):
                        signal = getattr(self.supervised_runtime, name, None)
                        if callable(signal) and signal():
                            return {"admitted": False, "reason": "CONTINUOUS_PULSE_CANCELLED_BEFORE_ISSUE:" + name,
                                    "outcome": "cancelled_before_issue"}
                    deadline = self._pulse_preparation_deadline
                    if deadline is not None:
                        if now >= deadline:
                            return {"admitted": False, "reason": "CONTINUOUS_PULSE_PREPARATION_DEADLINE_EXPIRED",
                                    "outcome": "cancelled_before_issue"}
                        # Arm exactly once, before final scene/lease admission
                        # and native issue. Never renew at key_down return.
                        self._pulse_ready_at = now
                        if self._enforce_hold_deadline_before_issue:
                            self._pulse_deadline = now + self._pulse_duration_s
                            self._pulse_preparation_deadline = None
                    if self._enforce_hold_deadline_before_issue and self._pulse_deadline is not None and now >= self._pulse_deadline:
                        return {"admitted": False, "reason": "CONTINUOUS_PULSE_DEADLINE_EXPIRED",
                                "outcome": "cancelled_before_issue"}
                    return {"admitted": True}
                runtime_node.dispatch_preparation_completed = preparation_completed
            if scene_guard is not None or self._pulse_deadline is not None or self._pulse_preparation_deadline is not None:
                def issue_guard(issue_boundary_monotonic):
                    preparation = self._pulse_preparation_deadline
                    deadline = preparation if preparation is not None else self._pulse_deadline
                    reason = ("CONTINUOUS_PULSE_PREPARATION_DEADLINE_EXPIRED" if preparation is not None
                              else "CONTINUOUS_PULSE_DEADLINE_EXPIRED")
                    if self._task_cancellation is not None and self._task_cancellation.requested:
                        return {"admitted": False, "reason": "CONTROLLER_TASK_CANCELLED_BEFORE_ISSUE",
                                "outcome": "cancelled_before_issue"}
                    for name in ('cancel_requested', 'emergency_stop_requested', 'human_takeover_requested'):
                        signal = getattr(self.supervised_runtime, name, None)
                        if callable(signal) and signal():
                            return {"admitted": False, "reason": "CONTINUOUS_PULSE_CANCELLED_BEFORE_ISSUE:" + name,
                                    "outcome": "cancelled_before_issue"}
                    if deadline is not None and self.monotonic_fn() >= deadline:
                        return {"admitted": False, "reason": reason,
                                "outcome": "cancelled_before_issue"}
                    moment = self.monotonic_fn() if self.replay else issue_boundary_monotonic
                    admission = scene_guard(moment) if scene_guard is not None else {"ok": True, "admitted": True}
                    # A successful scene/window check cannot renew this pulse.
                    # Count its actual cost at the final Python issue boundary.
                    if deadline is not None and self.monotonic_fn() >= deadline:
                        return {"admitted": False, "reason": reason,
                                "outcome": "cancelled_before_issue"}
                    return admission
                runtime_node.dispatch_final_admission = issue_guard
        dispatch_started = self.monotonic_fn()
        with self._driver_lock:
            try:
                if action == "mouse_up":
                    receipt = self.supervised_runtime.release_held_mouse_button(button, reason)
                    result = SimpleNamespace(ok=receipt["confirmed"], detail=receipt["error"],
                                             input_result=receipt["input_result"])
                else:
                    result = self.supervised_runtime.execute(runtime_node, self.plan)
            except Exception as exc:
                # Unknown issue state must still release every attempted group key.
                result = SimpleNamespace(ok=False, detail="PULSE_DISPATCH_EXCEPTION:" + type(exc).__name__,
                    input_result={"input_issue_state": "UNKNOWN", "error": str(exc)})
            dispatch_finished = self.monotonic_fn()
            ok = bool(getattr(result, "ok", False))
            dispatch_detail = str(getattr(result, "detail", "") or "")
            input_result = dict(getattr(result, "input_result", {}) or {})
            self._receipts.append(
                {
                    "semantic_action": semantic.value,
                    "physical_key": str(key),
                    **({"physical_button": button} if button else {}),
                    "dispatch_started_monotonic": dispatch_started,
                    "dispatch_returned_monotonic": dispatch_finished,
                    "os_atomic_group": False,
                    "phase": str(action),
                    "reason": str(reason),
                    "dispatch_detail": dispatch_detail,
                    "ok": ok,
                    "real_input": None if input_result.get("input_issue_state") == "UNKNOWN" else bool(
                        ok
                        and not bool(input_result.get("dry_run", True))
                        and bool(input_result.get("real_input_enabled", False))
                    ),
                    "input_result": input_result,
                }
            )
            return ok

    def pulse(self, action: SemanticControlAction, duration_ms: int, *,
              action_target: Mapping[str, Any] | None = None) -> bool:
        return self.pulse_actions((action,), duration_ms, action_target=action_target)

    def pulse_actions(
        self,
        actions,
        duration_ms: int,
        *,
        concurrent_action=None,
        on_hold_started=None,
        enforce_hold_deadline_before_issue: bool = True,
        action_target: Mapping[str, Any] | None = None,
        press_ms: int = 0,
    ) -> bool:
        """Shared issue deadline; release deadlines are requests, not OS timing guarantees."""
        try:
            requested = tuple(actions)
            if concurrent_action:
                bindings = self.profile.resolve_move_action_composition(
                    requested, concurrent_action['semantic_action']
                )
            elif len(requested) == 1 and not SemanticControlAction.parse(requested[0]).value.startswith("move_"):
                # A standalone bound behavior is not a movement group.
                bindings = (self.profile.resolve(requested[0]),)
            else:
                bindings = self.profile.resolve_movement_group(requested)
            extra_hold_ms = int(concurrent_action['press_ms']) if concurrent_action else 0
            if concurrent_action and not 1 <= extra_hold_ms <= 10000:
                raise ValueError('COMPOSITION_PRESS_BUDGET_OUT_OF_RANGE')
        except (TypeError, ValueError, KeyError) as exc:
            self._receipts.append({"phase": "rejected", "ok": False,
                "reason": "PULSE_GROUP_CONFIGURATION:" + str(exc), "real_input": False})
            return False
        semantic, binding = bindings[0].semantic_action, bindings[0]
        mouse = binding.device_type == "mouse"
        cancellation = self._task_cancellation
        if cancellation is not None and cancellation.requested:
            self._record_pulse_cancellation(binding, phase="cancelled_before_mouse_down" if mouse else "cancelled_before_key_down")
            return False
        if mouse and not (
            isinstance(action_target, Mapping)
            and action_target.get("schema_version") == "action_target_v1"
            and action_target.get("ok") is True
            and all(type(action_target.get(axis)) is int for axis in ("x", "y"))
            and action_target.get("coordinate_space")
        ):
            self._receipts.append(
                {
                    "semantic_action": semantic.value,
                    "physical_button": binding.binding,
                    "phase": "rejected",
                    "reason": "SEMANTIC_MOUSE_ACTION_TARGET_REQUIRED",
                    "ok": False,
                    "real_input": False,
                    "input_result": {},
                }
            )
            return False
        if binding.modifiers:
            self._receipts.append(
                {
                    "semantic_action": semantic.value,
                    "physical_key": binding.binding,
                    "phase": "rejected",
                    "reason": "continuous_semantic_pulse_modifiers_not_supported_v0_1",
                    "ok": False,
                    "real_input": False,
                    "input_result": {},
                }
            )
            return False
        if binding.action_mode in {"press", "toggle"}:
            if mouse:
                wheel = binding.binding in MOUSE_WHEEL_BINDINGS
                return self._dispatch(
                    "mouse_scroll" if wheel else "mouse_click",
                    button="" if wheel else binding.binding,
                    clicks=(1 if binding.binding == "wheel_up" else -1) if wheel else 0,
                    action_target=action_target,
                    semantic=semantic, reason="continuous_semantic_press",
                )
            return self._dispatch(
                "key_press",
                key=binding.binding,
                press_ms=press_ms,
                semantic=semantic,
                reason=f"continuous_semantic_{binding.action_mode}",
            )

        pulse_started = self.monotonic_fn()
        self._pulse_duration_s = max(0, int(duration_ms)) / 1000.0
        self._enforce_hold_deadline_before_issue = bool(enforce_hold_deadline_before_issue)
        # Separate bounded dependency/window preparation from physical hold.
        # Existing runtime/run deadlines and exact scene/lease checks still
        # apply; this one-second ceiling grants no extra input authority.
        preparation_deadline = pulse_started + 1.0
        self._pulse_preparation_deadline = preparation_deadline
        self._pulse_ready_at = None
        # Dry-run / non-issuing fixtures may never enter a backend issue gate.
        # They retain the original dispatch-entry bound, never a fresh hold.
        deadline = (pulse_started + self._pulse_duration_s) if self._enforce_hold_deadline_before_issue else None
        self._pulse_deadline = deadline
        down_ok = True
        attempted = []
        for item in bindings:
            attempted.append(item)
            key_started = self.monotonic_fn()
            issued = self._dispatch("mouse_down" if mouse else "key_down",
                **({"button": item.binding, "action_target": action_target} if mouse else {"key": item.binding}),
                semantic=item.semantic_action,
                reason="continuous_semantic_pulse_begin")
            down_returned = self.monotonic_fn()
            if self._pulse_deadline is None:
                self._pulse_deadline = down_returned + self._pulse_duration_s
            deadline = self._pulse_deadline
            hold_started = self._pulse_ready_at if self._pulse_ready_at is not None else pulse_started
            self._receipts[-1]["pulse_timing"] = {
                "preparation_started_at_monotonic": pulse_started,
                "preparation_deadline_monotonic": preparation_deadline,
                "preparation_completed_at_monotonic": self._pulse_ready_at,
                "preparation_elapsed_ms": max(0.0, ((self._pulse_ready_at if self._pulse_ready_at is not None else down_returned)-pulse_started)*1000),
                "started_at_monotonic": hold_started,
                "deadline_monotonic": deadline,
                "key_down_returned_at_monotonic": down_returned,
                "key_down_call_ms": max(0.0, (down_returned-key_started)*1000),
                "post_preparation_dispatch_ms": max(0.0, (down_returned-hold_started)*1000),
                "hold_wait_budget_exhausted": down_returned >= deadline,
                "deadline_renewed": False,
                "group_size": len(bindings), "sequential_issue_index": len(attempted)-1,
                "os_atomic_group": False,
            }
            if concurrent_action:
                self._receipts[-1]['pulse_timing']['key_release_deadline_monotonic'] = (
                    min(deadline, key_started+extra_hold_ms/1000) if item == bindings[-1] else deadline)
            if not issued:
                down_ok = False
                break
        if not down_ok:
            self._pulse_deadline = self._pulse_preparation_deadline = None
            self._enforce_hold_deadline_before_issue = True
            if not mouse:
                for item in reversed(attempted):
                    self._dispatch("key_up", key=item.binding, semantic=item.semantic_action,
                        reason="continuous_semantic_partial_group_release")
            self.release_all("continuous_semantic_mouse_down_failed" if mouse else "continuous_semantic_key_down_failed")
            return False
        up_ok = False
        early_released = False
        early_release_ok = True
        extra_release_at = min(deadline, key_started + extra_hold_ms/1000) if concurrent_action else deadline
        cancelled_during_pulse = False
        hold_guard_rejected = False
        hold_guard_failed = False
        try:
            if on_hold_started is not None:
                on_hold_started()
            guard = self._hold_guard
            guard_interval_ms = max(0, int(self._hold_guard_interval_ms))
            while True:
                if concurrent_action and not early_released and self.monotonic_fn() >= extra_release_at:
                    extra = bindings[-1]
                    early_release_ok = self._dispatch('key_up', key=extra.binding, semantic=extra.semantic_action,
                        reason='continuous_concurrent_action_end')
                    self._receipts[-1]['pulse_timing'] = dict(release_deadline_monotonic=extra_release_at,
                        key_up_returned_at_monotonic=self.monotonic_fn(), os_atomic_group=False)
                    early_released = True
                    if not early_release_ok:
                        break
                remaining = deadline - self.monotonic_fn()
                if remaining <= 0:
                    break
                # The pulse uses an elapsed-time deadline, including dispatch
                # and guard costs. Guards must only read Owner-published facts;
                # no synchronous capture/inference is allowed while held.
                wait_s = min(remaining, (guard_interval_ms or 16) / 1000.0)
                if concurrent_action and not early_released:
                    wait_s = min(wait_s, max(0, extra_release_at-self.monotonic_fn()))
                if cancellation is not None and not self.replay:
                    cancelled_during_pulse = bool(cancellation.wait(wait_s))
                else:
                    wake = self.monotonic_fn() + wait_s
                    self.sleep_fn(wait_s)
                    # A custom sleeper may return early. Do not busy-spin or
                    # count requested sleep as elapsed time.
                    rest = min(deadline, wake) - self.monotonic_fn()
                    if rest > 0 and not self.replay:
                        time.sleep(rest)
                    cancelled_during_pulse = bool(cancellation and cancellation.requested)
                if cancelled_during_pulse or self.monotonic_fn() >= deadline:
                    break
                if any(callable(getattr(self.supervised_runtime, name, None)) and getattr(self.supervised_runtime, name)()
                       for name in ('cancel_requested','emergency_stop_requested','human_takeover_requested')):
                    cancelled_during_pulse = True
                    break
                if guard is not None:
                    try:
                        if not bool(guard()):
                            hold_guard_rejected = True
                            break
                    except Exception:
                        hold_guard_failed = True
                        break
        finally:
            self._pulse_deadline = None
            self._pulse_preparation_deadline = None
            self._enforce_hold_deadline_before_issue = True
            up_ok = early_release_ok
            for item in reversed(attempted):
                if concurrent_action and early_released and item == bindings[-1]:
                    continue
                released = self._dispatch("mouse_up" if mouse else "key_up",
                    **({"button": item.binding} if mouse else {"key": item.binding}), semantic=item.semantic_action,
                    reason="continuous_semantic_pulse_end")
                if concurrent_action:
                    self._receipts[-1]['pulse_timing'] = dict(
                        release_deadline_monotonic=extra_release_at if item == bindings[-1] else deadline,
                        key_up_returned_at_monotonic=self.monotonic_fn(), os_atomic_group=False)
                up_ok = bool(released and up_ok)
            if not up_ok:
                self.release_all("continuous_semantic_mouse_up_failed" if mouse else "continuous_semantic_key_up_failed")
        if cancelled_during_pulse:
            self._record_pulse_cancellation(binding, phase="cancelled_during_hold")
            return False
        if hold_guard_rejected:
            self._receipts.append(
                {
                    "semantic_action": semantic.value,
                    "physical_key": str(binding.binding),
                    "phase": "cancelled_during_hold_guard",
                    "reason": "continuous_hold_guard_rejected",
                    "dispatch_detail": "CONTINUOUS_HOLD_GUARD_CANCELLED_BY_FINAL_ADMISSION",
                    "ok": False,
                    "real_input": bool(self.real_input),
                    "input_result": {},
                }
            )
            return False
        if hold_guard_failed:
            self._receipts.append(
                {
                    "semantic_action": semantic.value,
                    "physical_key": str(binding.binding),
                    "phase": "failed_during_hold_guard",
                    "reason": "continuous_hold_guard_error",
                    "dispatch_detail": "CONTINUOUS_HOLD_GUARD_ERROR_FAIL_CLOSED",
                    "ok": False,
                    "real_input": bool(self.real_input),
                    "input_result": {},
                }
            )
            return False
        return bool(down_ok and up_ok and self.input_clean)

    def sync_held_actions(self, actions, *, lease_ms: int) -> bool:
        """Update held directional keys differentially under one InputOwnership lease.

        Unchanged directions issue zero redundant key_up/key_down events while still
        re-validating the scene issue guard, window binding, and cancel/takeover signals
        before renewing the bounded lease deadline and arming its expiry timer.
        """
        with self._driver_lock:
            self._cancel_hold_lease_timer()
            cancellation = self._task_cancellation
            if cancellation is not None and cancellation.requested:
                self.release_held_actions("continuous_differential_cancelled")
                return False
            for name in ("cancel_requested", "emergency_stop_requested", "human_takeover_requested"):
                signal = getattr(self.supervised_runtime, name, None)
                if callable(signal) and signal():
                    self.release_held_actions("continuous_differential_cancelled:" + name)
                    return False

            requested = tuple(actions)
            if not requested:
                return self.release_held_actions("continuous_differential_idle")
            try:
                bindings = self.profile.resolve_movement_group(requested)
            except (TypeError, ValueError, KeyError) as exc:
                self.release_held_actions("continuous_differential_invalid_group")
                self._receipts.append({
                    "phase": "rejected",
                    "ok": False,
                    "reason": "DIFFERENTIAL_GROUP_CONFIGURATION:" + str(exc),
                    "real_input": False,
                })
                return False
            for binding in bindings:
                if binding.device_type != "keyboard" or binding.modifiers or binding.action_mode in {"press", "toggle"}:
                    self.release_held_actions("continuous_differential_unsupported_binding")
                    self._receipts.append({
                        "semantic_action": binding.semantic_action.value,
                        "physical_key": binding.binding,
                        "phase": "rejected",
                        "reason": "continuous_differential_hold_keyboard_only",
                        "ok": False,
                        "real_input": False,
                        "input_result": {},
                    })
                    return False

            desired_map = {item.semantic_action: item for item in bindings}
            to_release = [item for action, item in list(self._held_bindings.items()) if action not in desired_map]
            to_press = [item for action, item in desired_map.items() if action not in self._held_bindings]

            if not to_release and not to_press:
                scene_guard = self._scene_issue_guard
                if scene_guard is not None:
                    admission = scene_guard(self.monotonic_fn())
                    if not bool(dict(admission or {}).get("admitted", False)):
                        self.release_held_actions("continuous_differential_lease_rejected")
                        self._receipts.append({
                            "semantic_action": bindings[0].semantic_action.value,
                            "physical_key": str(bindings[0].binding),
                            "phase": "cancelled_during_hold_guard",
                            "reason": "continuous_differential_lease_rejected",
                            "dispatch_detail": str(dict(admission or {}).get("reason", "CONTINUOUS_DIFFERENTIAL_LEASE_REJECTED")),
                            "ok": False,
                            "real_input": bool(self.real_input),
                            "input_result": {},
                        })
                        return False
                self._hold_lease_deadline = self.monotonic_fn() + max(1, int(lease_ms)) / 1000.0
                self._arm_hold_lease_timer(lease_ms)
                return True

            for item in to_release:
                released = self._dispatch(
                    "key_up",
                    key=item.binding,
                    semantic=item.semantic_action,
                    reason="continuous_differential_direction_change",
                )
                self._held_bindings.pop(item.semantic_action, None)
                if not released:
                    self.release_held_actions("continuous_differential_release_failed")
                    return False

            if to_press:
                self._pulse_preparation_deadline = self.monotonic_fn() + 1.0
                self._pulse_deadline = None
                self._pulse_ready_at = None
                self._enforce_hold_deadline_before_issue = False
                try:
                    for item in to_press:
                        issued = self._dispatch(
                            "key_down",
                            key=item.binding,
                            semantic=item.semantic_action,
                            reason="continuous_differential_hold_begin",
                        )
                        if not issued:
                            self._held_bindings[item.semantic_action] = item
                            self.release_held_actions("continuous_differential_key_down_failed")
                            return False
                        self._held_bindings[item.semantic_action] = item
                finally:
                    self._pulse_preparation_deadline = None
                    self._pulse_deadline = None
                    self._enforce_hold_deadline_before_issue = True

            self._hold_lease_deadline = self.monotonic_fn() + max(1, int(lease_ms)) / 1000.0
            self._arm_hold_lease_timer(lease_ms)
            return True

    def release_held_actions(self, reason: str) -> bool:
        """Release every active differential-hold key and confirm InputOwnership cleanup."""
        with self._driver_lock:
            self._cancel_hold_lease_timer()
            self._hold_lease_generation += 1
            held_items = list(reversed(list(self._held_bindings.values())))
            self._held_bindings.clear()
            self._hold_lease_deadline = None
            up_ok = True
            for item in held_items:
                released = self._dispatch(
                    "key_up",
                    key=item.binding,
                    semantic=item.semantic_action,
                    reason=str(reason or "continuous_differential_hold_end"),
                )
                up_ok = bool(released and up_ok)
            all_ok = self.release_all(str(reason or "continuous_differential_hold_end"))
            return bool(up_ok and all_ok and self.input_clean)

    def release_all(self, reason: str) -> bool:
        with self._driver_lock:
            self._cancel_hold_lease_timer()
            self._hold_lease_generation += 1
            self._held_bindings.clear()
            self._hold_lease_deadline = None
            release = getattr(self.supervised_runtime, "release_all", None)
            if not callable(release):
                return self.input_clean
            try:
                clean = bool(release(str(reason or "continuous_semantic_terminal_release")))
            except Exception as exc:
                clean = False
                self._receipts.append({"phase": "release_all", "ok": False,
                    "reason": "PULSE_CLEANUP_EXCEPTION:" + type(exc).__name__,
                    "input_result": {"input_issue_state": "UNKNOWN"}})
            if not clean:
                self._cleanup_failed = True
            return clean and self.input_clean


@dataclass(frozen=True)
class TimedDirectionalActionControllerExecutor:
    profile: GameControlProfile
    directions: tuple[str, ...]
    hold_ms: int
    supervised_runtime: Any
    output_transport: Mapping[str, Any]
    sleep_fn: Callable[[float], None]
    action_mode: str = "hold"
    tap_hold_ms: int = TIMED_DIRECTIONAL_DEFAULT_TAP_HOLD_MS
    tap_gap_ms: int = TIMED_DIRECTIONAL_DEFAULT_TAP_GAP_MS
    replay_monotonic_fn: Callable[[], float] | None = None

    def __call__(self, *, node, plan, run_control, event_callback=None, task_cancellation=None):
        node_params = dict(getattr(node, "params", {}) or {})
        base_config = {
            "directions": self.directions,
            "hold_ms": self.hold_ms,
            "action_mode": self.action_mode,
            "tap_hold_ms": self.tap_hold_ms,
            "tap_gap_ms": self.tap_gap_ms,
        }
        try:
            effective_cfg, applied_controller_params = resolve_timed_directional_controller_params(
                base_config,
                node_params.get("controller_params"),
            )
        except ValueError as exc:
            raise ControllerProductError(str(exc)) from exc
        eff_directions = tuple(effective_cfg["directions"])
        eff_hold_ms = int(effective_cfg["hold_ms"])
        eff_action_mode = str(effective_cfg["action_mode"])
        eff_tap_hold_ms = int(effective_cfg["tap_hold_ms"])
        eff_tap_gap_ms = int(effective_cfg["tap_gap_ms"])
        if applied_controller_params:
            try:
                eff_bindings = self.profile.resolve_movement_group(eff_directions)
                if any(binding.action_mode != "hold" or binding.modifiers for binding in eff_bindings):
                    raise ValueError("direction requires a plain keyboard hold binding")
            except (ValueError, KeyError) as exc:
                raise ControllerProductError(
                    f"TIMED_DIRECTIONAL_MOVEMENT_BINDING_INVALID: {getattr(node, 'id', '')}: {exc}"
                ) from exc

        driver = SupervisedSemanticPulseDriver(
            profile=self.profile, supervised_runtime=self.supervised_runtime,
            plan=plan, owner=node.id, sleep_fn=self.sleep_fn,
            compiled_output_transport=self.output_transport,
            replay_monotonic_fn=self.replay_monotonic_fn,
        )
        driver.bind_task_cancellation(task_cancellation)

        def interruption() -> str:
            if task_cancellation is not None and task_cancellation.requested:
                return "cancelled"
            if self.supervised_runtime.time_budget_expired():
                return "timeout"
            for name in ("cancel_requested", "emergency_stop_requested", "human_takeover_requested"):
                signal = getattr(self.supervised_runtime, name, None)
                if callable(signal) and signal():
                    return "cancelled"
            return run_control.hold_interruption()

        def issue_admission(_issue_at: float) -> dict[str, Any]:
            reason = interruption()
            return {
                "ok": not reason, "admitted": not reason,
                "reason": f"TIMED_DIRECTIONAL_ACTION_{reason.upper()}" if reason else "timed_directional_action_admitted",
                "outcome": "cancelled_before_issue" if reason else "admitted",
            }

        driver.bind_scene_issue_guard(issue_admission)
        driver.bind_hold_guard(lambda: not interruption())

        def publish_hold_started():
            event_callback({
                "event_type": "timed_directional_hold_started",
                "task_signal": {
                    "signal_kind": "PROGRESS", "sequence": 1, "detail": "timed_directional_hold_started",
                    "payload": {
                        "real_input": driver.real_input,
                        "action_mode": eff_action_mode,
                        "directions": list(eff_directions),
                        "hold_ms": eff_hold_ms,
                    },
                },
            })

        def wait_tap_gap() -> bool:
            gap_deadline = driver.monotonic_fn() + max(0, int(eff_tap_gap_ms)) / 1000.0
            while True:
                if interruption():
                    bindings = self.profile.resolve_movement_group(eff_directions)
                    driver._record_pulse_cancellation(
                        semantic=bindings[0].semantic_action,
                        key=bindings[0].binding,
                        phase="cancelled_during_tap_gap",
                    )
                    return False
                remaining = gap_deadline - driver.monotonic_fn()
                if remaining <= 0:
                    return True
                wait_s = min(remaining, 0.016)
                if driver.replay:
                    self.sleep_fn(wait_s)
                elif task_cancellation is not None:
                    if task_cancellation.wait(wait_s):
                        bindings = self.profile.resolve_movement_group(eff_directions)
                        driver._record_pulse_cancellation(
                            semantic=bindings[0].semantic_action,
                            key=bindings[0].binding,
                            phase="cancelled_during_tap_gap",
                        )
                        return False
                else:
                    wake = driver.monotonic_fn() + wait_s
                    self.sleep_fn(wait_s)
                    rest = min(gap_deadline, wake) - driver.monotonic_fn()
                    if rest > 0:
                        time.sleep(rest)

        hold_started_cb = publish_hold_started if task_cancellation is not None and event_callback is not None else None
        if eff_action_mode == "double_tap_hold":
            tap_completed = driver.pulse_actions(
                eff_directions, eff_tap_hold_ms, enforce_hold_deadline_before_issue=False
            )
            if tap_completed and wait_tap_gap():
                pulse_completed = driver.pulse_actions(
                    eff_directions, eff_hold_ms, on_hold_started=hold_started_cb,
                )
            else:
                pulse_completed = False
        else:
            pulse_completed = driver.pulse_actions(
                eff_directions, eff_hold_ms, on_hold_started=hold_started_cb,
            )
        receipts = driver.receipts
        issued = sum(
            receipt["phase"] == "key_down" and not receipt["input_result"].get("dry_run", True)
            and output_dispatch_issued(receipt["input_result"].get("metadata"))
            for receipt in receipts
        )
        expected_issued = len(eff_directions) * (2 if eff_action_mode == "double_tap_hold" else 1)
        input_clean = driver.input_clean and not self.supervised_runtime.input_release_unconfirmed
        ok = pulse_completed and input_clean and (not driver.real_input or issued == expected_issued)
        interrupted = interruption() if not ok else ""
        supervision_reason = self.supervised_runtime.terminal_reason
        if ok:
            outcome, detail = "success", "TIMED_DIRECTIONAL_ACTION_COMPLETED" if driver.real_input else "TIMED_DIRECTIONAL_ACTION_SIMULATED"
        elif interrupted == "timeout" or supervision_reason == "TIMED_OUT":
            outcome, detail = "timeout", "TIMED_DIRECTIONAL_ACTION_TIMEOUT"
        elif interrupted in {"cancelled", "stopped"} or supervision_reason in {"CANCELLED", "EMERGENCY_STOPPED", "USER_TAKEOVER"}:
            outcome, detail = "cancelled", supervision_reason or interrupted
        else:
            outcome = "failure" if issued else "rejected"
            detail = next((item["dispatch_detail"] for item in receipts if not item["ok"] and item.get("dispatch_detail")),
                          interrupted or "TIMED_DIRECTIONAL_ACTION_NOT_COMPLETED")
        controller_payload: dict[str, Any] = {
            "controller_kind": TIMED_DIRECTIONAL_ACTION, "ok": ok, "outcome": outcome, "reason": detail,
            "action_mode": eff_action_mode,
            "directions": list(eff_directions), "hold_ms": eff_hold_ms, "game_control_profile_id": self.profile.profile_id,
            "applied_controller_params": deepcopy(applied_controller_params),
            "input_receipts": receipts, "input_clean": input_clean, "real_input": bool(issued),
            "effect_truth": "EFFECT_UNKNOWN",
        }
        if eff_action_mode == "double_tap_hold":
            controller_payload["tap_hold_ms"] = int(eff_tap_hold_ms)
            controller_payload["tap_gap_ms"] = int(eff_tap_gap_ms)
        return RuntimeControllerTaskResult(ok=ok, outcome=outcome, detail=detail, controller_result=controller_payload)


@dataclass(frozen=True)
class WeightedActionPoolControllerExecutor:
    """Runner-managed cooldown-aware single-step skill-pool controller.

    Executes one weighted selection cycle per invocation and yields back to the
    Orchestrator default handoff so Scoped Watchers can preempt cleanly while
    the Stage Cycle freezes approved ``action_pool_params`` across segments.
    """

    pool_scope: str
    actions: tuple[dict[str, Any], ...]
    idle_poll_ms: int
    supervised_runtime: Any
    output_transport: Mapping[str, Any]
    sleep_fn: Callable[[float], None]
    cooldown_store: dict[str, dict[str, float]]
    cooldown_lock: threading.Lock
    scene_state_provider: Callable[..., Any] | None = None
    facing_keys: Mapping[str, str] = field(default_factory=dict)
    last_facing: dict[str, Any] = field(default_factory=dict)
    action_pool_chooser: Callable[..., Any] | None = None
    replay_monotonic_fn: Callable[[], float] | None = None

    def __call__(self, *, node, plan, run_control, event_callback=None, task_cancellation=None):
        monotonic = self.replay_monotonic_fn or time.monotonic
        node_params = dict(getattr(node, "params", {}) or {})
        raw_pool_params = node_params.get("action_pool_params")
        try:
            eff_actions, applied_overrides = apply_weighted_action_pool_strategy_overrides(
                [dict(item) for item in self.actions],
                raw_pool_params,
            )
            if "movement_params" in node_params:
                eff_actions = limit_pool_engagement(eff_actions, normalize_engagement_overrides(node_params["movement_params"]))
        except ValueError as exc:
            raise ControllerProductError(str(exc)) from exc

        def interruption() -> str:
            if task_cancellation is not None and task_cancellation.requested:
                return "cancelled"
            if self.supervised_runtime.time_budget_expired():
                return "timeout"
            for name in ("cancel_requested", "emergency_stop_requested", "human_takeover_requested"):
                signal = getattr(self.supervised_runtime, name, None)
                if callable(signal) and signal():
                    return "cancelled"
            return run_control.hold_interruption()

        def cooperative_wait_ms(duration_ms: int) -> bool:
            if duration_ms <= 0:
                return not interruption()
            deadline = monotonic() + (float(duration_ms) / 1000.0)
            while True:
                if interruption():
                    return False
                remaining = deadline - monotonic()
                if remaining <= 0:
                    return True
                wait_s = min(remaining, 0.016)
                if self.replay_monotonic_fn is not None:
                    self.sleep_fn(wait_s)
                elif task_cancellation is not None:
                    if task_cancellation.wait(wait_s):
                        return False
                else:
                    wake = monotonic() + wait_s
                    self.sleep_fn(wait_s)
                    rest = min(deadline, wake) - monotonic()
                    if rest > 0:
                        time.sleep(rest)

        spatial = {} if any(action.get("spatial_condition") for action in eff_actions) else None
        scene = (_scene_dict(self.scene_state_provider(phase="before_action", envelope={}))
                 if spatial is not None and self.scene_state_provider else {})
        with self.cooldown_lock:
            ready_at = self.cooldown_store.setdefault(self.pool_scope, {})
            selected, _weights, remaining_map = select_weighted_pool_action(
                eff_actions, ready_at, monotonic(), choose=self.action_pool_chooser,
                scene=scene, spatial=spatial, facing_hint=self.last_facing,
            )

        if selected is None:
            min_rem = min(remaining_map.values(), default=self.idle_poll_ms)
            wait_ms = max(
                1,
                min(int(self.idle_poll_ms), int(min_rem) if min_rem is not None else int(self.idle_poll_ms)),
            )
            if task_cancellation is not None and event_callback is not None:
                event_callback(
                    {
                        "event_type": "weighted_action_pool_cycle_started",
                        "task_signal": {
                            "signal_kind": "PROGRESS",
                            "sequence": 1,
                            "detail": "weighted_action_pool_cycle_started",
                            "payload": {
                                "pool_scope": self.pool_scope,
                                "action_id": "",
                                "real_input": False,
                                "idle_cooldown": True,
                            },
                        },
                    }
                )
            waited_ok = cooperative_wait_ms(wait_ms)
            interrupted = "" if waited_ok else interruption()
            supervision_reason = self.supervised_runtime.terminal_reason
            status = spatial["status"] if spatial is not None else "no_available_action"
            if waited_ok and status == "reposition_required":
                self.last_facing.clear()
                ok, outcome, detail = True, status, "WEIGHTED_ACTION_POOL_REPOSITION_REQUIRED"
            elif waited_ok:
                idle_reason = "COOLDOWN" if spatial is None else status.upper()
                ok, outcome, detail = True, "success", f"WEIGHTED_ACTION_POOL_IDLE_{idle_reason}"
            elif interrupted == "timeout" or supervision_reason == "TIMED_OUT":
                ok, outcome, detail = False, "timeout", "WEIGHTED_ACTION_POOL_TIMEOUT"
            else:
                ok, outcome, detail = False, "cancelled", supervision_reason or interrupted or "cancelled"
            input_clean = not self.supervised_runtime.input_release_unconfirmed
            return RuntimeControllerTaskResult(
                ok=ok and input_clean,
                outcome=outcome,
                detail=detail,
                controller_result={
                    "controller_kind": WEIGHTED_ACTION_POOL_ACTION,
                    "ok": ok and input_clean,
                    "outcome": outcome,
                    "reason": detail,
                    "pool_scope": self.pool_scope,
                    "pool_status": status,
                    **({"spatial": spatial} if spatial is not None else {}),
                    "selected_action_id": "",
                    "applied_action_pool_params": deepcopy(applied_overrides),
                    "atomic_action_count": 0,
                    "input_receipts": [],
                    "input_clean": input_clean,
                    "real_input": False,
                    "effect_truth": "EFFECT_UNKNOWN",
                },
            )

        action_id = str(selected["action_id"])
        key = str(selected["key"])
        hold_ms = max(0, int(selected.get("hold_ms", 0) or 0))
        wait_ms = max(0, int(selected.get("wait_ms", 0) or 0))
        cooldown_ms = max(0, int(selected.get("cooldown_ms", 0) or 0))
        owner_id = str(getattr(node, "id", "") or f"weighted_action_pool:{self.pool_scope}")
        receipts: list[dict[str, Any]] = []

        def _make_key_node(action_op: str, reason: str, *, guarded: bool, physical_key: str) -> Any:
            rnode = SimpleNamespace(
                id=f"{owner_id}:{action_id}:{action_op}",
                op=action_op,
                params={
                    "key": physical_key,
                    **({"duration": FACING_TAP_MS / 1000.0} if action_op == "key_press" else {}),
                    "coordinate_space": "screen",
                    **(
                        {"compiled_output_transport": dict(self.output_transport)}
                        if self.output_transport
                        else {}
                    ),
                    "__output_metadata": {
                        "continuous_stateful_controller": True,
                        "weighted_action_pool": self.pool_scope,
                        "weighted_action_id": action_id,
                        "controller_owner": owner_id,
                        "reason": reason,
                    },
                },
            )
            if guarded:
                def issue_guard(_issue_at: float) -> dict[str, Any]:
                    reason_int = interruption()
                    if not reason_int and selected.get("spatial_target") and not revalidate_spatial_action(
                        selected, scene, int(_issue_at * 1000),
                    ):
                        reason_int = "scene_no_longer_admits"
                    return {
                        "ok": not reason_int,
                        "admitted": not reason_int,
                        "reason": (
                            f"WEIGHTED_ACTION_POOL_{reason_int.upper()}"
                            if reason_int
                            else "weighted_action_pool_admitted"
                        ),
                        "outcome": "cancelled_before_issue" if reason_int else "admitted",
                    }
                rnode.dispatch_final_admission = issue_guard
            return rnode

        def _exec_key(action_op: str, reason: str, *, guarded: bool, physical_key: str = key) -> tuple[bool, dict[str, Any], str]:
            started = time.monotonic()
            rnode = _make_key_node(action_op, reason, guarded=guarded, physical_key=physical_key)
            try:
                res = self.supervised_runtime.execute(rnode, plan)
            except Exception as exc:
                res = SimpleNamespace(
                    ok=False,
                    detail="WEIGHTED_ACTION_POOL_DISPATCH_EXCEPTION:" + type(exc).__name__,
                    input_result={"input_issue_state": "UNKNOWN", "error": str(exc)},
                )
            finished = time.monotonic()
            res_ok = bool(getattr(res, "ok", False))
            res_detail = str(getattr(res, "detail", "") or "")
            ir = dict(getattr(res, "input_result", {}) or {})
            receipts.append(
                {
                    "weighted_action_id": action_id,
                    "physical_key": physical_key,
                    "dispatch_started_monotonic": started,
                    "dispatch_returned_monotonic": finished,
                    "phase": action_op,
                    "reason": reason,
                    "dispatch_detail": res_detail,
                    "ok": res_ok,
                    "real_input": (
                        None
                        if ir.get("input_issue_state") == "UNKNOWN"
                        else bool(
                            res_ok
                            and not bool(ir.get("dry_run", True))
                            and bool(ir.get("real_input_enabled", False))
                        )
                    ),
                    "input_result": ir,
                }
            )
            return res_ok, ir, res_detail

        pre_int = interruption()
        if pre_int:
            input_clean = not self.supervised_runtime.input_release_unconfirmed
            outcome = "timeout" if pre_int == "timeout" else "cancelled"
            return RuntimeControllerTaskResult(
                ok=False,
                outcome=outcome,
                detail=pre_int,
                controller_result={
                    "controller_kind": WEIGHTED_ACTION_POOL_ACTION,
                    "ok": False,
                    "outcome": outcome,
                    "reason": pre_int,
                    "pool_scope": self.pool_scope,
                    "pool_status": "cancelled_before_issue",
                    "selected_action_id": action_id,
                    "applied_action_pool_params": deepcopy(applied_overrides),
                    "atomic_action_count": 0,
                    "input_receipts": receipts,
                    "input_clean": input_clean,
                    "real_input": False,
                    "effect_truth": "EFFECT_UNKNOWN",
                },
            )

        direction = selected.get("spatial_target", {}).get("turn_direction")
        turn_issued = False
        if direction:
            turn_ok, turn_input, turn_detail = _exec_key(
                "key_press", "weighted_action_pool_face", guarded=True, physical_key=self.facing_keys[str(direction)],
            )
            turn_issued = output_dispatch_issued(turn_input.get("metadata") or {})
            clean = not self.supervised_runtime.input_release_unconfirmed
            if turn_ok and clean:
                scene = _scene_dict(self.scene_state_provider(phase="after_action", envelope={}))
                if turn_issued:
                    self.last_facing.update(identity=selected["spatial_target"]["identity"], direction=direction,
                                            at_ms=int(scene.get("observed_at_ms") or 0))
            allowed = turn_ok and clean and revalidate_spatial_action(
                selected, scene, int(monotonic() * 1000), after_turn=True,
            )
            if not allowed:
                detail = ("WEIGHTED_ACTION_POOL_TURN_SCENE_NO_LONGER_ADMITS" if turn_ok and clean else
                          turn_detail or "WEIGHTED_ACTION_POOL_TURN_REJECTED")
                safe_to_observe = turn_ok and clean
                return RuntimeControllerTaskResult(
                    ok=safe_to_observe, outcome="success" if safe_to_observe else "failure", detail=detail,
                    controller_result={"controller_kind": WEIGHTED_ACTION_POOL_ACTION, "pool_scope": self.pool_scope,
                                       "input_clean": clean, "input_receipts": receipts, "reason": detail,
                                       "skill_input_issued": False,
                                       "pool_status": "turn_scene_no_longer_admits" if safe_to_observe else "turn_rejected",
                                       "atomic_action_count": int(turn_ok), "selected_action_id": "",
                                       "effect_truth": "EFFECT_UNKNOWN",
                                       "real_input": turn_issued},
                )
        down_ok, down_ir, down_detail = _exec_key("key_down", "weighted_action_pool_press", guarded=True)
        down_meta = down_ir.get("metadata") or {}
        down_issued = (not bool(down_ir.get("dry_run", True))) and output_dispatch_issued(down_meta)
        simulated_ok = bool(down_ir.get("dry_run", False)) and down_ok
        down_unknown = down_ir.get("input_issue_state") == "UNKNOWN"

        if down_issued:
            issued_at = output_dispatch_lifecycle_snapshot(down_meta).get("issued_at_monotonic")
            with self.cooldown_lock:
                ready_at = self.cooldown_store.setdefault(self.pool_scope, {})
                ready_at[action_id] = (
                    float(issued_at) if issued_at is not None else time.monotonic()
                ) + (float(cooldown_ms) / 1000.0)

        if (down_ok or down_issued or simulated_ok) and task_cancellation is not None and event_callback is not None:
            event_callback(
                {
                    "event_type": "weighted_action_pool_cycle_started",
                    "task_signal": {
                        "signal_kind": "PROGRESS",
                        "sequence": 1,
                        "detail": "weighted_action_pool_cycle_started",
                        "payload": {
                            "pool_scope": self.pool_scope,
                            "action_id": action_id,
                            "real_input": bool(down_issued),
                        },
                    },
                }
            )

        hold_ok = True
        up_ok = True
        attempted_up = False
        if down_ok or down_issued or down_unknown:
            try:
                if down_ok and hold_ms > 0:
                    hold_ok = cooperative_wait_ms(hold_ms)
            finally:
                attempted_up = True
                up_ok, _up_ir, _up_detail = _exec_key("key_up", "weighted_action_pool_release", guarded=False)
                if not up_ok:
                    release_fn = getattr(self.supervised_runtime, "release_all", None)
                    if callable(release_fn):
                        release_fn("weighted_action_pool_key_up_failed")

        wait_ok = True
        if down_ok and up_ok and hold_ok and wait_ms > 0:
            wait_ok = cooperative_wait_ms(wait_ms)

        input_clean = (not self.supervised_runtime.input_release_unconfirmed) and (
            up_ok if attempted_up else True
        )
        ok = bool(down_ok and up_ok and hold_ok and wait_ok and input_clean)
        interrupted = interruption() if not ok else ""
        supervision_reason = self.supervised_runtime.terminal_reason
        if ok:
            outcome = "success"
            detail = (
                "WEIGHTED_ACTION_POOL_ACTION_COMPLETED"
                if down_issued
                else "WEIGHTED_ACTION_POOL_ACTION_SIMULATED"
            )
            pool_status = "issued" if down_issued else "simulated"
        elif interrupted == "timeout" or supervision_reason == "TIMED_OUT":
            outcome, detail, pool_status = "timeout", "WEIGHTED_ACTION_POOL_TIMEOUT", "timeout"
        elif interrupted in {"cancelled", "stopped"} or supervision_reason in {
            "CANCELLED",
            "EMERGENCY_STOPPED",
            "USER_TAKEOVER",
        }:
            outcome, detail, pool_status = "cancelled", supervision_reason or interrupted, "cancelled"
        else:
            outcome = "failure" if down_issued else "rejected"
            detail = down_detail or interrupted or "WEIGHTED_ACTION_POOL_ACTION_NOT_COMPLETED"
            pool_status = "issued_failed" if down_issued else "not_issued"

        return RuntimeControllerTaskResult(
            ok=ok,
            outcome=outcome,
            detail=detail,
            controller_result={
                "controller_kind": WEIGHTED_ACTION_POOL_ACTION,
                "ok": ok,
                "outcome": outcome,
                "reason": detail,
                "pool_scope": self.pool_scope,
                "pool_status": pool_status,
                "selected_action_id": action_id,
                "applied_action_pool_params": deepcopy(applied_overrides),
                "atomic_action_count": int(down_issued or simulated_ok) + int(turn_issued),
                **({"spatial": spatial, "spatial_target": selected.get("spatial_target")} if spatial is not None else {}),
                **({"skill_input_issued": down_issued} if spatial is not None else {}),
                "input_receipts": receipts,
                "input_clean": input_clean,
                "real_input": bool(down_issued or turn_issued),
                "effect_truth": "EFFECT_UNKNOWN",
            },
        )


class ContinuousMoveToControllerExecutor:
    """Bounded multi-frame MoveTo controller over neutral SceneState facts.

    The controller repeatedly observes the host-provided SceneState, selects a
    semantic direction, and invokes one host-injected atomic semantic executor.
    It does not capture frames, resolve windows, choose an output backend or
    call InputService directly.
    """

    def __init__(
        self,
        *,
        profile: ControllerProfileResource,
        atomic_executor: Callable[..., Any],
        scene_state_provider: Callable[..., Any],
        input_driver: SupervisedSemanticPulseDriver,
        scene_state_prefetcher: Callable[[Mapping[str, Any] | None], Any] | None = None,
        now_ms: Callable[[], int] | None = None,
        replay_monotonic_fn: Callable[[], float] | None = None,
    ) -> None:
        self.profile = profile
        self.atomic_executor = atomic_executor
        self.scene_state_provider = scene_state_provider
        self.input_driver = input_driver
        self.scene_state_prefetcher = scene_state_prefetcher
        self.monotonic = replay_monotonic_fn or time.monotonic
        self.now_ms = now_ms or (lambda: int(self.monotonic() * 1000))
        self.replay = replay_monotonic_fn is not None
        self.invocation_count = 0

    def _observe(self, *, phase: str, node: Any, tick: int) -> dict[str, Any]:
        return _scene_dict(
            self.scene_state_provider(
                phase=phase,
                envelope={
                    "controller_kind": CONTINUOUS_MOVE_TO_CONTROLLER_KIND,
                    "controller_node_id": str(getattr(node, "id", "") or ""),
                    "tick": int(tick),
                    **{key: node.params[key] for key in ("target_entity_role", "target_entity_id", "entity_selector")
                       if node.params.get(key)},
                    **({"target_selection_invocation": f"controller:{node.id}:{self.invocation_count}"}
                       if node.params.get("entity_selector") else {}),
                },
            )
        )

    @staticmethod
    def _number(scene: dict[str, Any], path: str) -> float | None:
        value = _read_path(scene, path)
        try:
            number = float(value)
            return number if not isinstance(value, bool) and math.isfinite(number) else None
        except (TypeError, ValueError):
            return None

    def __call__(
        self,
        *,
        node: Any,
        plan: Any,
        run_control: Any,
        event_callback: Callable[[dict[str, Any]], None],
        task_cancellation: ControllerTaskCancellationToken | None = None,
    ) -> RuntimeControllerTaskResult:
        self.invocation_count += 1
        params = dict(getattr(node, "params", {}) or {})
        engagement = params.get("__bound_engagement")
        if "__bound_engagement" in params:
            if (not isinstance(engagement, Mapping) or not engagement.get("track_id")
                    or params.get("target_mode") != "scene_path" or params.get("movement_plane") != "xy"):
                raise ControllerProductError("CONTINUOUS_MOVE_TO_CURRENT_ENGAGEMENT_REQUIRED")
            parse_spatial_condition({field: engagement[field] for field in ("min_dx", "max_dx", "max_abs_dy")
                                     if engagement.get(field) is not None})
            params["target_entity_role"] = engagement["target_role"]
            params["require_entity_evidence"] = True
            # The ordinary observer uses node params when selecting its current target.
            node = replace(node, params=params)
        movement_overrides = normalize_engagement_overrides(params.get("__bound_movement_params", {}))
        params.update(movement_overrides)
        _validate_authorable_continuous_move_to_params(params)
        target_mode = str(params.get("target_mode", "scene_path") or "scene_path").strip().lower()
        player_path = str(params.get("player_path", "player.position.x") or "player.position.x")
        target_path = str(params.get("target_path", "navigation.target_position.x") or "navigation.target_position.x")
        xy = params.get("movement_plane", "horizontal") == "xy"
        player_y_path = str(params.get("player_y_path", "player.position.y"))
        target_y_path = str(params.get("target_y_path", "navigation.target_position.y"))
        axis_deadzone = float(params.get("axis_deadzone", 6.0))
        observed_speed = None
        observed_axis_speeds = [None, None]
        velocity_samples = (
            {"x": deque(maxlen=5), "y": deque(maxlen=5)}
            if params.get("calibrate_stationary_target_velocity") else None
        )
        uses_action_target = target_mode in {"action_target", "spatial_action_target"}
        raw_bound_action_target = params.get("__bound_action_target")
        has_bound_action_target = bool(
            uses_action_target or raw_bound_action_target is not None
        )
        action_target = (
            dict(raw_bound_action_target or {})
            if has_bound_action_target and isinstance(raw_bound_action_target, Mapping)
            else {}
        )
        strict_entities = bool(params.get("require_entity_evidence", False))
        action_target_x: float | None = None
        action_target_y: float | None = None
        action_target_coordinate_space = ""
        action_target_metadata: dict[str, Any] = {}
        action_target_admission_mode = ""
        if has_bound_action_target:
            if action_target.get("schema_version") != "action_target_v1" or action_target.get("ok") is not True:
                raise ControllerProductError("CONTINUOUS_MOVE_TO_ACTION_TARGET_INVALID")
            if str(action_target.get("target_type", "point") or "point") != "point":
                raise ControllerProductError("CONTINUOUS_MOVE_TO_ACTION_TARGET_TYPE_UNSUPPORTED")
            try:
                action_target_x = float(action_target.get("x"))
                action_target_y = float(action_target.get("y"))
            except (TypeError, ValueError) as exc:
                raise ControllerProductError("CONTINUOUS_MOVE_TO_ACTION_TARGET_POINT_REQUIRED") from exc
            action_target_coordinate_space = str(action_target.get("coordinate_space", "") or "").strip()
            if not action_target_coordinate_space:
                raise ControllerProductError("CONTINUOUS_MOVE_TO_ACTION_TARGET_COORDINATE_SPACE_REQUIRED")
            action_target_metadata = dict(action_target.get("metadata", {}) or {})
            target_reference_kind = str(
                action_target_metadata.get("target_reference_kind", "") or ""
            ).strip().lower()
            if target_reference_kind not in {"spatial", "entity"}:
                raise ControllerProductError(
                    "CONTINUOUS_MOVE_TO_ACTION_TARGET_REFERENCE_KIND_UNSUPPORTED"
                )
            dispatch_admission_contract = str(
                action_target_metadata.get("dispatch_admission_contract", "") or ""
            ).strip()
            final_policy = dict(
                action_target_metadata.get("dispatch_final_admission", {}) or {}
            )
            if dispatch_admission_contract:
                priority_policy = dict(
                    final_policy.get("priority_revalidation", {}) or {}
                )
                revalidation_context = dict(
                    priority_policy.get("revalidation_context", {}) or {}
                )
                if (
                    not final_policy
                    or priority_policy.get("configured") is not True
                    or str(
                        priority_policy.get(
                            "revalidation_context_kind", ""
                        )
                        or ""
                    )
                    != "decision_profile_stack"
                    or str(
                        revalidation_context.get("schema_version", "") or ""
                    )
                    != "decision_profile_stack_revalidation_context_v0_1"
                ):
                    raise ControllerProductError(
                        "CONTINUOUS_MOVE_TO_ACTION_TARGET_EXACT_REVALIDATION_REQUIRED"
                    )
                action_target_admission_mode = "intent_dispatch_admission"
            elif _recognition_action_target_exact_guard_valid(
                action_target_metadata
            ):
                action_target_admission_mode = (
                    "recognition_exact_issue_final_admission"
                )
            elif _spatial_action_target_exact_guard_valid(
                action_target_metadata
            ):
                action_target_admission_mode = (
                    "spatial_exact_issue_final_admission"
                )
            else:
                raise ControllerProductError(
                    "CONTINUOUS_MOVE_TO_ACTION_TARGET_ADMISSION_CONTRACT_REQUIRED"
                )
        applied_controller_params: dict[str, Any] = {}
        if has_bound_action_target and isinstance(
            action_target_metadata.get("controller_params"), Mapping
        ):
            bound_controller_params = dict(action_target_metadata["controller_params"])
            allowed_override_keys = ("pulse_ms", "axis_deadzone", "stop_radius", "concurrent_action", *ENGAGEMENT_RADIUS_FIELDS)
            unsupported_keys = sorted(
                set(str(k) for k in bound_controller_params) - set(allowed_override_keys)
            )
            if unsupported_keys:
                raise ControllerProductError(
                    f"CONTINUOUS_MOVE_TO_ADMITTED_CONTROLLER_PARAM_UNSUPPORTED: {','.join(unsupported_keys)}"
                )
            for key in allowed_override_keys:
                if key in bound_controller_params:
                    params[key] = deepcopy(bound_controller_params[key])
                    applied_controller_params[key] = deepcopy(bound_controller_params[key])
            if applied_controller_params:
                _validate_authorable_continuous_move_to_params(params)
                axis_deadzone = float(params.get("axis_deadzone", 6.0))
        stop_radius = float(params.get("stop_radius", 18.0))
        uses_box = xy and (bool(engagement) or any(params.get(field) is not None for field in ENGAGEMENT_RADIUS_FIELDS))
        radius_x = params.get("stop_radius_x")
        radius_y = params.get("stop_radius_y")
        min_dx = float(engagement["min_dx"]) if engagement else 0.0
        max_dx = float(radius_x if radius_x is not None else stop_radius)
        max_abs_dy = float(radius_y if radius_y is not None else stop_radius)
        if engagement:
            if engagement["max_dx"] is not None:
                max_dx = float(engagement["max_dx"]) if radius_x is None else min(max_dx, engagement["max_dx"])
            if engagement["max_abs_dy"] is not None:
                max_abs_dy = float(engagement["max_abs_dy"]) if radius_y is None else min(max_abs_dy, engagement["max_abs_dy"])
        if min_dx > max_dx:
            raise ControllerProductError("CONTINUOUS_MOVE_TO_ENGAGEMENT_RANGE_EMPTY")

        def correction(dx, dy):
            if not uses_box:
                return dx, dy
            horizontal = abs(dx) - min(max(abs(dx), min_dx), max_dx)
            vertical = max(0.0, abs(dy) - max_abs_dy)
            return (horizontal if dx >= 0 else -horizontal, vertical if dy >= 0 else -vertical)

        max_ticks = int(params.get("max_ticks", 24))
        max_duration_ms = int(params.get("max_duration_ms", self.profile.max_duration_ms) or self.profile.max_duration_ms)
        pulse_ms = int(params.get("pulse_ms", 70))
        hold_mode = str(params.get("hold_mode", "discrete_pulse") or "discrete_pulse").strip().lower()
        differential_hold = hold_mode == "continuous_differential"
        hold_lease_ms = int(
            params.get("hold_lease_ms")
            if params.get("hold_lease_ms") is not None
            else min(2000, max(180, pulse_ms * 3))
        )
        preemption_probe_interval_ms = int(params.get("preemption_probe_interval_ms", 16))
        arrival_required = int(params.get("arrival_confirmation_frames", 2))
        minimum_progress = float(params.get("minimum_progress", 1.0))
        stuck_tick_limit = int(params.get("stuck_tick_limit", 3))
        unstick_limit = params.get("unstick_max_attempts", 0)
        unstick_pulse_ms = params.get("unstick_pulse_ms", 240)
        unstick_records = []
        arrival_action = str(params.get("on_arrival_semantic_action", "") or "").strip()
        arrival_press_ms = params.get("on_arrival_press_ms", 80)
        arrival_action_records = []
        arrival_target_disappeared = False
        max_direction_changes = int(params.get("max_direction_changes", 8))
        verify_attempts = int(params.get("post_action_verify_attempts", 5))
        verify_interval_ms = int(params.get("post_action_verify_interval_ms", 60))
        reacquire_timeout_ms = int(params.get('reacquire_timeout_ms', 0))
        occlusion_hold_ms = int(params.get("player_occlusion_hold_ms", 0))
        occlusion_max_frames = int(params.get("player_occlusion_hold_max_frames", 4))
        occlusion_hold_started = occlusion_hold_deadline = None
        occlusion_hold_frames = 0
        occlusion_hold_elapsed_ms = 0.0
        reacquisition_records: list[dict[str, Any]] = []
        visual_motion_records: list[dict[str, Any]] = []
        concurrent_action = _concurrent_action_from_params(params)
        concurrent_action_attempted = False
        recovery_policy = _recovery_policy_from_params(params)
        recovery_enabled = bool(recovery_policy.get("enabled", False))
        recovery_attempt_limit = int(recovery_policy.get("max_attempts", 0) or 0)
        recovery_deadline_ms = int(recovery_policy.get("max_duration_ms", 0) or 0)

        started_at = self.now_ms()
        bind_task_cancellation = getattr(self.input_driver, "bind_task_cancellation", None)
        if callable(bind_task_cancellation):
            bind_task_cancellation(task_cancellation)
        ticks = 0
        atomic_action_count = 0
        arrival_confirmations = 0
        stuck_ticks = 0
        stuck_ticks_total = 0
        direction_changes = 0
        previous_axis_directions: dict[str, SemanticControlAction] = {}
        last_consumed_scene: dict[str, Any] = {}
        cached_post_action_scene: dict[str, Any] = {}
        direct_observation_count = 0
        reused_post_action_scene_count = 0
        reused_pre_action_scene_count = 0
        start_distance: float | None = None
        final_distance: float | None = None
        min_distance_reached: float | None = None
        receipts: list[dict[str, Any]] = []
        recovery_records: list[dict[str, Any]] = []
        recovery_attempt_count = 0
        recovery_action_count = 0
        shortened_pulse_reobservations = 0
        scene_fact_generation = 1
        invalidated_scene_frame_ids: list[Any] = []
        input_clean = True
        real_input = False
        last_pulse_before_scene: dict[str, Any] = {}
        last_pulse_after_scene: dict[str, Any] = {}
        last_pulse_started_monotonic: float | None = None
        last_pulse_concurrent_rejected = False
        terminal_outcome = "failure"
        terminal_reason = "CONTINUOUS_MOVE_TO_FAILED"
        ok = False
        signal_sequence = 0
        final_admission_check_count = 0
        last_final_admission: dict[str, Any] = {}
        cancelled_before_issue = False
        hold_preemption_probe_count = 0
        hold_preemption_new_scene_count = 0
        hold_preemption_admission_check_count = 0
        hold_preemption_rejection_count = 0
        hold_preemption_prefetch_attempt_count = 0
        hold_preemption_prefetch_success_count = 0
        terminal_scene_prefetch_attempt_count = 0
        terminal_scene_prefetch_success_count = 0
        transient_capture_idle_observation_count = 0
        hold_preemption_capture_idle_count = 0
        last_hold_preemption_scene: dict[str, Any] = {}
        last_hold_preemption_admission: dict[str, Any] = {}
        navigation_identity = None
        last_navigation_admission: dict[str, Any] = {}
        latch_enabled = bool(params.get("latch_target_on_occlusion", False))
        latch_distance = float(params.get("latch_max_distance_px", 240.0))
        latch_max_age_ms = min(1200.0, max(900.0, float(hold_lease_ms) * 3.0))
        latched_target = None
        latched_target_at_ms = 0.0
        facing_receipts: list[dict[str, Any]] = []
        faced_direction = 0
        diff_segment_actions: tuple[SemanticControlAction, ...] = ()
        diff_segment_axes: tuple[int, ...] = ()
        diff_segment_before_scene: dict[str, Any] = {}
        diff_segment_started_monotonic: float = 0.0
        diff_segment_receipt_checkpoint: int = 0
        diff_segment_index = 0
        diff_step_decisions = 0
        diff_lease_renewals = 0
        diff_progress_best_distance: float | None = None
        diff_progress_window_started_ms: int = started_at
        diff_axis_best_err: list[float | None] = [None, None]
        diff_axis_best_pos: list[float | None] = [None, None]
        diff_axis_sign: list[int] = [0, 0]
        diff_axis_window_started_ms: list[int] = [started_at, started_at]
        diff_axis_stuck_ticks: list[int] = [0, 0]
        diff_stuck_axis: str = ""
        diff_prev_player: tuple[float, float] | None = None
        diff_prev_obs_monotonic: float | None = None
        diff_obs_ms: float | None = None
        diff_step_was_continuous_hold = False

        def flush_diff_segment(after_scene: Mapping[str, Any] | None, *, segment_ok: bool = True, detail: str = "continuous_differential_segment") -> None:
            nonlocal diff_segment_actions, diff_segment_axes, diff_segment_before_scene, diff_segment_started_monotonic
            nonlocal diff_segment_receipt_checkpoint, diff_segment_index, atomic_action_count
            nonlocal last_pulse_before_scene, last_pulse_after_scene, last_pulse_started_monotonic, real_input
            if not diff_segment_actions or not diff_segment_before_scene:
                return
            diff_segment_index += 1
            atomic_action_count += 1
            seg_inputs = self.input_driver.receipts_since(diff_segment_receipt_checkpoint)
            seg_after = dict(after_scene or {})
            run_id_str = str(getattr(run_control, "run_id", "") or getattr(plan, "run_id", "") or "")
            dispatch_id = f"{getattr(node, 'id', 'continuous')}:seg:{diff_segment_index}"
            boundary = (
                causal_scene_boundary(
                    diff_segment_before_scene,
                    seg_after,
                    run_id=run_id_str,
                    action_id=dispatch_id,
                    action_started_monotonic=diff_segment_started_monotonic,
                    interrupted=False,
                )
                if seg_after
                else {"admissible": False, "reason": "CAUSAL_AFTER_SCENE_MISSING"}
            )
            after_pos = _read_path(seg_after, "player.position") if seg_after else None
            before_pos = _read_path(diff_segment_before_scene, "player.position")
            moved = bool(after_pos is not None and before_pos is not None and after_pos != before_pos)
            x_moved = bool(
                0 in diff_segment_axes
                and isinstance(before_pos, Mapping)
                and isinstance(after_pos, Mapping)
                and abs(float(after_pos.get("x", 0.0)) - float(before_pos.get("x", 0.0))) >= minimum_progress
            )
            y_moved = bool(
                1 in diff_segment_axes
                and isinstance(before_pos, Mapping)
                and isinstance(after_pos, Mapping)
                and abs(float(after_pos.get("y", 0.0)) - float(before_pos.get("y", 0.0))) >= minimum_progress
            )
            causal_verdict = causal_effect_verdict(
                boundary,
                before_satisfied=False,
                after_satisfied=bool(segment_ok and moved),
                values_observed=bool(after_pos is not None and before_pos is not None),
                effect_contract={"path": "player.position", "operator": "changed", "required_fresh": True},
            )
            seg_real = bool(any(r.get("real_input") is True for r in seg_inputs) or self.input_driver.real_input)
            real_input = bool(real_input or seg_real)
            receipts.append({
                "dispatch_id": dispatch_id,
                "goal_id": str(params.get("active_goal_id", "") or f"goal:{getattr(node, 'id', 'continuous')}"),
                "intent_id": f"intent:{getattr(node, 'id', 'continuous')}:seg:{diff_segment_index}",
                "status": "SUCCEEDED" if (segment_ok and input_clean) else "FAILED",
                "detail": str(detail),
                "real_input": seg_real,
                "payload": {
                    "input_clean": bool(input_clean and self.input_driver.input_clean),
                    "input_receipts": seg_inputs,
                    "semantic_action_result": {
                        "semantic_action": diff_segment_actions[0].value,
                        "semantic_actions": [a.value for a in diff_segment_actions],
                        "before_scene": diff_segment_before_scene,
                        "after_scene": seg_after,
                        "input_ok": bool(segment_ok),
                        "verification_ok": bool(causal_verdict.get("outcome") == "CONFIRMED"),
                        "causal_verification": causal_verdict,
                        "diagnostics": {
                            "hold_mode": "continuous_differential",
                            "segment_index": diff_segment_index,
                            "lease_renewals_total": diff_lease_renewals,
                            "commanded_axes_moved": {"x": x_moved, "y": y_moved},
                        },
                    },
                },
            })
            if seg_after and str(diff_segment_before_scene.get("frame_id", "")) != str(seg_after.get("frame_id", "")):
                last_pulse_before_scene = dict(diff_segment_before_scene)
                last_pulse_after_scene = dict(seg_after)
                last_pulse_started_monotonic = diff_segment_started_monotonic
            diff_segment_actions = ()
            diff_segment_axes = ()
            diff_segment_before_scene = {}
            diff_segment_started_monotonic = 0.0

        def release_diff_hold(reason: str, *, after_scene: Mapping[str, Any] | None = None, segment_ok: bool = True) -> None:
            nonlocal input_clean
            if differential_hold and getattr(self.input_driver, "held_actions", ()):
                if occlusion_hold_started is not None and run_control.hold_interruption():
                    # Stop/Cancel may reject a normal dispatch even for Up.
                    # The established owner cleanup is authoritative here.
                    rel_ok = bool(self.input_driver.release_all(reason))
                else:
                    rel_ok = bool(self.input_driver.release_held_actions(reason))
                input_clean = bool(input_clean and rel_ok)
            if differential_hold and diff_segment_actions:
                flush_diff_segment(after_scene or last_consumed_scene, segment_ok=segment_ok, detail=reason)

        def check_navigation(scene, *, at_ms=None):
            nonlocal navigation_identity, last_navigation_admission, terminal_reason, latched_target, latched_target_at_ms
            if scene.get('coordinate_space') == 'world':
                if not strict_entities or target_mode != 'scene_path':
                    terminal_reason = 'CONTINUOUS_MOVE_TO_WORLD_REQUIRES_ENTITY_EVIDENCE'
                    return False
                try:
                    self.input_driver.profile.movement_axes('world', scene.get('coordinate_reference'))
                except ValueError as exc:
                    terminal_reason = str(exc)
                    return False
            from automation_studio.navigation_scene_evidence import inspect_navigation_scene
            # Input policy accounting may use wall time; SceneState validity is
            # explicitly producer-monotonic. Never mix these clock domains.
            eval_ms = self.monotonic() * 1000.0 if at_ms is None else float(at_ms)
            if latched_target is not None and (eval_ms - latched_target_at_ms) > latch_max_age_ms:
                latched_target = None
                latched_target_at_ms = 0.0
            result = inspect_navigation_scene(scene, now_ms=eval_ms,
                expected_identity=navigation_identity,
                require_scene_context=bool(params.get("require_scene_context", False)),
                require_target_entity=(not uses_action_target),
                allow_target_occlusion=latched_target is not None)
            last_navigation_admission = result
            if result['ok']:
                if engagement and (result["identity"].get("target_track_id") != engagement["track_id"] or any(
                    result["identity"].get(key) != value for key, value in engagement["identity"].items()
                    if key not in {"target_selection_scope", "target_entity_role", "target_entity_selector", "target_selection_rule"}
                )):
                    terminal_reason = "CONTINUOUS_MOVE_TO_ENGAGEMENT_IDENTITY_CHANGED"
                    return False
                if navigation_identity is None:
                    navigation_identity = result['identity']
                if latch_enabled and not result.get('target_latched'):
                    latched_target = None
                    latched_target_at_ms = 0.0
                    if result['coordinate_space'] == 'window_client':
                        player = result['player']['position']
                        point = result['target']['position']
                        target = float(point['x']), float(point['y'])
                        if math.hypot(target[0] - float(player['x']), target[1] - float(player['y'])) <= latch_distance:
                            latched_target = target
                            latched_target_at_ms = eval_ms
                return True
            terminal_reason = result['reason']
            return False

        def bind_navigation_guards(scene, target_hold_guard=None, *, auxiliary_check=None):
            nonlocal terminal_reason
            bind_hold_guard = getattr(self.input_driver, "bind_hold_guard", None)
            bind_issue = getattr(self.input_driver, "bind_scene_issue_guard", None)
            if not callable(bind_issue) or not callable(bind_hold_guard):
                terminal_reason = "NAVIGATION_DRIVER_BOUNDARY_GUARD_REQUIRED"
                return False
            baseline_navigation_scene = dict(scene)
            runtime = getattr(self.input_driver, "supervised_runtime", None)
            peek = getattr(runtime, "latest_scene_state_peek", None)
            if not callable(peek):
                terminal_reason = "NAVIGATION_LATEST_OWNER_STATE_REQUIRED"
                return False

            def latest_navigation(at_ms):
                nonlocal terminal_reason
                latest = _scene_dict(peek())
                if not latest or _is_capture_idle_scene(latest):
                    terminal_reason = "NAVIGATION_LATEST_OWNER_STATE_UNAVAILABLE"
                    last_navigation_admission.update(ok=False, reason=terminal_reason)
                    return False
                if (latest.get('frame_id') != baseline_navigation_scene.get('frame_id')
                        and not _is_newer(baseline_navigation_scene, latest)):
                    terminal_reason = "NAVIGATION_LATEST_OWNER_STATE_REGRESSED"
                    last_navigation_admission.update(ok=False, reason=terminal_reason)
                    return False
                if not check_navigation(latest, at_ms=at_ms):
                    return False
                if auxiliary_check is not None and not auxiliary_check(latest):
                    last_navigation_admission.update(ok=False, reason=terminal_reason)
                    return False
                # Revalidate the existing lease while held as well as at
                # exact issue. No title matching or replacement authority.
                current = runtime._current_bound_window()
                if int(getattr(current, 'hwnd', 0) or 0) != int(navigation_identity['window_hwnd']):
                    terminal_reason = 'NAVIGATION_INPUT_WINDOW_MISMATCH'
                    last_navigation_admission.update(ok=False, reason=terminal_reason)
                    return False
                for name in ('cancel_requested', 'emergency_stop_requested', 'human_takeover_requested'):
                    callback = getattr(runtime, name, None)
                    if callable(callback) and callback():
                        return False
                return True

            def navigation_issue_guard(issue_boundary_monotonic):
                admitted = latest_navigation(issue_boundary_monotonic * 1000)
                return {"admitted": admitted, "ok": admitted,
                        "outcome": "admitted" if admitted else "cancelled_before_issue",
                        "reason": last_navigation_admission['reason'],
                        "frame_id": last_navigation_admission.get('frame_id')}

            def navigation_hold_guard():
                if task_cancellation is not None and task_cancellation.requested:
                    return False
                # Peek is nonblocking, same materialized Observation Owner.
                # A repeated frame can only finish this bounded pulse until
                # expiry; it never counts as a new arrival/progress sample.
                if not latest_navigation(self.monotonic() * 1000):
                    return False
                return bool(target_hold_guard()) if target_hold_guard is not None else True

            bind_issue(navigation_issue_guard)
            bind_hold_guard(navigation_hold_guard, interval_ms=preemption_probe_interval_ms)
            return True

        def clear_atomic_guards():
            clear_hold_guard = getattr(self.input_driver, "bind_hold_guard", None)
            if callable(clear_hold_guard):
                clear_hold_guard(None, interval_ms=0)
            clear_issue_guard = getattr(self.input_driver, "bind_scene_issue_guard", None)
            if callable(clear_issue_guard):
                clear_issue_guard(None)

        def pulse_auxiliary(scene, action, duration_ms, records, *, check_arrival=False, stuck_axis=""):
            nonlocal input_clean, real_input, atomic_action_count, terminal_outcome, terminal_reason

            def eligible(_latest):
                nonlocal terminal_reason
                if self.now_ms() >= started_at + max_duration_ms:
                    terminal_reason = "CONTINUOUS_MOVE_TO_DEADLINE_EXCEEDED"
                    return False
                if last_navigation_admission.get("target_latched"):
                    terminal_reason = "CONTINUOUS_MOVE_TO_AUXILIARY_TARGET_NOT_VISIBLE"
                    return False
                if check_arrival:
                    player = last_navigation_admission["player"]["position"]
                    target = last_navigation_admission["target"]["position"]
                    delta = correction(target["x"] - player["x"], target["y"] - player["y"] if xy else 0.0)
                    if math.hypot(*delta) > (0.0 if uses_box else stop_radius):
                        terminal_reason = "CONTINUOUS_MOVE_TO_ARRIVAL_TARGET_MOVED"
                        return False
                return True

            interrupt = run_control.checkpoint(node_id=node.id, detail="continuous_move_to_auxiliary") if run_control else ""
            if interrupt:
                terminal_outcome = "timeout" if interrupt == "timeout" else "cancelled"
                terminal_reason = f"RUN_CONTROL_{str(interrupt).upper()}"
                return False
            input_clean = bool(input_clean and self.input_driver.input_clean)
            if not input_clean or not eligible(scene) or not check_action_target_final_admission(scene):
                return False
            if not bind_navigation_guards(scene, auxiliary_check=eligible):
                return False
            checkpoint = self.input_driver.receipt_count
            remaining_ms = min(duration_ms, started_at + max_duration_ms - self.now_ms())
            try:
                if remaining_ms <= 0:
                    terminal_outcome = "timeout"
                    terminal_reason = "CONTINUOUS_MOVE_TO_DEADLINE_EXCEEDED"
                    return False
                completed = self.input_driver.pulse_actions(
                    (action,), remaining_ms, press_ms=remaining_ms if check_arrival else 0,
                    action_target=action_target or None,
                )
            finally:
                clear_atomic_guards()
            action_receipts = self.input_driver.receipts_since(checkpoint)
            records.append({"semantic_action": SemanticControlAction.parse(action).value,
                            "target_track_id": navigation_identity["target_track_id"],
                            "stuck_axis": stuck_axis, "ok": completed, "input_receipts": action_receipts})
            input_clean = bool(input_clean and self.input_driver.input_clean)
            real_input = bool(real_input or any(row.get("real_input") for row in action_receipts))
            atomic_action_count += int(completed or any(row.get("real_input") for row in action_receipts))
            if not completed:
                detail = " ".join(str(row.get("dispatch_detail", "")) for row in action_receipts)
                if any(token in detail.upper() for token in ("CANCEL", "TAKEOVER", "EMERGENCY")):
                    terminal_outcome = "cancelled"
                elif terminal_reason == "CONTINUOUS_MOVE_TO_DEADLINE_EXCEEDED":
                    terminal_outcome = "timeout"
                else:
                    terminal_reason = f"CONTINUOUS_MOVE_TO_AUXILIARY_ACTION_FAILED:{detail.strip()}"
            return bool(completed and input_clean)

        def check_action_target_final_admission(
            scene: Mapping[str, Any], *, release_input_on_reject: bool = True, issue_boundary: bool = True
        ) -> bool:
            nonlocal final_admission_check_count, last_final_admission, terminal_outcome, terminal_reason, cancelled_before_issue
            nonlocal hold_preemption_admission_check_count, last_hold_preemption_admission
            if not has_bound_action_target:
                return True
            if issue_boundary:
                final_admission_check_count += 1
            else:
                hold_preemption_admission_check_count += 1
            result = evaluate_output_dispatch_final_admission(
                {"action_target": action_target},
                issue_boundary_monotonic=self.monotonic(),
                latest_scene_state=dict(scene),
                strategy_utility_projector=getattr(
                    getattr(self.input_driver, "supervised_runtime", None),
                    "strategy_utility_projector",
                    None,
                ),
            )
            if issue_boundary:
                last_final_admission = result.to_dict()
            else:
                last_hold_preemption_admission = result.to_dict()
            event_callback(
                {
                    "event_type": (
                        "continuous_action_target_final_admission"
                        if issue_boundary
                        else "continuous_hold_preemption_final_admission"
                    ),
                    "status": "RUNNING",
                    "tick": ticks,
                    "admitted": bool(result.admitted),
                    "outcome": str(result.outcome),
                    "reason": str(result.reason),
                    "target_waypoint_id": str(action_target_metadata.get("target_waypoint_id", "") or ""),
                }
            )
            if result.admitted:
                return True
            if release_input_on_reject:
                self.input_driver.release_all("continuous_move_to_action_target_final_admission_rejected")
            cancelled_before_issue = str(result.outcome) == "cancelled_before_issue"
            terminal_outcome = "cancelled" if cancelled_before_issue else "failure"
            terminal_reason = f"CONTINUOUS_MOVE_TO_ACTION_TARGET_FINAL_ADMISSION:{result.reason}"
            return False

        def publish_signal(kind: str, *, detail: str, payload: Mapping[str, Any] | None = None) -> None:
            nonlocal signal_sequence
            signal_sequence += 1
            event_callback(
                {
                    "event_type": "continuous_controller_signal",
                    "status": "RUNNING",
                    "tick": ticks,
                    "task_signal": {
                        "signal_kind": str(kind),
                        "sequence": signal_sequence,
                        "detail": str(detail),
                        "payload": dict(payload or {}),
                    },
                }
            )

        def end_occlusion_hold():
            nonlocal occlusion_hold_started, occlusion_hold_deadline, occlusion_hold_elapsed_ms
            if occlusion_hold_started is not None:
                occlusion_hold_elapsed_ms += (min(self.monotonic(), occlusion_hold_deadline) - occlusion_hold_started) * 1000.0
                occlusion_hold_started = occlusion_hold_deadline = None

        def reacquire(scene, action_context=None):
            nonlocal ticks, direct_observation_count, terminal_reason, terminal_outcome, input_clean, navigation_identity
            if not reacquire_timeout_ms or navigation_identity is None:
                return {}
            from automation_studio.navigation_scene_evidence import inspect_navigation_reacquisition, inspect_action_identity_reacquisition
            confirmations = []
            identity_decisions = []
            def wait_evidence(value):
                legacy = inspect_navigation_reacquisition(value, now_ms=self.monotonic()*1000,
                    expected_identity=navigation_identity,
                    require_scene_context=bool(params.get('require_scene_context', False)))
                if action_context is None or legacy.get('target_disappeared'):
                    return legacy
                before, receipt = action_context
                decision = inspect_action_identity_reacquisition(before, value, receipt=receipt,
                    control_profile=self.input_driver.profile, expected_identity=navigation_identity,
                    confirmations=confirmations, now_ms=self.monotonic()*1000,
                    require_scene_context=bool(params.get('require_scene_context', False)))
                identity_decisions.append(decision)
                if decision['reason'] == 'NAVIGATION_IDENTITY_CONFIRMATION_PENDING':
                    confirmations.append(value)
                    del confirmations[:-8]
                elif not decision['confirmed']:
                    confirmations.clear()
                if decision['wait_allowed'] or receipt['status'] != 'SUCCEEDED':
                    return decision
                return legacy if legacy['wait_allowed'] else decision
            decision = wait_evidence(scene)
            if not decision['wait_allowed']:
                if action_context is not None or decision.get('target_disappeared'):
                    reacquisition_records.append(dict(initial_frame_id=scene.get('frame_id'),
                        observations=[], outcome='rejected', reason=decision['reason'],
                        target_disappeared=bool(decision.get('target_disappeared')),
                        identity_decisions=identity_decisions))
                terminal_reason = decision['reason']
                return {}
            record = {'initial_frame_id': scene.get('frame_id'), 'observations': [], 'outcome': 'waiting',
                      'identity_decisions': identity_decisions}
            reacquisition_records.append(record)
            if not self.input_driver.release_all('continuous_move_to_reacquire'):
                input_clean = False
                terminal_reason = 'CONTINUOUS_MOVE_TO_REACQUISITION_RELEASE_FAILED'
            elif run_control is None:
                terminal_reason = 'CONTINUOUS_MOVE_TO_REACQUISITION_RUN_CONTROL_REQUIRED'
            else:
                deadline = min(self.now_ms()+reacquire_timeout_ms, started_at+max_duration_ms)
                runtime = getattr(self.input_driver, 'supervised_runtime', None)
                while ticks < max_ticks and self.now_ms() < deadline:
                    interrupt = run_control.checkpoint(node_id=node.id, detail='continuous_move_to_reacquire')
                    if interrupt:
                        terminal_outcome = 'timeout' if interrupt == 'timeout' else 'cancelled' if interrupt == 'cancelled' else 'failure'
                        terminal_reason = 'RUN_CONTROL_' + str(interrupt).upper()
                        break
                    if task_cancellation is not None and task_cancellation.requested:
                        terminal_outcome, terminal_reason = 'cancelled', 'CONTROLLER_TASK_REPLACEMENT_CANCELLED'
                        break
                    interrupted = False
                    for name in ('cancel_requested', 'emergency_stop_requested', 'human_takeover_requested'):
                        callback = getattr(runtime, name, None)
                        if callable(callback) and callback():
                            terminal_outcome = 'cancelled'
                            terminal_reason = 'CONTINUOUS_MOVE_TO_REACQUISITION_INTERRUPTED:' + name
                            interrupted = True
                            break
                    if interrupted:
                        break
                    publish_signal(TASK_SIGNAL_HEARTBEAT, detail='continuous_move_to_reacquiring',
                        payload={'frame_id': scene.get('frame_id'), 'input_clean': self.input_driver.input_clean})
                    interval = min(max(verify_interval_ms, preemption_probe_interval_ms), deadline-self.now_ms())
                    if interval <= 0:
                        terminal_outcome = 'timeout'
                        terminal_reason = 'CONTINUOUS_MOVE_TO_REACQUISITION_TIMEOUT'
                        break
                    if self.replay:
                        self.input_driver.sleep_fn(interval / 1000)
                        interrupt = run_control.checkpoint(node_id=node.id, detail='continuous_move_to_reacquire_wait')
                    else:
                        interrupt = run_control.sleep(interval/1000, node_id=node.id, detail='continuous_move_to_reacquire_wait')
                    if interrupt:
                        terminal_outcome = 'timeout' if interrupt == 'timeout' else 'cancelled' if interrupt == 'cancelled' else 'failure'
                        terminal_reason = 'RUN_CONTROL_' + str(interrupt).upper()
                        break
                    if self.now_ms() >= deadline:
                        terminal_outcome = 'timeout'
                        terminal_reason = 'CONTINUOUS_MOVE_TO_REACQUISITION_TIMEOUT'
                        break
                    candidate = self._observe(phase='continuous_controller_reacquire', node=node, tick=ticks)
                    direct_observation_count += 1
                    ticks += 1
                    record['observations'].append({'frame_id': candidate.get('frame_id')})
                    interrupt = run_control.checkpoint(node_id=node.id, detail='continuous_move_to_reacquire_observed')
                    if interrupt:
                        terminal_outcome = 'timeout' if interrupt == 'timeout' else 'cancelled' if interrupt == 'cancelled' else 'failure'
                        terminal_reason = 'RUN_CONTROL_' + str(interrupt).upper()
                        break
                    if self.now_ms() >= deadline:
                        terminal_outcome = 'timeout'
                        terminal_reason = 'CONTINUOUS_MOVE_TO_REACQUISITION_TIMEOUT'
                        break
                    if _is_capture_idle_scene(candidate):
                        continue
                    if not _is_newer(scene, candidate):
                        terminal_reason = 'CONTINUOUS_MOVE_TO_SCENE_NOT_NEWER'
                        break
                    if check_navigation(candidate):
                        record.update(outcome='recovered', frame_id=candidate.get('frame_id'))
                        return candidate
                    decision = wait_evidence(candidate)
                    if decision.get('confirmed'):
                        # Consume the Navigation Owner's exact, auditable proof.
                        # Observation tracks and receipts are never rewritten.
                        navigation_identity = decision['identity']
                        if check_navigation(candidate):
                            record.update(outcome='recovered', frame_id=candidate.get('frame_id'),
                                          identity_migration=decision)
                            return candidate
                    if not decision['wait_allowed']:
                        terminal_reason = decision['reason']
                        if decision.get('target_disappeared'):
                            record['target_disappeared'] = True
                        break
                    scene = candidate
                else:
                    terminal_reason = ('CONTINUOUS_MOVE_TO_TICK_BUDGET_EXHAUSTED' if ticks >= max_ticks
                                       else 'CONTINUOUS_MOVE_TO_REACQUISITION_TIMEOUT')
                    if ticks < max_ticks:
                        terminal_outcome = 'timeout'
            record.update(outcome='failed', reason=terminal_reason)
            if terminal_reason == 'CONTINUOUS_MOVE_TO_REACQUISITION_TIMEOUT' and self.now_ms() >= started_at+max_duration_ms:
                terminal_reason = 'CONTINUOUS_MOVE_TO_DEADLINE_EXCEEDED'
                record['reason'] = terminal_reason
            return {}

        try:
            while ticks < max_ticks:
                if differential_hold and getattr(self.input_driver, "hold_lease_expired", False):
                    release_diff_hold("continuous_differential_lease_expired", segment_ok=False)
                if task_cancellation is not None and task_cancellation.requested:
                    release_diff_hold("CONTROLLER_TASK_REPLACEMENT_CANCELLED", segment_ok=False)
                    terminal_outcome = "cancelled"
                    terminal_reason = "CONTROLLER_TASK_REPLACEMENT_CANCELLED"
                    break
                interrupt = (
                    run_control.checkpoint(
                        node_id=str(getattr(node, "id", "") or ""),
                        detail="continuous_move_to_observe_checkpoint",
                    )
                    if run_control is not None
                    else ""
                )
                if interrupt:
                    release_diff_hold(f"RUN_CONTROL_{str(interrupt).upper()}", segment_ok=False)
                    terminal_outcome = "cancelled" if interrupt != "stopped" else "failure"
                    terminal_reason = f"RUN_CONTROL_{str(interrupt).upper()}"
                    break
                if self.now_ms() - started_at > max_duration_ms:
                    release_diff_hold("CONTINUOUS_MOVE_TO_DEADLINE_EXCEEDED", segment_ok=False)
                    terminal_outcome = "timeout"
                    terminal_reason = "CONTINUOUS_MOVE_TO_DEADLINE_EXCEEDED"
                    break

                if cached_post_action_scene:
                    scene = cached_post_action_scene
                    cached_post_action_scene = {}
                    reused_post_action_scene_count += 1
                else:
                    obs_started_mono = self.monotonic()
                    scene = self._observe(phase="continuous_controller_tick", node=node, tick=ticks)
                    if differential_hold:
                        obs_elapsed_ms = max(1.0, (self.monotonic() - obs_started_mono) * 1000.0)
                        diff_obs_ms = obs_elapsed_ms if diff_obs_ms is None else (0.5 * obs_elapsed_ms + 0.5 * diff_obs_ms)
                        if getattr(self.input_driver, "consume_lease_expired_notice", lambda: False)():
                            flush_diff_segment(scene, segment_ok=False, detail="continuous_differential_lease_expired")
                            diff_step_was_continuous_hold = False
                    direct_observation_count += 1
                if not _scene_is_fresh(scene):
                    release_diff_hold("CONTINUOUS_MOVE_TO_SCENE_STALE_OR_UNKNOWN", after_scene=scene, segment_ok=False)
                    terminal_reason = "CONTINUOUS_MOVE_TO_SCENE_STALE_OR_UNKNOWN"
                    break
                if _is_capture_idle_scene(scene):
                    # A WGC content-driven source may legitimately report that no
                    # newer frame exists.  UnifiedPerception deliberately projects
                    # such an idle cycle without dynamic entities so stale evidence
                    # is never reused as fresh truth.  That absence is therefore
                    # not authority that the controlled player disappeared.  Keep
                    # input released and wait for the next real observation under
                    # the existing task duration/run-control bounds.
                    transient_capture_idle_observation_count += 1
                    release_diff_hold("continuous_move_to_capture_idle")
                    self.input_driver.release_all("continuous_move_to_capture_idle")
                    publish_signal(
                        TASK_SIGNAL_HEARTBEAT,
                        detail="continuous_move_to_capture_idle_wait",
                        payload={
                            "capture_idle_count": transient_capture_idle_observation_count,
                            "capture_idle_reason": str(
                                dict(scene.get("perception", {}) or {}).get("capture_idle_reason", "") or ""
                            ),
                        },
                    )
                    event_callback(
                        {
                            "event_type": "continuous_capture_idle",
                            "status": "RUNNING",
                            "tick": ticks,
                            "capture_idle_count": transient_capture_idle_observation_count,
                        }
                    )
                    continue
                admitted = not (strict_entities or scene.get('coordinate_space') == 'world') or check_navigation(scene)
                occlusion_frames = 0
                if (occlusion_hold_ms and not admitted and navigation_identity is not None
                        and terminal_reason in {'NAVIGATION_PLAYER_MISSING', 'NAVIGATION_PLAYER_NOT_CURRENT_TRACK'}
                        and self.input_driver.held_actions and _is_newer(last_consumed_scene, scene)):
                    from automation_studio.navigation_scene_evidence import inspect_navigation_scene

                    occlusion = inspect_navigation_scene(scene, now_ms=self.monotonic() * 1000.0,
                        expected_identity=navigation_identity, inspect_player_occlusion=True,
                        require_scene_context=bool(params.get('require_scene_context', False)))
                    occlusion_frames = occlusion.get('occluded_player_frames', 0)
                if occlusion_frames or occlusion_hold_started is not None:
                    runtime = self.input_driver.supervised_runtime
                    interrupted = run_control.hold_interruption()
                    if interrupted and interrupted != "paused":
                        terminal_outcome = {"cancelled": "cancelled", "timeout": "timeout"}.get(interrupted, "failure")
                        terminal_reason = f"RUN_CONTROL_{interrupted.upper()}"
                        break
                    if task_cancellation is not None and task_cancellation.requested:
                        terminal_outcome, terminal_reason = "cancelled", "CONTROLLER_TASK_REPLACEMENT_CANCELLED"
                        break
                    terminal_block = runtime._supervision_reason(check_action_budget=False)
                    if terminal_block:
                        terminal_reason = terminal_block
                        input_clean = bool(self.input_driver.release_all(terminal_reason) and input_clean)
                        break
                    window = runtime._current_bound_window()
                    hwnd = navigation_identity['window_hwnd']
                    foreground = runtime.input_window_service.foreground_window() if runtime.requires_foreground else window
                    if getattr(window, 'hwnd', None) != hwnd or getattr(foreground, 'hwnd', None) != hwnd:
                        terminal_reason = "CONTINUOUS_MOVE_TO_OCCLUSION_WINDOW_NOT_ADMITTED"
                        break
                    if not interrupted and 0 < occlusion_frames <= occlusion_max_frames:
                        if not check_action_target_final_admission(scene, issue_boundary=False,
                                                                  release_input_on_reject=False):
                            break
                        now_mono = self.monotonic()
                        deadline = occlusion_hold_deadline if occlusion_hold_started is not None else now_mono + min(
                            occlusion_hold_ms, started_at + max_duration_ms - self.now_ms(),
                            runtime.deadline_ms - runtime.now_ms(),
                        ) / 1000.0
                        retained_until = self.input_driver.limit_held_actions_lease(deadline)
                        if retained_until is not None:
                            if occlusion_hold_started is None:
                                occlusion_hold_started = now_mono
                            occlusion_hold_deadline = retained_until
                            occlusion_hold_frames += 1
                            last_consumed_scene = scene
                            diff_step_was_continuous_hold = False
                            arrival_confirmations = 0
                            ticks += 1
                            continue
                    if admitted and interrupted == "paused":
                        release_diff_hold("CONTINUOUS_MOVE_TO_OCCLUSION_PAUSED", segment_ok=False)
                        end_occlusion_hold()
                        continue
                end_occlusion_hold()
                if not admitted:
                    release_diff_hold(terminal_reason, after_scene=scene, segment_ok=True)
                    if last_navigation_admission.get('latched_target_transition'):
                        break
                    scene = reacquire(scene)
                    if not scene:
                        break
                    arrival_confirmations = 0
                    now_reacq_ms = self.now_ms()
                    diff_progress_window_started_ms = now_reacq_ms
                    diff_axis_window_started_ms = [now_reacq_ms, now_reacq_ms]
                    diff_prev_player = None
                    diff_prev_obs_monotonic = None
                if last_consumed_scene and not _is_newer(last_consumed_scene, scene):
                    release_diff_hold("CONTINUOUS_MOVE_TO_SCENE_NOT_NEWER", after_scene=scene, segment_ok=False)
                    terminal_reason = "CONTINUOUS_MOVE_TO_SCENE_NOT_NEWER"
                    break
                last_consumed_scene = scene
                using_latched_target = bool(last_navigation_admission.get('target_latched'))
                player_x = self._number(scene, player_path)
                if has_bound_action_target:
                    scene_coordinate_space = str(scene.get("coordinate_space", "") or "").strip()
                    if scene_coordinate_space != action_target_coordinate_space:
                        terminal_reason = "CONTINUOUS_MOVE_TO_ACTION_TARGET_COORDINATE_SPACE_MISMATCH"
                        break
                if uses_action_target:
                    target_x, target_y = action_target_x, action_target_y if xy else None
                elif using_latched_target:
                    target_x, target_y = latched_target
                else:
                    target_x = self._number(scene, target_path)
                    target_y = self._number(scene, target_y_path) if xy else None
                if player_x is None:
                    terminal_reason = "CONTINUOUS_MOVE_TO_PLAYER_MISSING"
                    break
                if target_x is None:
                    terminal_reason = "CONTINUOUS_MOVE_TO_TARGET_MISSING"
                    break
                player_y = self._number(scene, player_y_path) if xy else None
                if xy and (player_y is None or target_y is None or not all(math.isfinite(v) for v in (player_x, player_y, target_x, target_y))):
                    terminal_reason = "CONTINUOUS_MOVE_TO_XY_POSITION_INVALID"
                    break
                target_dx = target_x - player_x
                dx, dy = correction(target_dx, target_y - player_y if xy else 0.0)
                distance = math.hypot(dx, dy) if xy else abs(dx)
                final_distance = distance
                min_distance_reached = distance if min_distance_reached is None else min(min_distance_reached, distance)
                if start_distance is None:
                    start_distance = distance
                publish_signal(
                    TASK_SIGNAL_HEARTBEAT,
                    detail="continuous_move_to_fresh_observation",
                    payload={
                        "frame_id": scene.get("frame_id"),
                        "player_x": player_x,
                        "player_y": player_y,
                        "target_x": target_x,
                        "target_y": target_y,
                        "distance": distance,
                    },
                )
                event_callback(
                    {
                        "event_type": "continuous_observation",
                        "status": "RUNNING",
                        "tick": ticks,
                        "frame_id": scene.get("frame_id"),
                        "player_x": player_x,
                        "player_y": player_y,
                        "target_x": target_x,
                        "target_y": target_y,
                        "distance": distance,
                    }
                )

                if distance <= (0.0 if uses_box else stop_radius):
                    arrival_confirmations += 1
                    release_diff_hold("continuous_move_to_arrival_confirmation", after_scene=scene, segment_ok=True)
                    arrival_release_ok = self.input_driver.release_all("continuous_move_to_arrival_confirmation")
                    publish_signal(
                        TASK_SIGNAL_PROGRESS,
                        detail="continuous_move_to_arrival_confirmation",
                        payload={
                            "distance": distance,
                            "confirmation": arrival_confirmations,
                            "required": arrival_required,
                        },
                    )
                    if arrival_confirmations >= arrival_required:
                        if arrival_action:
                            input_clean = bool(input_clean and arrival_release_ok)
                            if not input_clean:
                                break
                        if params.get("face_target_on_arrival") and target_dx:
                            direction = 1 if target_dx > 0 else -1
                            if direction not in {faced_direction, (scene.get("player") or {}).get("facing_x")}:
                                if not check_action_target_final_admission(scene) or (strict_entities and not bind_navigation_guards(scene)):
                                    break
                                horizontal = self.input_driver.profile.movement_axes(
                                    "world", scene.get("coordinate_reference")
                                )[:2] if scene.get("coordinate_space") == "world" else (
                                    SemanticControlAction.MOVE_RIGHT, SemanticControlAction.MOVE_LEFT,
                                )
                                checkpoint = self.input_driver.receipt_count
                                try:
                                    faced = self.input_driver.pulse_actions(
                                        (horizontal[0 if direction > 0 else 1],), FACING_TAP_MS,
                                        enforce_hold_deadline_before_issue=False,
                                    )
                                finally:
                                    if strict_entities:
                                        clear_atomic_guards()
                                facing_receipts.extend(self.input_driver.receipts_since(checkpoint))
                                if not faced:
                                    terminal_reason = "CONTINUOUS_MOVE_TO_ARRIVAL_FACING_NOT_COMPLETED"
                                    break
                                faced_direction = direction
                                arrival_confirmations = 0
                                continue
                        if concurrent_action and not concurrent_action_attempted:
                            terminal_reason = 'CONTINUOUS_MOVE_TO_ARRIVED_WITHOUT_CONCURRENT_ACTION'
                            break
                        if arrival_action:
                            from automation_studio.navigation_scene_evidence import navigation_arrival_target_disappeared

                            arrival_action_completed = False
                            for _ in range(params.get("on_arrival_max_presses", 1)):
                                if not pulse_auxiliary(scene, arrival_action, arrival_press_ms, arrival_action_records,
                                                       check_arrival=True):
                                    break
                                after = self._observe(phase="after_action", node=node, tick=ticks)
                                direct_observation_count += 1
                                if not _is_newer(scene, after):
                                    terminal_reason = "CONTINUOUS_MOVE_TO_ARRIVAL_OBSERVATION_NOT_NEWER"
                                    break
                                last_consumed_scene = after
                                if navigation_arrival_target_disappeared(
                                    scene, after, now_ms=self.monotonic() * 1000,
                                    expected_identity=navigation_identity,
                                    require_scene_context=bool(params.get("require_scene_context")),
                                ):
                                    arrival_target_disappeared = True
                                    break
                                if not check_navigation(after):
                                    break
                                scene = after
                            else:
                                # The authored actions completed; the observed target is still present.
                                arrival_action_completed = True
                            if not arrival_target_disappeared and not arrival_action_completed:
                                break
                        ok = True
                        terminal_outcome = "success"
                        terminal_reason = "continuous_move_to_arrived"
                        break
                    if differential_hold:
                        ticks += 1
                    continue
                arrival_confirmations = 0

                xpos, xneg, ypos, yneg = (
                    self.input_driver.profile.movement_axes('world', scene.get('coordinate_reference'))
                    if scene.get('coordinate_space') == 'world' else
                    (SemanticControlAction.MOVE_RIGHT, SemanticControlAction.MOVE_LEFT,
                     SemanticControlAction.MOVE_DOWN, SemanticControlAction.MOVE_UP))
                action_axes = {xpos: 0, xneg: 0, ypos: 1, yneg: 1}
                actions = []
                if not xy or abs(dx) > (0.0 if uses_box else axis_deadzone):
                    actions.append(xpos if dx > 0 else xneg)
                if xy and abs(dy) > (0.0 if uses_box else axis_deadzone):
                    actions.append(ypos if dy > 0 else yneg)
                effective_pulse_ms = pulse_ms
                if xy and observed_speed is not None and observed_speed > 0:
                    # A box is reached at its rim, so the remaining error can be
                    # smaller than one observation/issue cycle. Keep an opted-in
                    # correction within the authored pulse, with one probe interval
                    # available for meaningful motion near the rim.
                    minimum_pulse = min(pulse_ms, preemption_probe_interval_ms) if uses_box else 1
                    effective_pulse_ms = min(pulse_ms, max(minimum_pulse, int(distance / observed_speed * .65)))
                    axis_limits = {}
                    for action in actions:
                        axis = action_axes[action]
                        error, speed = (dx, dy)[axis], observed_axis_speeds[axis]
                        axis_limits[action] = effective_pulse_ms
                        if speed is not None and speed > 0:
                            axis_limits[action] = min(effective_pulse_ms, max(minimum_pulse, int(abs(error)/speed*.65)))
                    # A small-axis correction must not squeeze the entire
                    # sequential key group into a short dispatch window. Advance
                    # the axis with the larger admissible window alone, then
                    # reobserve. Never extend a hold or renew its deadline.
                    if len(actions) > 1 and min(axis_limits.values()) < pulse_ms:
                        actions = [max(actions, key=axis_limits.get)]
                    effective_pulse_ms = min(axis_limits[action] for action in actions)
                # This driver dispatches a movement group's physical keys through
                # separate authorized key_down requests (never an OS-atomic group).
                # A real 70ms pulse cannot guarantee the second request reaches
                # its final issue gate before the shared deadline; one live run
                # recorded a 93ms second dispatch. Use one axis per observed
                # correction rather than silently extending the physical hold.
                # Both axes remain available on successive fresh observations.
                if not differential_hold and xy and len(actions) > 1:
                    x_speed = observed_axis_speeds[0] or observed_speed or 1.0
                    y_speed = observed_axis_speeds[1] or observed_speed or 1.0
                    axis_index = 0 if abs(dx) / x_speed >= abs(dy) / y_speed else 1
                    actions = [actions[axis_index]]
                semantic = actions[0]
                axis_directions = {
                    ("x" if action_axes[action] == 0 else "y"): action
                    for action in actions
                }
                # Entering/leaving an axis deadzone changes the key combination,
                # not its direction. Remember the last active sign per axis so
                # right -> inactive -> left still consumes the reversal budget.
                if any(axis in previous_axis_directions and action != previous_axis_directions[axis]
                       for axis, action in axis_directions.items()):
                    direction_changes += 1
                    if direction_changes > max_direction_changes:
                        release_diff_hold("CONTINUOUS_MOVE_TO_DIRECTION_OSCILLATION_LIMIT", after_scene=scene, segment_ok=False)
                        terminal_reason = "CONTINUOUS_MOVE_TO_DIRECTION_OSCILLATION_LIMIT"
                        break
                previous_axis_directions.update(axis_directions)

                if differential_hold:
                    obs_mono = _scene_captured_at_monotonic(scene) or self.monotonic()
                    cur_player = (float(player_x), float(player_y) if xy and player_y is not None else 0.0)
                    if (
                        diff_step_was_continuous_hold
                        and diff_prev_player is not None
                        and diff_prev_obs_monotonic is not None
                        and diff_segment_actions
                    ):
                        dt_obs_ms = (obs_mono - diff_prev_obs_monotonic) * 1000.0
                        if dt_obs_ms >= 5.0:
                            disp = math.hypot(cur_player[0] - diff_prev_player[0], cur_player[1] - diff_prev_player[1])
                            if disp >= 2.0:
                                inst_speed = disp / dt_obs_ms
                                observed_speed = inst_speed if observed_speed is None else (0.6 * inst_speed + 0.4 * observed_speed)
                    diff_prev_player = cur_player
                    diff_prev_obs_monotonic = obs_mono

                    now_progress_ms = self.now_ms()
                    step_stuck = False
                    active_axes = {action_axes[a] for a in actions}
                    cur_errs = (abs(dx), abs(dy) if xy else 0.0)
                    cur_signs = (
                        1 if dx > 0 else (-1 if dx < 0 else 0),
                        (1 if dy > 0 else (-1 if dy < 0 else 0)) if xy else 0,
                    )
                    for axis_i in ((0, 1) if xy else (0,)):
                        if (
                            axis_i not in active_axes
                            or cur_signs[axis_i] == 0
                            or (diff_axis_sign[axis_i] != 0 and cur_signs[axis_i] != diff_axis_sign[axis_i])
                            or diff_axis_best_err[axis_i] is None
                        ):
                            diff_axis_sign[axis_i] = cur_signs[axis_i] if axis_i in active_axes else 0
                            diff_axis_best_err[axis_i] = cur_errs[axis_i] if axis_i in active_axes else None
                            diff_axis_best_pos[axis_i] = cur_player[axis_i] if axis_i in active_axes else None
                            diff_axis_window_started_ms[axis_i] = now_progress_ms
                            diff_axis_stuck_ticks[axis_i] = 0
                        else:
                            err_improved = (diff_axis_best_err[axis_i] - cur_errs[axis_i]) >= minimum_progress
                            pos_advanced = (
                                diff_axis_best_pos[axis_i] is not None
                                and ((cur_player[axis_i] - diff_axis_best_pos[axis_i]) * diff_axis_sign[axis_i]) >= minimum_progress
                            )
                            if err_improved or pos_advanced:
                                if err_improved:
                                    diff_axis_best_err[axis_i] = cur_errs[axis_i]
                                if pos_advanced:
                                    diff_axis_best_pos[axis_i] = cur_player[axis_i]
                                diff_axis_stuck_ticks[axis_i] = 0
                                diff_axis_window_started_ms[axis_i] = now_progress_ms
                            elif now_progress_ms - diff_axis_window_started_ms[axis_i] >= max(pulse_ms, 100):
                                diff_axis_stuck_ticks[axis_i] += 1
                                step_stuck = True
                                diff_axis_window_started_ms[axis_i] = now_progress_ms

                    if diff_progress_best_distance is None:
                        diff_progress_best_distance = distance
                        diff_progress_window_started_ms = now_progress_ms
                    elif diff_progress_best_distance - distance >= minimum_progress:
                        stuck_ticks = 0
                        diff_progress_best_distance = distance
                        diff_progress_window_started_ms = now_progress_ms
                    elif now_progress_ms - diff_progress_window_started_ms >= max(pulse_ms, 100):
                        stuck_ticks += 1
                        step_stuck = True
                        diff_progress_window_started_ms = now_progress_ms

                    if step_stuck:
                        stuck_ticks_total += 1
                    if max(diff_axis_stuck_ticks) >= stuck_tick_limit or stuck_ticks >= stuck_tick_limit:
                        diff_stuck_axis = (
                            "y"
                            if diff_axis_stuck_ticks[1] >= stuck_tick_limit
                            else ("x" if diff_axis_stuck_ticks[0] >= stuck_tick_limit else "")
                        )
                        release_diff_hold("CONTINUOUS_MOVE_TO_STUCK_WITHOUT_PROGRESS", after_scene=scene, segment_ok=False)
                        terminal_reason = "CONTINUOUS_MOVE_TO_STUCK_WITHOUT_PROGRESS"
                        if diff_stuck_axis and len(unstick_records) < unstick_limit:
                            positive, negative = (ypos, yneg) if diff_stuck_axis == "x" else (xpos, xneg)
                            delta = target_y - player_y if diff_stuck_axis == "x" else target_dx
                            previous = next((record["semantic_action"] for record in reversed(unstick_records)
                                             if record["stuck_axis"] == diff_stuck_axis), None)
                            direction = (negative if previous == positive.value else positive) if previous else (
                                positive if delta >= 0 else negative)
                            if not pulse_auxiliary(scene, direction, unstick_pulse_ms, unstick_records,
                                                   stuck_axis=diff_stuck_axis):
                                break
                            reset_at = self.now_ms()
                            stuck_ticks = 0
                            diff_progress_best_distance = None
                            diff_progress_window_started_ms = reset_at
                            diff_axis_best_err = [None, None]
                            diff_axis_stuck_ticks = [0, 0]
                            diff_axis_window_started_ms = [reset_at, reset_at]
                            diff_prev_player = diff_prev_obs_monotonic = None
                            diff_step_was_continuous_hold = False
                            continue
                        break

                    actions_tuple = tuple(actions)
                    if strict_entities and not bind_navigation_guards(scene):
                        release_diff_hold(terminal_reason, after_scene=scene, segment_ok=False)
                        break
                    if actions_tuple != diff_segment_actions:
                        if diff_segment_actions:
                            flush_diff_segment(scene, segment_ok=True, detail="continuous_differential_direction_change")
                        diff_segment_receipt_checkpoint = self.input_driver.receipt_count
                        diff_segment_before_scene = dict(scene)
                        diff_segment_started_monotonic = self.monotonic()
                        diff_segment_actions = actions_tuple
                        diff_segment_axes = tuple(action_axes[a] for a in actions_tuple)
                    else:
                        diff_lease_renewals += 1
                    try:
                        synced = self.input_driver.sync_held_actions(actions_tuple, lease_ms=hold_lease_ms)
                    finally:
                        clear_atomic_guards()
                    diff_step_decisions += 1
                    real_input = bool(real_input or self.input_driver.real_input)
                    if not synced:
                        release_diff_hold("continuous_differential_sync_failed", after_scene=scene, segment_ok=False)
                        latest_rec = getattr(self.input_driver, "latest_receipt", {}) or {}
                        driver_detail = str(latest_rec.get("dispatch_detail") or latest_rec.get("reason") or "CONTINUOUS_DIFFERENTIAL_SYNC_FAILED")
                        if any(tok in driver_detail.upper() for tok in ("CANCEL", "USER_TAKEOVER", "EMERGENCY")):
                            terminal_outcome = "cancelled"
                        terminal_reason = f"CONTINUOUS_MOVE_TO_ATOMIC_ACTION_FAILED:{driver_detail}"
                        break
                    event_callback(
                        {
                            "event_type": "continuous_semantic_action",
                            "status": "RUNNING",
                            "tick": ticks,
                            "semantic_action": semantic.value,
                            "semantic_actions": [a.value for a in actions_tuple],
                            "hold_mode": hold_mode,
                        }
                    )
                    step_wait_s = min(max(1, preemption_probe_interval_ms), 16) / 1000.0
                    # Kinematic braking: if holding an axis across the next observation
                    # latency would overshoot past its deadzone/stop radius, hold only for
                    # the exact remaining approach time and release that axis before _observe().
                    braking_axes: list[tuple[SemanticControlAction, float]] = []
                    if observed_speed is not None and observed_speed > 0.0:
                        axis_scale = 0.70710678 if len(actions_tuple) > 1 else 1.0
                        axis_v = observed_speed * axis_scale
                        next_cycle_ms = (diff_obs_ms or 35.0) + step_wait_s * 1000.0
                        for act in actions_tuple:
                            err_px = abs(dx) if action_axes[act] == 0 else abs(dy)
                            margin_px = axis_deadzone if len(actions_tuple) > 1 else (0.0 if uses_box else stop_radius * 0.5)
                            if axis_v * next_cycle_ms > err_px + margin_px:
                                brake_ms = max(4.0, min(float(hold_lease_ms) * 0.8, (err_px / axis_v) * 0.75))
                                braking_axes.append((act, brake_ms))
                    if braking_axes:
                        min_brake_s = min(ms for _, ms in braking_axes) / 1000.0
                        if self.replay:
                            self.input_driver.sleep_fn(min_brake_s)
                        elif task_cancellation is not None:
                            if task_cancellation.wait(min_brake_s):
                                release_diff_hold("CONTROLLER_TASK_REPLACEMENT_CANCELLED", segment_ok=False)
                                terminal_outcome = "cancelled"
                                terminal_reason = "CONTROLLER_TASK_REPLACEMENT_CANCELLED"
                                break
                        elif run_control is not None:
                            interrupt = run_control.sleep(min_brake_s, node_id=str(getattr(node, "id", "") or ""), detail="continuous_differential_brake")
                            if interrupt:
                                release_diff_hold(f"RUN_CONTROL_{str(interrupt).upper()}", segment_ok=False)
                                terminal_outcome = "cancelled" if interrupt != "stopped" else "failure"
                                terminal_reason = f"RUN_CONTROL_{str(interrupt).upper()}"
                                break
                        else:
                            time.sleep(min_brake_s)
                        release_set = {act for act, ms in braking_axes if ms <= (min_brake_s * 1000.0 + 12.0)}
                        remaining_actions = tuple(act for act in actions_tuple if act not in release_set)
                        if remaining_actions:
                            if strict_entities and not bind_navigation_guards(scene):
                                release_diff_hold(terminal_reason, after_scene=scene, segment_ok=False)
                                break
                            flush_diff_segment(scene, segment_ok=True, detail="continuous_differential_axis_brake")
                            diff_segment_receipt_checkpoint = self.input_driver.receipt_count
                            diff_segment_before_scene = dict(scene)
                            diff_segment_started_monotonic = self.monotonic()
                            diff_segment_actions = remaining_actions
                            diff_segment_axes = tuple(action_axes[a] for a in remaining_actions)
                            try:
                                synced_rem = self.input_driver.sync_held_actions(remaining_actions, lease_ms=hold_lease_ms)
                            finally:
                                clear_atomic_guards()
                            if not synced_rem:
                                release_diff_hold("continuous_differential_brake_sync_failed", after_scene=scene, segment_ok=False)
                                latest_rec = getattr(self.input_driver, "latest_receipt", {}) or {}
                                driver_detail = str(latest_rec.get("dispatch_detail") or latest_rec.get("reason") or "CONTINUOUS_DIFFERENTIAL_SYNC_FAILED")
                                if any(tok in driver_detail.upper() for tok in ("CANCEL", "USER_TAKEOVER", "EMERGENCY")):
                                    terminal_outcome = "cancelled"
                                terminal_reason = f"CONTINUOUS_MOVE_TO_ATOMIC_ACTION_FAILED:{driver_detail}"
                                break
                        else:
                            release_diff_hold("continuous_differential_braking", after_scene=scene, segment_ok=True)
                        diff_step_was_continuous_hold = False
                        ticks += 1
                        continue
                    diff_step_was_continuous_hold = True
                    if self.replay:
                        self.input_driver.sleep_fn(step_wait_s)
                    elif task_cancellation is not None:
                        if task_cancellation.wait(step_wait_s):
                            release_diff_hold("CONTROLLER_TASK_REPLACEMENT_CANCELLED", segment_ok=False)
                            terminal_outcome = "cancelled"
                            terminal_reason = "CONTROLLER_TASK_REPLACEMENT_CANCELLED"
                            break
                    elif run_control is not None:
                        interrupt = run_control.sleep(step_wait_s, node_id=str(getattr(node, "id", "") or ""), detail="continuous_differential_step")
                        if interrupt:
                            release_diff_hold(f"RUN_CONTROL_{str(interrupt).upper()}", segment_ok=False)
                            terminal_outcome = "cancelled" if interrupt != "stopped" else "failure"
                            terminal_reason = f"RUN_CONTROL_{str(interrupt).upper()}"
                            break
                    else:
                        time.sleep(step_wait_s)
                    ticks += 1
                    continue
                verification_operator = "gt_before" if dx > 0 else "lt_before"
                scene_coordinate_space = str(scene.get("coordinate_space", "") or "").strip()
                player_verification_spec: dict[str, Any] = {
                    "path": "player.position" if xy else player_path,
                    "operator": "changed" if xy else verification_operator,
                    "required_fresh": True,
                }
                verification_spec = dict(player_verification_spec)
                alternate_verifications: list[dict[str, Any]] = []
                if not using_latched_target and scene_coordinate_space in PIXEL_POSITION_SPACES and target_mode == "scene_path":
                    nav_rel = verification_observation(scene, {"path": "navigation.relative_vector"})
                    if nav_rel.path_present and isinstance(nav_rel.value, Mapping):
                        if xy:
                            verification_spec = {
                                "path": "navigation.relative_vector",
                                "operator": "changed",
                                "required_fresh": True,
                            }
                            alternate_verifications = [player_verification_spec]
                        elif player_path == "player.position.x" and "x" in nav_rel.value:
                            verification_spec = {
                                "path": "navigation.delta_x",
                                "operator": "lt_before" if dx > 0 else "gt_before",
                                "required_fresh": True,
                            }
                            alternate_verifications = [player_verification_spec]
                envelope = {
                    "dispatch_id": f"{getattr(node, 'id', 'continuous')}:{ticks + 1}",
                    "goal_id": str(params.get("active_goal_id", "") or f"goal:{getattr(node, 'id', 'continuous')}"),
                    "intent_id": f"intent:{getattr(node, 'id', 'continuous')}:{ticks + 1}",
                    "binding_id": f"binding:{getattr(node, 'id', 'continuous')}",
                    "executor_ref": "executor.semantic_action",
                    "executor_kind": "atomic_executor",
                    "task_type": "action",
                    "intent_kind": semantic.value,
                    "payload": {
                        "semantic_action": semantic.value,
                        "press_ms": effective_pulse_ms,
                        **({"semantic_actions": [a.value for a in actions]} if xy else {}),
                        "_controller_pre_observed_scene": scene,
                        "verification": verification_spec,
                        **({"alternate_verifications": alternate_verifications} if alternate_verifications else {}),
                        "max_verify_attempts": verify_attempts,
                        "verify_interval_ms": verify_interval_ms,
                    },
                }
                if concurrent_action and not concurrent_action_attempted and atomic_action_count >= concurrent_action['after_move_pulses']:
                    envelope['payload']['concurrent_action'] = concurrent_action
                    concurrent_action_attempted = True
                if not check_action_target_final_admission(scene):
                    break

                bind_hold_guard = getattr(self.input_driver, "bind_hold_guard", None)
                target_hold_guard = None
                if callable(bind_hold_guard) and has_bound_action_target:
                    baseline_scene = dict(scene)

                    def _hold_guard() -> bool:
                        nonlocal direct_observation_count, hold_preemption_probe_count
                        nonlocal hold_preemption_new_scene_count, hold_preemption_rejection_count
                        nonlocal hold_preemption_prefetch_attempt_count, hold_preemption_prefetch_success_count
                        nonlocal hold_preemption_capture_idle_count
                        nonlocal last_hold_preemption_scene
                        hold_preemption_probe_count += 1
                        if task_cancellation is not None and task_cancellation.requested:
                            return False
                        runtime = getattr(self.input_driver, "supervised_runtime", None)
                        peek = getattr(runtime, "latest_scene_state_peek", None)
                        if not callable(peek):
                            return False
                        probe_scene = _scene_dict(peek())
                        if not _scene_is_fresh(probe_scene):
                            # Continuing a held input while freshness is unknown is
                            # unsafe. Returning False causes the existing input
                            # driver hold guard to release/fail closed.
                            return False
                        if _is_capture_idle_scene(probe_scene):
                            # No-new-frame is not contradictory evidence and must
                            # not synthesize a priority rejection from an entity-free
                            # idle SceneState.  Keep the current bounded hold until a
                            # real newer observation or task cancellation arrives.
                            hold_preemption_capture_idle_count += 1
                            return False
                        reference_scene = last_hold_preemption_scene or baseline_scene
                        if not _is_newer(reference_scene, probe_scene):
                            return check_action_target_final_admission(
                                probe_scene, release_input_on_reject=False, issue_boundary=False)
                        hold_preemption_new_scene_count += 1
                        last_hold_preemption_scene = dict(probe_scene)
                        admitted = check_action_target_final_admission(
                            probe_scene, release_input_on_reject=False, issue_boundary=False
                        )
                        if not admitted:
                            hold_preemption_rejection_count += 1
                            prefetcher = self.scene_state_prefetcher
                            if callable(prefetcher):
                                hold_preemption_prefetch_attempt_count += 1
                                try:
                                    if bool(prefetcher(probe_scene)):
                                        hold_preemption_prefetch_success_count += 1
                                except Exception:
                                    # Scene handoff is an optimization only.  A failed
                                    # handoff must never turn a valid fail-closed
                                    # preemption into a product-path error.
                                    pass
                        return bool(admitted)

                    target_hold_guard = _hold_guard
                    bind_hold_guard(_hold_guard, interval_ms=preemption_probe_interval_ms)
                if strict_entities and not bind_navigation_guards(scene, target_hold_guard):
                    break
                event_callback(
                    {
                        "event_type": "continuous_semantic_action",
                        "status": "RUNNING",
                        "tick": ticks,
                        "semantic_action": semantic.value,
                        "semantic_actions": [a.value for a in actions],
                        "pulse_ms": effective_pulse_ms,
                    }
                )
                reused_pre_action_scene_count += 1
                pulse_call_started_monotonic = self.monotonic()
                try:
                    receipt = normalize_goal_dispatch_receipt(
                        self.atomic_executor(
                            envelope=envelope,
                            node=node,
                            plan=plan,
                            run_control=run_control,
                        )
                    )
                finally:
                    clear_atomic_guards()
                atomic_action_count += 1
                receipt_payload = receipt.to_dict()
                receipts.append(receipt_payload)
                real_input = bool(real_input or receipt.real_input)
                clean = dict(receipt.payload or {}).get("input_clean") is True
                input_clean = bool(input_clean and clean)
                semantic_result = dict(dict(receipt.payload or {}).get("semantic_action_result", {}) or {})
                after_scene = _scene_dict(semantic_result.get("after_scene", {}))
                # A newer owner frame can interrupt an in-flight pulse before
                # the semantic executor reaches its post-observation step.
                if (clean and last_navigation_admission.get('latched_target_transition')
                        and any(row.get('phase') == 'cancelled_during_hold_guard'
                                for row in receipt_payload['payload'].get('input_receipts', []))
                        and receipt.detail == 'SEMANTIC_ACTION_INPUT_FAILED'):
                    break
                concurrent_res = dict(dict(receipt.payload or {}).get("concurrent_action_result", {}) or {})
                concurrent_verdict = dict(concurrent_res.get("causal_verification", {}) or {})
                if clean and after_scene and str(scene.get("frame_id", "") or "") != str(after_scene.get("frame_id", "") or ""):
                    sub_verif = dict(semantic_result.get("causal_verification", {}) or {})
                    sub_started_mono = sub_verif.get("action_started_monotonic")
                    last_pulse_before_scene = dict(scene)
                    last_pulse_after_scene = dict(after_scene)
                    last_pulse_started_monotonic = (
                        float(sub_started_mono)
                        if isinstance(sub_started_mono, (int, float))
                        else pulse_call_started_monotonic
                    )
                    last_pulse_concurrent_rejected = bool(
                        receipt.status == "FAILED"
                        and concurrent_verdict.get("outcome") == "REJECTED"
                        and concurrent_res.get("input_clean") is True
                    )
                else:
                    last_pulse_concurrent_rejected = False
                identity_enabled = bool(scene.get('perception', {}).get('temporal_scene_state', {}).get(
                    'diagnostics', {}).get('profile', {}).get('identity_reacquisition', {}).get('enabled'))
                identity_observation_pending = (identity_enabled and receipt.status == 'TIMEOUT'
                    and semantic_result.get('input_ok') is True and clean)
                post_unobserved = (
                    bool(alternate_verifications)
                    and clean
                    and bool(after_scene)
                    and str(receipt.detail or "") == "SEMANTIC_ACTION_POST_OBSERVATION_NOT_VERIFIED"
                    and self._number(after_scene, player_path) is not None
                    and (not xy or self._number(after_scene, player_y_path) is not None)
                )
                latch_post_observed = (latched_target is not None and clean and _is_newer(scene, after_scene)
                                       and semantic_result.get('input_ok') is True and receipt.status == 'TIMEOUT')
                if strict_entities and (receipt.status == 'SUCCEEDED' or identity_observation_pending
                                        or post_unobserved or latch_post_observed) and not check_navigation(after_scene):
                    if last_navigation_admission.get('latched_target_transition'):
                        break
                    # Retained identity uses the verified-action contract. The
                    # opt-in migration additionally needs issued/released input
                    # and fresh visual confirmation; it never replays an action
                    # or changes its original effect/receipt status.
                    if clean and reacquire_timeout_ms:
                        ticks += 1  # account for the completed pulse before any wait observations
                        context = (scene, receipt_payload) if identity_enabled and not latch_enabled else None
                        cached_post_action_scene = reacquire(after_scene, action_context=context)
                        if cached_post_action_scene:
                            if identity_enabled:
                                from automation_studio.navigation_scene_evidence import inspect_visual_motion
                                motion = inspect_visual_motion(scene, cached_post_action_scene)
                                visual_motion_records.append(dict(motion, dispatch_id=receipt.dispatch_id))
                                if motion['reason'] == 'BBOX_DEFORMATION_ONLY':
                                    terminal_reason = 'CONTINUOUS_MOVE_TO_VISUAL_MOTION_UNPROVEN'
                                    break
                            arrival_confirmations = 0
                            continue
                    break
                if identity_enabled and receipt.status == 'SUCCEEDED' and clean:
                    from automation_studio.navigation_scene_evidence import inspect_visual_motion
                    motion = inspect_visual_motion(scene, after_scene)
                    visual_motion_records.append(dict(motion, dispatch_id=receipt.dispatch_id))
                    if motion['reason'] == 'BBOX_DEFORMATION_ONLY':
                        terminal_reason = 'CONTINUOUS_MOVE_TO_VISUAL_MOTION_UNPROVEN'
                        break
                after_player = self._number(after_scene, player_path)
                after_player_y = self._number(after_scene, player_y_path) if xy else None
                post_target_latched = bool(last_navigation_admission.get('target_latched'))
                if uses_action_target:
                    after_coordinate_space = str(after_scene.get("coordinate_space", "") or "").strip()
                    space_match = after_coordinate_space == action_target_coordinate_space
                    after_target = action_target_x if space_match else None
                    after_target_y = (action_target_y if space_match else None) if xy else None
                elif post_target_latched:
                    after_target, after_target_y = latched_target
                else:
                    after_target = self._number(after_scene, target_path)
                    after_target_y = self._number(after_scene, target_y_path) if xy else None
                if receipt.status != "SUCCEEDED" or not clean:
                    invocation_inputs = list(dict(receipt.payload or {}).get("input_receipts", []) or [])
                    downs = [r for r in invocation_inputs if r.get("phase") == "key_down"]
                    ups = [r for r in invocation_inputs if r.get("phase") == "key_up"]
                    # A consumed hold window is not a successful action, nor a
                    # reason to repeat an uncertain dispatch. Only a cleanly
                    # released invocation and fresh, same-lineage evidence of
                    # exactly NO movement may use the existing no-progress loop.
                    # Missing/ambiguous/stale facts, changed targets, interrupted
                    # calls and ordinary verification failures remain terminal.
                    latched_no_effect = using_latched_target and post_target_latched
                    no_effect = bool(
                        strict_entities and target_mode == "scene_path"
                        and receipt.status == "TIMEOUT" and clean
                        and semantic_result.get("input_ok") is True
                        and semantic_result.get("verification_ok") is False
                        and dict(semantic_result.get("causal_verification", {}) or {}).get("reason")
                            == "CAUSAL_FRESH_NEGATIVE_OBSERVED"
                        and len(downs) == len(ups) == 1
                        and downs[0].get("ok") is True and ups[0].get("ok") is True
                        and (latched_no_effect
                             or dict(downs[0].get("pulse_timing", {}) or {}).get("hold_wait_budget_exhausted") is True)
                        and after_player == player_x and after_target == target_x
                        and (not xy or (after_player_y == player_y and after_target_y == target_y))
                        and _scene_is_fresh(after_scene) and _is_newer(scene, after_scene)
                    )
                    if no_effect:
                        if not check_navigation(after_scene):
                            break
                        if not latched_no_effect:
                            shortened_pulse_reobservations += 1
                        stuck_ticks += 1
                        stuck_ticks_total += 1
                        ticks += 1
                        publish_signal(TASK_SIGNAL_HEARTBEAT,
                            detail=("continuous_move_to_latched_pulse_no_progress" if latched_no_effect
                                    else "continuous_move_to_shortened_pulse_no_progress"),
                            payload={"stuck_ticks": stuck_ticks, "frame_id": after_scene.get("frame_id"),
                                     "dispatch_id": receipt.dispatch_id, "atomic_outcome": receipt.status})
                        if stuck_ticks >= stuck_tick_limit:
                            terminal_reason = "CONTINUOUS_MOVE_TO_STUCK_WITHOUT_PROGRESS"
                            break
                        # Force a new observation and all normal admission checks
                        # before considering another bounded input. No replay of
                        # the old action, deadline, coordinates or authorization.
                        cached_post_action_scene = {}
                        last_consumed_scene = after_scene
                        continue
                    detail = str(receipt.detail or receipt.status or "continuous semantic action failed")
                    driver_detail = ""
                    failed_input = next((r for r in invocation_inputs if r.get('ok') is False), None)
                    latest_receipt = getattr(self.input_driver, "latest_receipt", None)
                    if failed_input is not None:
                        # Later successful key_up receipts do not erase a partial
                        # dispatch failure. Preserve the actual failed boundary.
                        driver_detail = str(failed_input.get('dispatch_detail') or
                                            failed_input.get('input_result', {}).get('error') or '')
                    elif isinstance(latest_receipt, Mapping):
                        driver_detail = str(latest_receipt.get("dispatch_detail", "") or "")
                    else:
                        legacy_receipts = list(getattr(self.input_driver, "receipts", []) or [])
                        if legacy_receipts:
                            driver_detail = str(dict(legacy_receipts[-1]).get("dispatch_detail", "") or "")
                    # This transport envelope denotes zero issue at a boundary,
                    # not a human/run cancellation. Classify its actual reason.
                    driver_detail = driver_detail.removeprefix('OUTPUT_DISPATCH_CANCELLED_BEFORE_ISSUE:')
                    combined_detail = ":".join(item for item in (detail, driver_detail) if item)
                    if (
                        "CANCEL" in combined_detail.upper()
                        or "USER_TAKEOVER" in combined_detail.upper()
                        or "EMERGENCY" in combined_detail.upper()
                    ):
                        terminal_outcome = "cancelled"
                        terminal_reason = f"CONTINUOUS_MOVE_TO_ATOMIC_ACTION_FAILED:{combined_detail}"
                        break
                    recoverable = (
                        recovery_enabled
                        and "SEMANTIC_ACTION_POST_OBSERVATION_NOT_VERIFIED" in combined_detail
                        and recovery_attempt_count < recovery_attempt_limit
                    )
                    if recoverable and strict_entities:
                        recoverable = (
                            receipt.status == "TIMEOUT" and clean and semantic_result.get("input_ok") is True
                            and dict(semantic_result.get("causal_verification", {}) or {}).get("reason")
                                == "CAUSAL_FRESH_NEGATIVE_OBSERVED"
                            and _is_newer(scene, after_scene) and check_navigation(after_scene)
                        )
                    if not recoverable:
                        terminal_reason = (
                            "BOUNDED_RECOVERY_EXHAUSTED:" if recovery_enabled else "CONTINUOUS_MOVE_TO_ATOMIC_ACTION_FAILED:"
                        ) + combined_detail
                        break
                    recovery_attempt_count += 1
                    recovery_started = self.now_ms()
                    if not self.input_driver.release_all("bounded_recovery_before_fact_invalidation"):
                        input_clean = False
                        terminal_reason = "BOUNDED_RECOVERY_INPUT_RELEASE_UNCONFIRMED"
                        break
                    invalidated_frame = scene.get("frame_id")
                    invalidated_scene_frame_ids.append(invalidated_frame)
                    scene_fact_generation += 1
                    cached_post_action_scene = {}
                    last_consumed_scene = {}
                    recovery_semantic = SemanticControlAction.parse(str(recovery_policy["semantic_action"]))
                    recovery_baseline = {}
                    if strict_entities:
                        recovery_baseline = self._observe(phase="continuous_controller_recovery", node=node, tick=ticks)
                        direct_observation_count += 1
                        if not _is_newer(after_scene, recovery_baseline):
                            terminal_reason = "BOUNDED_RECOVERY_REOBSERVATION_NOT_NEWER"
                            break
                        if not check_navigation(recovery_baseline):
                            break
                        if self.now_ms() - recovery_started >= recovery_deadline_ms:
                            terminal_reason = "BOUNDED_RECOVERY_DEADLINE_EXCEEDED"
                            break
                    recovery_envelope = {
                        "dispatch_id": f"{getattr(node, 'id', 'continuous')}:recovery:{recovery_attempt_count}",
                        "goal_id": str(params.get("active_goal_id", "") or f"goal:{getattr(node, 'id', 'continuous')}"),
                        "intent_id": f"intent:{getattr(node, 'id', 'continuous')}:recovery:{recovery_attempt_count}",
                        "binding_id": f"binding:{getattr(node, 'id', 'continuous')}:recovery",
                        "executor_ref": "executor.semantic_action",
                        "executor_kind": "atomic_executor",
                        "task_type": "action",
                        "intent_kind": recovery_semantic.value,
                        "payload": {
                            "semantic_action": recovery_semantic.value,
                            "press_ms": max(1, min(1000, pulse_ms)),
                            **({"_controller_pre_observed_scene": recovery_baseline} if strict_entities else {}),
                            "verification": {
                                "path": str(recovery_policy["verification_path"]),
                                "operator": str(recovery_policy["verification_operator"]),
                                "expected": recovery_policy.get("verification_expected", True),
                                "required_fresh": True,
                            },
                            "max_verify_attempts": int(recovery_policy["post_recovery_verify_attempts"]),
                            "verify_interval_ms": int(recovery_policy["post_recovery_verify_interval_ms"]),
                        },
                    }
                    publish_signal(
                        TASK_SIGNAL_PROGRESS,
                        detail="bounded_recovery_fact_invalidated",
                        payload={
                            "attempt": recovery_attempt_count,
                            "invalidated_frame_id": invalidated_frame,
                            "scene_fact_generation": scene_fact_generation,
                            "strategy": "semantic_action",
                            "semantic_action": recovery_semantic.value,
                        },
                    )
                    if not check_action_target_final_admission(scene):
                        break
                    if strict_entities and not bind_navigation_guards(recovery_baseline):
                        break
                    try:
                        recovery_receipt = normalize_goal_dispatch_receipt(
                            self.atomic_executor(
                                envelope=recovery_envelope, node=node, plan=plan, run_control=run_control
                            )
                        )
                    finally:
                        if strict_entities:
                            clear_atomic_guards()
                    recovery_action_count += 1
                    atomic_action_count += 1
                    recovery_payload = recovery_receipt.to_dict()
                    receipts.append(recovery_payload)
                    recovery_clean = dict(recovery_receipt.payload or {}).get("input_clean") is True
                    input_clean = bool(input_clean and recovery_clean)
                    real_input = bool(real_input or recovery_receipt.real_input)
                    recovery_result = dict(dict(recovery_receipt.payload or {}).get("semantic_action_result", {}) or {})
                    recovery_before_scene = _scene_dict(recovery_result.get("before_scene", {}))
                    recovery_after_scene = _scene_dict(recovery_result.get("after_scene", {}))
                    recovery_ok = bool(
                        recovery_receipt.status == "SUCCEEDED"
                        and recovery_clean
                        and recovery_before_scene
                        and recovery_after_scene
                        and _scene_is_fresh(recovery_after_scene)
                        and _is_newer(recovery_before_scene, recovery_after_scene)
                        and (not strict_entities or check_navigation(recovery_after_scene))
                        and self.now_ms() - recovery_started <= recovery_deadline_ms
                    )
                    recovery_records.append({
                        "attempt": recovery_attempt_count,
                        "strategy": "semantic_action",
                        "semantic_action": recovery_semantic.value,
                        "invalidated_frame_id": invalidated_frame,
                        "scene_fact_generation": scene_fact_generation,
                        "before_frame_id": recovery_before_scene.get("frame_id"),
                        "after_frame_id": recovery_after_scene.get("frame_id"),
                        "newer_scene_verified": bool(
                            recovery_before_scene and recovery_after_scene and _is_newer(recovery_before_scene, recovery_after_scene)
                        ),
                        "receipt": recovery_payload,
                        "ok": recovery_ok,
                        "elapsed_ms": max(0, self.now_ms() - recovery_started),
                    })
                    if not recovery_ok:
                        terminal_reason = f"BOUNDED_RECOVERY_FAILED:{recovery_receipt.detail or recovery_receipt.status}"
                        break
                    cached_post_action_scene = recovery_after_scene
                    stuck_ticks = 0
                    arrival_confirmations = 0
                    previous_axis_directions.clear()
                    publish_signal(
                        TASK_SIGNAL_PROGRESS,
                        detail="bounded_recovery_revalidated",
                        payload={
                            "attempt": recovery_attempt_count,
                            "frame_id": recovery_after_scene.get("frame_id"),
                            "scene_fact_generation": scene_fact_generation,
                        },
                    )
                    continue
                if after_player is None or after_target is None or not _is_newer(scene, after_scene):
                    terminal_reason = "CONTINUOUS_MOVE_TO_POST_ACTION_SCENE_INVALID"
                    break
                if xy and (after_player_y is None or after_target_y is None or not all(math.isfinite(v) for v in (after_player, after_player_y, after_target, after_target_y))):
                    terminal_reason = "CONTINUOUS_MOVE_TO_XY_POST_POSITION_INVALID"
                    break
                after_distance = (math.hypot(*correction(after_target - after_player, after_target_y - after_player_y))
                                  if xy else abs(after_target - after_player))
                min_distance_reached = after_distance if min_distance_reached is None else min(min_distance_reached, after_distance)
                if xy:
                    player_disp_x = after_player - player_x
                    player_disp_y = after_player_y - player_y
                    player_disps = (player_disp_x, player_disp_y)
                    rel_closings = (
                        (target_x - player_x) - (after_target - after_player),
                        (target_y - player_y) - (after_target_y - after_player_y),
                    )
                    in_relative_pixel_space = (
                        str(scene.get("coordinate_space", "") or "").strip() in PIXEL_POSITION_SPACES
                        and target_mode == "scene_path"
                    )
                    holds = _issued_movement_intervals_ms(receipt.payload.get('input_receipts', []))
                    if (
                        velocity_samples is not None and in_relative_pixel_space and receipt.real_input
                        and not using_latched_target and not post_target_latched
                        and len(actions) == 1 and not concurrent_action_attempted
                        and semantic.value in holds
                        and semantic_result.get("causal_verification", {}).get("admissible") is True
                    ):
                        axis = action_axes[semantic]
                        displacement = rel_closings[axis]
                        direction = (dx, dy)[axis]
                        if displacement * (1 if direction > 0 else -1) >= max(1.0, minimum_progress):
                            velocity_samples["xy"[axis]].append({
                                "dispatch_id": receipt.dispatch_id,
                                "before_frame_id": scene["frame_id"],
                                "after_frame_id": after_scene["frame_id"],
                                "reference_track_id": scene["navigation"]["target_track_id"],
                                "displacement_px": displacement,
                                "hold_ms": holds[semantic.value],
                                "velocity_px_per_s": abs(displacement) * 1000 / holds[semantic.value],
                            })
                    active_disps = []
                    for action in actions:
                        i = action_axes[action]
                        expected_sign = 1.0 if ((dx, dy)[i] > 0) else -1.0
                        # Use direct player displacement along the commanded axis when the player
                        # moved clearly on screen (>= 1.0px, isolating moving targets); otherwise
                        # use relative closing progress in camera-pinned pixel spaces (>= 1.0px).
                        if abs(player_disps[i]) >= 1.0:
                            displacement = player_disps[i]
                            positive_motion = True
                        elif in_relative_pixel_space and rel_closings[i] * expected_sign >= 1.0:
                            displacement = rel_closings[i]
                            positive_motion = True
                        else:
                            displacement = 0.0
                            positive_motion = False
                        if positive_motion and action.value in holds:
                            observed_axis_speeds[i] = abs(displacement) / holds[action.value]
                            active_disps.append((abs(displacement), holds[action.value]))
                    if active_disps:
                        total_disp = math.hypot(*(d for d, _ in active_disps))
                        max_hold = max(h for _, h in active_disps)
                        if max_hold > 0 and total_disp >= 1.0:
                            observed_speed = total_disp / max_hold
                progress = distance - after_distance
                final_distance = after_distance
                if progress >= minimum_progress:
                    stuck_ticks = 0
                    publish_signal(
                        TASK_SIGNAL_PROGRESS,
                        detail="continuous_move_to_distance_progress",
                        payload={
                            "before_distance": distance,
                            "after_distance": after_distance,
                            "progress": progress,
                            "semantic_action": semantic.value,
                        },
                    )
                else:
                    stuck_ticks += 1
                    stuck_ticks_total += 1
                    publish_signal(
                        TASK_SIGNAL_HEARTBEAT,
                        detail="continuous_move_to_no_progress",
                        payload={
                            "before_distance": distance,
                            "after_distance": after_distance,
                            "progress": progress,
                            "stuck_ticks": stuck_ticks,
                        },
                    )
                    if stuck_ticks >= stuck_tick_limit:
                        terminal_reason = "CONTINUOUS_MOVE_TO_STUCK_WITHOUT_PROGRESS"
                        break
                cached_post_action_scene = after_scene
                ticks += 1
            else:
                terminal_reason = "CONTINUOUS_MOVE_TO_TICK_BUDGET_EXHAUSTED"
        except Exception as exc:
            terminal_outcome = "failure"
            terminal_reason = f"CONTINUOUS_MOVE_TO_EXCEPTION:{type(exc).__name__}:{exc}"
        finally:
            for record in reacquisition_records:
                if record['outcome'] == 'waiting':
                    record.update(outcome='failed', reason=terminal_reason)
            if differential_hold:
                release_diff_hold(terminal_reason, segment_ok=ok)
            end_occlusion_hold()
            release_ok = bool(self.input_driver.release_all(terminal_reason))
            clear_issue = getattr(self.input_driver, "bind_scene_issue_guard", None)
            if callable(clear_issue):
                clear_issue(None)
            clear_hold = getattr(self.input_driver, "bind_hold_guard", None)
            if callable(clear_hold):
                clear_hold(None, interval_ms=0)
            clear_task_cancellation = getattr(self.input_driver, "bind_task_cancellation", None)
            if callable(clear_task_cancellation):
                clear_task_cancellation(None)
            input_clean = bool(input_clean and release_ok and self.input_driver.input_clean)
            if not input_clean:
                ok = False
                terminal_outcome = "failure"
                terminal_reason = "CONTINUOUS_MOVE_TO_INPUT_NOT_CLEAN"
            # Return the last already-observed SceneState to the normal
            # SceneSource re-entry after confirmed arrival OR a clean, exact
            # higher-priority pre-issue cancellation.  The latter must re-arbitrate
            # using the observation that stopped this action; it is not success
            # evidence or permission to bypass next-SceneSource freshness.
            clean_priority_preemption = bool(
                not ok and input_clean and cancelled_before_issue
                and terminal_outcome == "cancelled"
                and last_final_admission.get("reason") == "higher_priority_candidate_available_at_issue"
            )
            if (input_clean and _scene_is_fresh(last_consumed_scene)
                    and callable(self.scene_state_prefetcher)
                    and ((ok and terminal_outcome == "success"
                          and terminal_reason == "continuous_move_to_arrived")
                         or clean_priority_preemption)):
                terminal_scene_prefetch_attempt_count += 1
                try:
                    if bool(self.scene_state_prefetcher(dict(last_consumed_scene))):
                        terminal_scene_prefetch_success_count += 1
                except Exception:
                    # A failed optimization must not turn a correctly verified
                    # Controller terminal into a product run failure.
                    pass

        distance_reduced = (
            max(0.0, start_distance - final_distance)
            if (start_distance is not None and final_distance is not None)
            else None
        )
        progress_efficiency = (
            round((start_distance - final_distance) / start_distance, 6)
            if (start_distance is not None and final_distance is not None and start_distance > 0)
            else (1.0 if (ok and start_distance is not None) else 0.0 if start_distance is not None else None)
        )
        finished_at = self.now_ms()
        terminal_run_id = str(
            getattr(run_control, "run_id", "") or getattr(plan, "run_id", "") or ""
        ).strip()
        terminal_intent_id = (
            str(action_target_metadata.get("intent_id", "") or "").strip()
            if has_bound_action_target
            else ""
        )
        terminal_node_id = str(getattr(node, "id", "") or "controller").strip()
        terminal_goal_id = (
            f"controller_goal:{terminal_intent_id}:{terminal_node_id}"
            if terminal_intent_id
            else ""
        )
        terminal_dispatch_id = (
            f"controller_dispatch:{terminal_run_id}:{terminal_node_id}:{self.invocation_count}"
            if (terminal_intent_id and terminal_run_id)
            else ""
        )
        terminal_receipt_id = (
            f"controller_receipt:{terminal_run_id}:{terminal_node_id}:{self.invocation_count}"
            if (terminal_intent_id and terminal_run_id)
            else ""
        )
        admitted_target_metadata = (
            {
                k: deepcopy(action_target_metadata[k])
                for k in (
                    "intent_id",
                    "candidate_id",
                    "intent_kind",
                    "semantic_kind",
                    "arbitration_revision",
                    "target_identity",
                    "scene_identity",
                    "source_evidence_ids",
                    "evidence_ids",
                )
                if k in action_target_metadata
            }
            if terminal_intent_id
            else {}
        )
        terminal_causal_verification: dict[str, Any] = {}
        clean_terminal_confirmed = bool(
            ok
            and terminal_outcome == "success"
            and terminal_reason == "continuous_move_to_arrived"
        )
        clean_terminal_rejected = bool(
            (not ok)
            and terminal_outcome == "failure"
            and (
                terminal_reason in {
                    "CONTINUOUS_MOVE_TO_STUCK_WITHOUT_PROGRESS",
                    "CONTINUOUS_MOVE_TO_TICK_BUDGET_EXHAUSTED",
                    "CONTINUOUS_MOVE_TO_ARRIVED_WITHOUT_CONCURRENT_ACTION",
                }
                or last_pulse_concurrent_rejected
            )
        )
        if (
            terminal_dispatch_id
            and input_clean
            and atomic_action_count > 0
            and last_pulse_before_scene
            and last_pulse_started_monotonic is not None
            and (clean_terminal_confirmed or clean_terminal_rejected)
        ):
            after_scene_for_proof = (
                dict(last_consumed_scene)
                if (
                    clean_terminal_confirmed
                    and isinstance(last_consumed_scene, Mapping)
                    and last_consumed_scene
                    and str(last_consumed_scene.get("frame_id", "") or "")
                    != str(last_pulse_before_scene.get("frame_id", "") or "")
                )
                else dict(last_pulse_after_scene)
            )
            if after_scene_for_proof:
                boundary = causal_scene_boundary(
                    last_pulse_before_scene,
                    after_scene_for_proof,
                    run_id=terminal_run_id,
                    action_id=terminal_dispatch_id,
                    action_started_monotonic=last_pulse_started_monotonic,
                    interrupted=False,
                )
                if boundary.get("admissible") is True:
                    verdict = causal_effect_verdict(
                        boundary,
                        before_satisfied=False,
                        after_satisfied=clean_terminal_confirmed,
                        values_observed=True,
                        effect_contract={
                            "kind": "continuous_move_to_terminal",
                            "terminal_reason": terminal_reason,
                        },
                    )
                    if verdict.get("outcome") in {"CONFIRMED", "REJECTED"}:
                        terminal_causal_verification = verdict
        result_payload = {
            "schema_version": "continuous_move_to_controller_result_v0_1",
            "contract": (BOUNDED_SINGLE_PROJECT_RECOVERY_CONTRACT if recovery_enabled else CONTINUOUS_STATEFUL_REAL_CONTROLLER_CONTRACT),
            "ok": bool(ok and input_clean),
            "verified": bool(
                ok
                and input_clean
                and terminal_outcome == "success"
                and terminal_reason == "continuous_move_to_arrived"
            ),
            "status": "COMPLETED" if ok else "CANCELLED" if terminal_outcome == "cancelled" else "FAILED",
            "outcome": terminal_outcome,
            "reason": terminal_reason,
            "ticks": ticks,
            "atomic_action_count": atomic_action_count,
            "hold_mode": hold_mode,
            "differential_decision_count": diff_step_decisions,
            "differential_lease_renewals": diff_lease_renewals,
            "differential_lease_expired_releases": int(getattr(self.input_driver, "lease_expired_release_count", 0) or 0),
            "differential_stuck_axis": diff_stuck_axis,
            "unstick_max_attempts": unstick_limit,
            **({"unstick_attempts": len(unstick_records), "unstick_records": unstick_records} if unstick_limit else {}),
            **({"arrival_semantic_action": arrival_action, "arrival_action_presses": len(arrival_action_records),
                "arrival_action_records": arrival_action_records,
                "arrival_target_disappeared": arrival_target_disappeared} if arrival_action else {}),
            "differential_axis_stuck_ticks": {"x": diff_axis_stuck_ticks[0], "y": diff_axis_stuck_ticks[1]},
            "movement_plane": "xy" if xy else "horizontal",
            "start_distance": start_distance,
            "final_distance": final_distance,
            "min_distance_reached": min_distance_reached,
            "distance_reduced": distance_reduced,
            "progress_efficiency": progress_efficiency,
            "stuck_ticks_total": stuck_ticks_total,
            "arrival_confirmations": arrival_confirmations,
            "direction_changes": direction_changes,
            "direct_observation_count": direct_observation_count,
            "hold_preemption_probe_interval_ms": preemption_probe_interval_ms,
            "hold_preemption_probe_count": hold_preemption_probe_count,
            "hold_preemption_new_scene_count": hold_preemption_new_scene_count,
            "hold_preemption_admission_check_count": hold_preemption_admission_check_count,
            "hold_preemption_rejection_count": hold_preemption_rejection_count,
            "hold_preemption_prefetch_attempt_count": hold_preemption_prefetch_attempt_count,
            "hold_preemption_prefetch_success_count": hold_preemption_prefetch_success_count,
            "terminal_scene_prefetch_attempt_count": terminal_scene_prefetch_attempt_count,
            "terminal_scene_prefetch_success_count": terminal_scene_prefetch_success_count,
            "transient_capture_idle_observation_count": transient_capture_idle_observation_count,
            "hold_preemption_capture_idle_count": hold_preemption_capture_idle_count,
            "last_hold_preemption_frame_id": str(last_hold_preemption_scene.get("frame_id", "") or ""),
            "last_hold_preemption_admission": dict(last_hold_preemption_admission),
            "reused_post_action_scene_count": reused_post_action_scene_count,
            "reused_pre_action_scene_count": reused_pre_action_scene_count,
            "elapsed_ms": max(0, finished_at - started_at),
            "input_clean": input_clean,
            "real_input": real_input,
            "receipts": receipts,
            **({"velocity_calibration": {
                "reference": "authored_stationary_target",
                "axes": {
                    axis: {
                        "velocity_px_per_s": median(row["velocity_px_per_s"] for row in rows) if len(rows) >= 3 else None,
                        "samples": list(rows),
                    }
                    for axis, rows in velocity_samples.items()
                },
            }} if velocity_samples is not None else {}),
            **({"engagement": {"min_dx": min_dx, "max_dx": max_dx, "max_abs_dy": max_abs_dy},
                "applied_movement_params": movement_overrides} if uses_box else {}),
            **({"facing_receipts": facing_receipts} if facing_receipts else {}),
            "recovery_enabled": recovery_enabled,
            "reacquire_timeout_ms": reacquire_timeout_ms,
            "reacquisition_records": reacquisition_records,
            "player_occlusion_hold_frames": occlusion_hold_frames,
            "player_occlusion_hold_elapsed_ms": round(occlusion_hold_elapsed_ms, 3),
            "visual_motion_records": visual_motion_records,
            "concurrent_action_attempted": concurrent_action_attempted,
            "recovery_attempt_count": recovery_attempt_count,
            "recovery_action_count": recovery_action_count,
            "shortened_pulse_reobservations": shortened_pulse_reobservations,
            "recovery_records": recovery_records,
            "scene_fact_generation": scene_fact_generation,
            "invalidated_scene_frame_ids": invalidated_scene_frame_ids,
            "scene_paths": {"player": player_path, "target": target_path if target_mode == "scene_path" else ""},
            "target_mode": target_mode,
            "strict_entity_evidence": strict_entities,
            "navigation_admission": last_navigation_admission,
            "action_target": dict(action_target) if has_bound_action_target else {},
            "action_target_coordinate_space": action_target_coordinate_space,
            "action_target_admission_mode": action_target_admission_mode,
            "final_admission_check_count": final_admission_check_count,
            "last_final_admission": dict(last_final_admission),
            "cancelled_before_issue": cancelled_before_issue,
            "terminal_intent_id": terminal_intent_id,
            "terminal_goal_id": terminal_goal_id,
            "terminal_dispatch_id": terminal_dispatch_id,
            "terminal_receipt_id": terminal_receipt_id,
            "terminal_run_id": terminal_run_id,
            "applied_controller_params": applied_controller_params,
            "admitted_target_metadata": admitted_target_metadata,
            "terminal_started_at_ms": started_at,
            "terminal_finished_at_ms": finished_at,
            "terminal_causal_verification": dict(terminal_causal_verification),
        }
        return RuntimeControllerTaskResult(
            ok=bool(ok and input_clean),
            outcome=terminal_outcome,
            detail=terminal_reason,
            controller_result=result_payload,
            diagnostics={
                "runner_owned": True,
                "continuous_stateful": True,
                "input_clean": input_clean,
                "atomic_action_count": atomic_action_count,
                "fresh_scene_required_each_tick": True,
                "pre_action_scene_reuse": True,
                "post_action_scene_reuse": True,
                "direct_observation_count": direct_observation_count,
                "reused_post_action_scene_count": reused_post_action_scene_count,
                "bounded_recovery": recovery_enabled,
                "recovery_attempt_count": recovery_attempt_count,
                "scene_fact_generation": scene_fact_generation,
                "target_mode": target_mode,
                "action_target_bound": bool(action_target),
                "final_admission_check_count": final_admission_check_count,
                "cancelled_before_issue": cancelled_before_issue,
                "second_runner": False,
            },
        )


@dataclass(frozen=True)
class ControllerExecutorEntry:
    profile: ControllerProfileResource
    executor: Callable[..., Any]


class ControllerExecutorRegistry:
    def __init__(
        self,
        entries: Mapping[str, ControllerExecutorEntry],
        *,
        node_entries: Mapping[str, ControllerExecutorEntry] | None = None,
        profile_entries: Mapping[str, ControllerExecutorEntry] | None = None,
        weighted_action_pool_cooldowns: dict[str, dict[str, float]] | None = None,
        weighted_action_pool_lock: threading.Lock | None = None,
    ) -> None:
        self._entries = MappingProxyType(dict(entries))
        self._node_entries = MappingProxyType(dict(node_entries or {}))
        self._profile_entries = MappingProxyType(dict(profile_entries or {}))
        self.weighted_action_pool_cooldowns: dict[str, dict[str, float]] = (
            weighted_action_pool_cooldowns if weighted_action_pool_cooldowns is not None else {}
        )
        self.weighted_action_pool_lock: threading.Lock = (
            weighted_action_pool_lock if weighted_action_pool_lock is not None else threading.Lock()
        )

    @property
    def executor_refs(self) -> tuple[str, ...]:
        refs = set(self._entries)
        refs.update(item.profile.executor_ref for item in self._node_entries.values())
        return tuple(sorted(refs))

    @property
    def frozen(self) -> bool:
        return all(isinstance(item, MappingProxyType) for item in (self._entries, self._node_entries, self._profile_entries))

    def __call__(self, **kwargs: Any) -> RuntimeControllerTaskResult:
        node = kwargs.get("node")
        node_id = str(getattr(node, "id", "") or "")
        params = dict(getattr(node, "params", {}) or {})
        entry = self._node_entries.get(node_id)
        profile_id = str(params.get("controller_profile_id", "") or "").strip()
        if entry is None and profile_id:
            entry = self._profile_entries.get(profile_id)
        executor_ref = str(params.get("executor_ref", getattr(node, "spec", "")) or "").strip()
        if getattr(node, "spec", "") == TIMED_DIRECTIONAL_EXECUTOR_REF:
            entry = self._node_entries.get(node.source_node)
            if entry is None or entry.profile.executor_ref != TIMED_DIRECTIONAL_EXECUTOR_REF:
                raise ControllerProductError("TIMED_DIRECTIONAL_INVOCATION_BINDING_REQUIRED")
            return entry.executor(**kwargs)
        if getattr(node, "spec", "") == WEIGHTED_ACTION_POOL_EXECUTOR_REF:
            entry = self._node_entries.get(node.source_node)
            if entry is None or entry.profile.executor_ref != WEIGHTED_ACTION_POOL_EXECUTOR_REF:
                raise ControllerProductError("WEIGHTED_ACTION_POOL_INVOCATION_BINDING_REQUIRED")
            return entry.executor(**kwargs)
        if entry is None:
            entry = self._entries.get(executor_ref)
        if entry is None:
            raise ControllerProductError(
                f"CONTROLLER_EXECUTOR_NOT_REGISTERED: node={node_id or '<empty>'} "
                f"profile={profile_id or '<empty>'} executor={executor_ref or '<empty>'}"
            )
        if profile_id and profile_id != entry.profile.profile_id:
            raise ControllerProductError(
                f"CONTROLLER_PROFILE_BINDING_MISMATCH: expected={entry.profile.profile_id} actual={profile_id}"
            )
        return entry.executor(**kwargs)


@dataclass
class ControllerProductRuntime:
    registry: ControllerExecutorRegistry
    profiles: tuple[ControllerProfileResource, ...]
    binding_count: int
    direct_authorable_count: int = 0
    direct_continuous_count: int = 0
    direct_recovery_count: int = 0

    def close(self) -> None:
        return None

    def summary(self) -> dict[str, Any]:
        return {
            "schema": CONTROLLER_PRODUCT_SCHEMA,
            "contract": (
                BOUNDED_SINGLE_PROJECT_RECOVERY_CONTRACT
                if self.direct_recovery_count
                else CONTINUOUS_STATEFUL_REAL_CONTROLLER_CONTRACT
                if self.direct_continuous_count
                else (
                    AUTHORABLE_VERIFIED_ACTION_CONTROLLER_CONTRACT
                    if self.direct_authorable_count
                    else CONTROLLER_PRODUCT_CONTRACT
                )
            ),
            "profile_ids": [item.profile_id for item in self.profiles],
            "executor_refs": list(self.registry.executor_refs),
            "binding_count": self.binding_count,
            "direct_authorable_count": self.direct_authorable_count,
            "direct_continuous_count": self.direct_continuous_count,
            "direct_recovery_count": self.direct_recovery_count,
            "registry_frozen": self.registry.frozen,
            "runtime_registration": False,
            "unique_runner": True,
            "single_controller_task_executor_boundary": True,
            "second_runner": False,
            "saved_profile_grants_real_input": False,
        }


def _binding_items_for_dispatch(plan: Any, node: Any) -> list[Any]:
    raw = node.params.get("executor_bindings", node.params.get("bindings", []))
    binding = dict(getattr(node, "input_bindings", {}) or {}).get("executor_bindings")
    if binding is not None:
        values = binding if isinstance(binding, list) else [binding]
        if len(values) != 1:
            raise ControllerProductError("CONTROLLER_EXECUTOR_BINDING_SOURCE_AMBIGUOUS")
        source_id = str(getattr(values[0], "source_node", "") or "")
        source_node = getattr(plan, "node_map")().get(source_id)
        if source_node is None or str(getattr(source_node, "op", "") or "") != "data_literal":
            raise ControllerProductError("CONTROLLER_EXECUTOR_BINDING_SOURCE_MUST_BE_DATA_LITERAL")
        raw = source_node.params.get("value", [])
    if isinstance(raw, dict):
        raw = raw.get("executor_bindings", raw.get("bindings", []))
    if not isinstance(raw, (list, tuple)):
        raise ControllerProductError("CONTROLLER_EXECUTOR_BINDINGS_MUST_BE_LIST")
    return list(raw)


def _bound_profile_ids(node: Any) -> list[str]:
    binding = dict(getattr(node, "input_bindings", {}) or {}).get("controller_profile")
    if binding is None:
        return []
    values = binding if isinstance(binding, list) else [binding]
    ids: list[str] = []
    for item in values:
        resource_id = str(getattr(item, "resource_id", "") or "")
        if not resource_id:
            raise ControllerProductError("CONTROLLER_PROFILE_RESOURCE_BINDING_ID_REQUIRED")
        if resource_id not in ids:
            ids.append(resource_id)
    return ids


def _single_bound_resource_id(node: Any, port_name: str, *, required: bool = True) -> str:
    binding = dict(getattr(node, "input_bindings", {}) or {}).get(port_name)
    values = binding if isinstance(binding, list) else ([binding] if binding is not None else [])
    ids = [str(getattr(item, "resource_id", "") or "").strip() for item in values]
    ids = [item for item in ids if item]
    if len(ids) > 1:
        raise ControllerProductError(
            f"CONTINUOUS_MOVE_TO_{str(port_name).upper()}_AMBIGUOUS: {getattr(node, 'id', '')}"
        )
    if required and len(ids) != 1:
        raise ControllerProductError(
            f"CONTINUOUS_MOVE_TO_{str(port_name).upper()}_REQUIRED: {getattr(node, 'id', '')}"
        )
    return ids[0] if ids else ""


def _game_control_profile_for_node(plan: Any, node: Any) -> GameControlProfile:
    resource_id = _single_bound_resource_id(node, "game_control_profile", required=True)
    resource = getattr(plan, "resource_map")().get(resource_id)
    if resource is None:
        raise ControllerProductError(f"CONTINUOUS_MOVE_TO_GAME_CONTROL_PROFILE_MISSING: {resource_id}")
    if str(getattr(resource, "resource_type", "") or "") != GAME_CONTROL_PROFILE_RESOURCE_TYPE:
        raise ControllerProductError(
            f"CONTINUOUS_MOVE_TO_GAME_CONTROL_PROFILE_TYPE_MISMATCH: {resource_id}"
        )
    try:
        profile = GameControlProfile.from_dict(dict(getattr(resource, "value", {}) or {}))
    except Exception as exc:
        raise ControllerProductError(
            f"CONTINUOUS_MOVE_TO_GAME_CONTROL_PROFILE_INVALID: {resource_id}: {exc}"
        ) from exc
    required_actions = [SemanticControlAction.MOVE_LEFT, SemanticControlAction.MOVE_RIGHT]
    if dict(getattr(node, "params", {}) or {}).get("movement_plane", "horizontal") == "xy":
        required_actions += [SemanticControlAction.MOVE_UP, SemanticControlAction.MOVE_DOWN]
        for x in required_actions[:2]:
            for y in required_actions[2:]:
                try:
                    profile.resolve_movement_group((x, y))
                except (ValueError, KeyError) as exc:
                    raise ControllerProductError("CONTINUOUS_MOVE_TO_XY_BINDINGS_INVALID:" + str(exc)) from exc
    movement_actions = tuple(required_actions)
    recovery_policy = _recovery_policy_from_params(dict(getattr(node, "params", {}) or {}))
    if recovery_policy.get("enabled"):
        required_actions.append(SemanticControlAction.parse(str(recovery_policy["semantic_action"])))
    ok, missing = profile.validate_required(required_actions)
    if not ok:
        raise ControllerProductError(
            f"CONTINUOUS_MOVE_TO_GAME_CONTROL_PROFILE_MISSING_ACTIONS: {missing}"
        )
    for semantic in movement_actions:
        binding = profile.resolve(semantic)
        if binding.device_type != "keyboard" or binding.action_mode != "hold":
            raise ControllerProductError(
                f"CONTINUOUS_MOVE_TO_BINDING_MUST_BE_KEYBOARD_HOLD: {semantic.value}"
            )
    concurrent = _concurrent_action_from_params(dict(getattr(node, 'params', {}) or {}))
    if concurrent:
        for movement in movement_actions:
            profile.resolve_move_action_composition((movement,), concurrent['semantic_action'])
    return profile


def _bounded_game_control_profile_for_node(plan: Any, node: Any) -> GameControlProfile:
    resource_id = _single_bound_resource_id(node, "game_control_profile", required=True)
    resource = getattr(plan, "resource_map")().get(resource_id)
    if resource is None:
        raise ControllerProductError(
            f"BOUNDED_VERIFIED_ACTION_GAME_CONTROL_PROFILE_MISSING: {resource_id}"
        )
    if str(getattr(resource, "resource_type", "") or "") != GAME_CONTROL_PROFILE_RESOURCE_TYPE:
        raise ControllerProductError(
            f"BOUNDED_VERIFIED_ACTION_GAME_CONTROL_PROFILE_TYPE_MISMATCH: {resource_id}"
        )
    try:
        profile = GameControlProfile.from_dict(dict(getattr(resource, "value", {}) or {}))
    except Exception as exc:
        raise ControllerProductError(
            f"BOUNDED_VERIFIED_ACTION_GAME_CONTROL_PROFILE_INVALID: {resource_id}: {exc}"
        ) from exc
    params = dict(getattr(node, "params", {}) or {})
    semantic_action_mode = str(
        params.get("semantic_action_mode", "fixed") or "fixed"
    ).strip().lower()
    if semantic_action_mode == "fixed":
        semantic = SemanticControlAction.parse(
            str(params.get("semantic_action", "") or "")
        )
        ok, missing = profile.validate_required([semantic])
        if not ok:
            raise ControllerProductError(
                f"BOUNDED_VERIFIED_ACTION_GAME_CONTROL_PROFILE_MISSING_ACTIONS: {missing}"
            )
    return profile


def materialize_controller_product(
    plan: Any,
    *,
    scene_state_provider: Callable[..., Any] | None,
    latest_scene_state_peek: Callable[[], Any] | None = None,
    scene_state_prefetcher: Callable[[Mapping[str, Any] | None], Any] | None = None,
    atomic_executor: Callable[..., Any] | None,
    supervised_input_runtime: Any | None = None,
    input_sleep_fn: Callable[[float], None] = time.sleep,
    controller_executor_catalog: Mapping[str, Callable[..., Any]] | None = None,
    existing_controller_task_executor: Callable[..., Any] | None = None,
    now_ms: Callable[[], int] | None = None,
    action_pool_chooser: Callable[..., Any] | None = None,
    replay_monotonic_fn: Callable[[], float] | None = None,
    strategy_utility_projector: Callable[..., Any] | None = None,
) -> ControllerProductRuntime | None:
    if replay_monotonic_fn is not None and now_ms is None:
        now_ms = lambda: int(replay_monotonic_fn() * 1000)
    nodes = list(getattr(plan, "nodes", []) or [])
    dispatch_nodes = [
        node for node in nodes
        if str(getattr(node, "op", "") or "") == "active_goal_dispatch"
    ]
    direct_bounded_nodes = [
        node for node in nodes
        if str(getattr(node, "op", "") or "") == "controller_task"
        and str(getattr(node, "spec", "") or "") == AUTHORABLE_BOUNDED_VERIFIED_ACTION_SPEC
    ]
    direct_continuous_nodes = [
        node for node in nodes
        if str(getattr(node, "op", "") or "") == "controller_task"
        and str(getattr(node, "spec", "") or "") == AUTHORABLE_CONTINUOUS_MOVE_TO_SPEC
    ]
    timed_invocations = [node for node in dispatch_nodes if node.params.get(TIMED_DIRECTIONAL_BINDING_PARAM)]
    pool_invocations = [node for node in dispatch_nodes if node.params.get(WEIGHTED_ACTION_POOL_BINDING_PARAM)]
    direct_nodes = [*direct_bounded_nodes, *direct_continuous_nodes]
    stateful_bindings: list[tuple[Any, ExecutorBinding]] = []
    connected_profile_ids: list[str] = []
    for node in dispatch_nodes:
        for profile_id in _bound_profile_ids(node):
            if profile_id not in connected_profile_ids:
                connected_profile_ids.append(profile_id)
        for raw in _binding_items_for_dispatch(plan, node):
            binding = normalize_executor_binding(raw)
            if (
                binding.enabled
                and binding.task_type == "controller"
                and binding.executor_kind == "stateful_controller"
                and binding.executor_ref not in {TIMED_DIRECTIONAL_EXECUTOR_REF, WEIGHTED_ACTION_POOL_EXECUTOR_REF}
            ):
                stateful_bindings.append((node, binding))
    for node in direct_bounded_nodes:
        profile_ids = _bound_profile_ids(node)
        if len(profile_ids) > 1:
            raise ControllerProductError(
                f"AUTHORABLE_VERIFIED_ACTION_CONTROLLER_PROFILE_AMBIGUOUS: {getattr(node, 'id', '')}"
            )
        for profile_id in profile_ids:
            if profile_id not in connected_profile_ids:
                connected_profile_ids.append(profile_id)

    # Historical ControllerTask projects without a typed product binding keep
    # their existing host executor path. The new authorable node is itself an
    # explicit opt-in even when it uses its node-authored profile.
    if not connected_profile_ids and not direct_nodes and not timed_invocations and not pool_invocations:
        return None
    if dispatch_nodes and connected_profile_ids and not stateful_bindings and not direct_nodes:
        raise ControllerProductError("CONTROLLER_PRODUCT_STATEFUL_BINDING_REQUIRED")
    if existing_controller_task_executor is not None:
        raise ControllerProductError(
            "CONTROLLER_PRODUCT_EXECUTOR_CONFLICT: saved/authorable ControllerProfile and direct controller_task_executor cannot coexist"
        )

    resources = getattr(plan, "resource_map")()
    profiles_by_id: dict[str, ControllerProfileResource] = {}
    profiles_by_resource_id: dict[str, ControllerProfileResource] = {}
    refs: dict[str, str] = {}
    for resource_id in connected_profile_ids:
        resource = resources.get(resource_id)
        if resource is None:
            raise ControllerProductError(f"CONTROLLER_PROFILE_RESOURCE_MISSING: {resource_id}")
        if str(getattr(resource, "resource_type", "") or "") != CONTROLLER_PROFILE_RESOURCE_TYPE:
            raise ControllerProductError(f"CONTROLLER_PROFILE_RESOURCE_TYPE_MISMATCH: {resource_id}")
        try:
            profile = ControllerProfileResource.from_dict(dict(getattr(resource, "value", {}) or {}))
        except Exception as exc:
            raise ControllerProductError(f"CONTROLLER_PROFILE_INVALID: {resource_id}: {exc}") from exc
        if not profile.enabled:
            raise ControllerProductError(f"CONTROLLER_PROFILE_DISABLED: {profile.profile_id}")
        if profile.profile_id in profiles_by_id:
            raise ControllerProductError(f"CONTROLLER_PROFILE_ID_DUPLICATE: {profile.profile_id}")
        if profile.executor_ref in refs:
            raise ControllerProductError(
                f"CONTROLLER_EXECUTOR_REF_DUPLICATE: {profile.executor_ref}: {refs[profile.executor_ref]} / {profile.profile_id}"
            )
        profiles_by_id[profile.profile_id] = profile
        profiles_by_resource_id[resource_id] = profile
        refs[profile.executor_ref] = profile.profile_id

    # Fail ambiguous intent bindings before the Runner starts.
    by_intent_priority: dict[tuple[str, int], list[str]] = {}
    for _node, binding in stateful_bindings:
        by_intent_priority.setdefault((binding.intent_kind, binding.priority), []).append(binding.binding_id)
    ambiguous = {key: values for key, values in by_intent_priority.items() if len(values) > 1}
    if ambiguous:
        raise ControllerProductError(f"CONTROLLER_EXECUTOR_BINDING_AMBIGUOUS: {ambiguous}")

    used_profiles: set[str] = set()
    for _node, binding in stateful_bindings:
        profile_id = str(binding.payload_defaults.get("controller_profile_id", "") or "").strip()
        if not profile_id:
            raise ControllerProductError(f"CONTROLLER_BINDING_PROFILE_ID_REQUIRED: {binding.binding_id}")
        profile = profiles_by_id.get(profile_id)
        if profile is None:
            raise ControllerProductError(f"CONTROLLER_BINDING_UNKNOWN_PROFILE: {binding.binding_id}: {profile_id}")
        if binding.executor_ref != profile.executor_ref:
            raise ControllerProductError(
                f"CONTROLLER_BINDING_EXECUTOR_PROFILE_MISMATCH: {binding.binding_id}: {binding.executor_ref} != {profile.executor_ref}"
            )
        used_profiles.add(profile_id)

    direct_profiles: dict[str, ControllerProfileResource] = {}
    direct_bounded_supervised_nodes: set[str] = set()
    for node in direct_bounded_nodes:
        _validate_authorable_verified_action_params(dict(getattr(node, "params", {}) or {}))
        bounded_mode = str(
            dict(getattr(node, "params", {}) or {}).get("semantic_action_mode", "fixed")
            or "fixed"
        ).strip().lower()
        bindings = dict(getattr(node, "input_bindings", {}) or {})

        def _resource_ids(port_name: str) -> list[str]:
            raw = bindings.get(port_name)
            values = raw if isinstance(raw, list) else ([raw] if raw is not None else [])
            return [
                str(getattr(item, "resource_id", "") or "").strip()
                for item in values
                if str(getattr(item, "resource_id", "") or "").strip()
            ]

        bounded_policy_ids = _resource_ids("input_execution_policy")
        supervised_policy_ids = _resource_ids("supervised_desktop_io_policy")
        if len(bounded_policy_ids) > 1 or len(supervised_policy_ids) > 1:
            raise ControllerProductError(
                f"AUTHORABLE_VERIFIED_ACTION_INPUT_POLICY_AMBIGUOUS: {getattr(node, 'id', '')}"
            )
        if bounded_policy_ids and supervised_policy_ids:
            raise ControllerProductError(
                f"AUTHORABLE_VERIFIED_ACTION_INPUT_POLICY_FAMILY_AMBIGUOUS: {getattr(node, 'id', '')}"
            )
        if supervised_policy_ids:
            direct_bounded_supervised_nodes.add(str(getattr(node, "id", "") or ""))

        if bounded_mode == "admitted_request":
            semantic_request_binding = bindings.get("semantic_action_request")
            semantic_request_values = (
                semantic_request_binding
                if isinstance(semantic_request_binding, list)
                else ([semantic_request_binding] if semantic_request_binding is not None else [])
            )
            if len(semantic_request_values) != 1:
                raise ControllerProductError(
                    f"BOUNDED_VERIFIED_ACTION_SEMANTIC_REQUEST_BINDING_REQUIRED: {getattr(node, 'id', '')}"
                )
            request_binding = semantic_request_values[0]
            request_source_node_id = str(getattr(request_binding, "source_node", "") or "")
            request_source_port = str(getattr(request_binding, "source_port", "") or "")
            request_source_node = getattr(plan, "node_map")().get(request_source_node_id)
            if (
                request_source_node is None
                or str(getattr(request_source_node, "spec", "") or "")
                != "orchestrator.intent_dispatch_admission"
                or request_source_port != "semantic_action_request"
            ):
                raise ControllerProductError(
                    f"BOUNDED_VERIFIED_ACTION_SEMANTIC_REQUEST_MUST_COME_FROM_INTENT_ADMISSION: {getattr(node, 'id', '')}"
                )

        profile_resource_ids = _bound_profile_ids(node)
        if bounded_mode == "admitted_request" and profile_resource_ids:
            raise ControllerProductError(
                f"BOUNDED_VERIFIED_ACTION_SEMANTIC_REQUEST_CONTROLLER_PROFILE_NOT_SUPPORTED_V0_1: {getattr(node, 'id', '')}"
            )
        if profile_resource_ids:
            profile = profiles_by_resource_id[profile_resource_ids[0]]
            if profile.controller_kind != BOUNDED_VERIFIED_ACTION_CONTROLLER_KIND:
                raise ControllerProductError(
                    f"AUTHORABLE_VERIFIED_ACTION_PROFILE_KIND_MISMATCH: {getattr(node, 'id', '')}: {profile.controller_kind}"
                )
            if profile.executor_ref != BOUNDED_VERIFIED_ACTION_EXECUTOR_REF:
                raise ControllerProductError(
                    f"AUTHORABLE_VERIFIED_ACTION_EXECUTOR_REF_INVALID: {getattr(node, 'id', '')}: {profile.executor_ref}"
                )
            used_profiles.add(profile.profile_id)
        else:
            profile = _direct_profile_from_node(node)
        direct_profiles[str(getattr(node, "id", "") or "")] = profile

    for node in direct_continuous_nodes:
        _validate_authorable_continuous_move_to_params(dict(getattr(node, "params", {}) or {}))
        # P2 v0.1 keeps the lifecycle contract directly authored on the normal
        # node.  A saved ControllerProfile remains available for dispatch-based
        # controllers but is not a second authority for this direct task.
        profile_resource_ids = _bound_profile_ids(node)
        if profile_resource_ids:
            raise ControllerProductError(
                f"CONTINUOUS_MOVE_TO_DIRECT_CONTROLLER_PROFILE_NOT_SUPPORTED_V0_1: {getattr(node, 'id', '')}"
            )
        for port_name in (
            "game_control_profile",
            "supervised_desktop_io_policy",
            "output_transport",
        ):
            _single_bound_resource_id(node, port_name, required=True)
        policy_id = _single_bound_resource_id(node, "supervised_desktop_io_policy", required=True)
        policy_resource = resources[policy_id]
        legacy_window_id = str(getattr(policy_resource, "value", {}).get("window_binding_id", "") or "")
        if legacy_window_id:
            legacy_resource_id = _single_bound_resource_id(node, "window_binding", required=True)
            if getattr(resources[legacy_resource_id], "value", {}).get("binding_id") != legacy_window_id:
                raise ControllerProductError("CONTINUOUS_MOVE_TO_POLICY_WINDOW_BINDING_MISMATCH")
        target_mode = str(dict(getattr(node, "params", {}) or {}).get("target_mode", "scene_path") or "scene_path").strip().lower()
        action_target_binding = dict(getattr(node, "input_bindings", {}) or {}).get("action_target")
        values = action_target_binding if isinstance(action_target_binding, list) else ([action_target_binding] if action_target_binding is not None else [])
        if target_mode in {"action_target", "spatial_action_target"} or values:
            if len(values) != 1:
                raise ControllerProductError(
                    f"CONTINUOUS_MOVE_TO_ACTION_TARGET_BINDING_REQUIRED: {getattr(node, 'id', '')}"
                )
            binding = values[0]
            source_node_id = str(getattr(binding, "source_node", "") or "")
            source_port = str(getattr(binding, "source_port", "") or "")
            source_node = getattr(plan, "node_map")().get(source_node_id)
            source_spec = (
                str(getattr(source_node, "spec", "") or "")
                if source_node is not None
                else ""
            )
            source_allowed = bool(
                source_port == "action_target"
                and source_spec == "orchestrator.intent_dispatch_admission"
            ) or bool(
                source_port == "target"
                and source_spec == "target.from_recognition"
            ) or bool(
                source_port == "door_target"
                and source_spec == "vision.minimap_grid_route"
            )
            if not source_allowed:
                raise ControllerProductError(
                    f"CONTINUOUS_MOVE_TO_ACTION_TARGET_MUST_COME_FROM_INTENT_ADMISSION: {getattr(node, 'id', '')}"
                )
        direct_profiles[str(getattr(node, "id", "") or "")] = _direct_continuous_profile_from_node(node)

    orphaned = sorted(set(profiles_by_id) - used_profiles)
    if orphaned:
        raise ControllerProductError(f"CONTROLLER_PROFILE_ORPHANED: {orphaned}")

    stateful_bounded_required = any(
        profiles_by_id[str(binding.payload_defaults.get("controller_profile_id", "") or "")].controller_kind
        == BOUNDED_VERIFIED_ACTION_CONTROLLER_KIND
        for _node, binding in stateful_bindings
    )
    direct_bounded_atomic_nodes = [
        node
        for node in direct_bounded_nodes
        if str(getattr(node, "id", "") or "") not in direct_bounded_supervised_nodes
    ]
    if (stateful_bounded_required or direct_bounded_nodes) and scene_state_provider is None:
        raise ControllerProductError("BOUNDED_VERIFIED_ACTION_SCENE_STATE_PROVIDER_REQUIRED")
    if (stateful_bounded_required or direct_bounded_atomic_nodes) and atomic_executor is None:
        raise ControllerProductError("BOUNDED_VERIFIED_ACTION_DEPENDENCY_REQUIRED")
    if direct_bounded_supervised_nodes and supervised_input_runtime is None:
        raise ControllerProductError("BOUNDED_VERIFIED_ACTION_SUPERVISED_INPUT_RUNTIME_REQUIRED")
    if direct_continuous_nodes:
        if scene_state_provider is None:
            raise ControllerProductError("CONTINUOUS_MOVE_TO_SCENE_STATE_PROVIDER_REQUIRED")
        if supervised_input_runtime is None:
            raise ControllerProductError("CONTINUOUS_MOVE_TO_SUPERVISED_INPUT_RUNTIME_REQUIRED")

    catalog = dict(controller_executor_catalog or {})
    entries: dict[str, ControllerExecutorEntry] = {}
    profile_entries: dict[str, ControllerExecutorEntry] = {}

    def make_entry(profile: ControllerProfileResource) -> ControllerExecutorEntry:
        if profile.controller_kind == BOUNDED_VERIFIED_ACTION_CONTROLLER_KIND:
            if profile.executor_ref != BOUNDED_VERIFIED_ACTION_EXECUTOR_REF:
                raise ControllerProductError(
                    f"BOUNDED_VERIFIED_ACTION_EXECUTOR_REF_INVALID: {profile.executor_ref}"
                )
            assert atomic_executor is not None and scene_state_provider is not None
            executor: Callable[..., Any] = BoundedVerifiedActionControllerExecutor(
                profile=profile,
                atomic_executor=atomic_executor,
                scene_state_provider=scene_state_provider,
                latest_scene_state_peek=latest_scene_state_peek,
                now_ms=now_ms,
                strategy_utility_projector=strategy_utility_projector,
            )
        else:
            executor = catalog.get(profile.executor_ref)
            if executor is None:
                raise ControllerProductError(f"CONTROLLER_EXECUTOR_REF_UNKNOWN: {profile.executor_ref}")
        return ControllerExecutorEntry(profile=profile, executor=executor)

    for profile in profiles_by_id.values():
        entry = make_entry(profile)
        entries[profile.executor_ref] = entry
        profile_entries[profile.profile_id] = entry

    node_entries: dict[str, ControllerExecutorEntry] = {}
    synthetic_profiles: list[ControllerProfileResource] = []
    weighted_action_pool_cooldowns: dict[str, dict[str, float]] = {}
    weighted_action_pool_lock = threading.Lock()
    for node in timed_invocations:
        if supervised_input_runtime is None:
            raise ControllerProductError("TIMED_DIRECTIONAL_SUPERVISED_INPUT_RUNTIME_REQUIRED")
        resource = resources[_single_bound_resource_id(node, "game_control_profile")]
        game_profile = GameControlProfile.from_dict(resource.value)
        config = node.params[TIMED_DIRECTIONAL_BINDING_PARAM]["payload_defaults"]
        directions = tuple(config["directions"])
        action_mode = str(config.get("action_mode", "hold") or "hold")
        if action_mode not in TIMED_DIRECTIONAL_ACTION_MODES:
            raise ControllerProductError(
                f"TIMED_DIRECTIONAL_ACTION_MODE_INVALID: {node.id}: unsupported action_mode={action_mode!r}"
            )
        tap_hold_ms = int(config.get("tap_hold_ms", TIMED_DIRECTIONAL_DEFAULT_TAP_HOLD_MS))
        tap_gap_ms = int(config.get("tap_gap_ms", TIMED_DIRECTIONAL_DEFAULT_TAP_GAP_MS))
        try:
            bindings = game_profile.resolve_movement_group(directions)
            if any(binding.action_mode != "hold" or binding.modifiers for binding in bindings):
                raise ValueError("direction requires a plain keyboard hold binding")
        except (ValueError, KeyError) as exc:
            raise ControllerProductError(f"TIMED_DIRECTIONAL_MOVEMENT_BINDING_INVALID: {node.id}: {exc}") from exc
        max_duration_ms = int(config["hold_ms"]) + (
            tap_hold_ms + tap_gap_ms if action_mode == "double_tap_hold" else 0
        )
        profile = ControllerProfileResource(
            profile_id=f"timed_directional:{node.id}", controller_kind=TIMED_DIRECTIONAL_ACTION,
            executor_ref=TIMED_DIRECTIONAL_EXECUTOR_REF, max_duration_ms=max_duration_ms, required_newer_scene=False,
        )
        synthetic_profiles.append(profile)
        node_entries[node.id] = ControllerExecutorEntry(
            profile=profile, executor=TimedDirectionalActionControllerExecutor(
                game_profile, directions, config["hold_ms"], supervised_input_runtime,
                node.params["compiled_output_transport"], input_sleep_fn,
                action_mode=action_mode, tap_hold_ms=tap_hold_ms, tap_gap_ms=tap_gap_ms,
                replay_monotonic_fn=replay_monotonic_fn,
            ),
        )
    for node in pool_invocations:
        if supervised_input_runtime is None:
            raise ControllerProductError("WEIGHTED_ACTION_POOL_SUPERVISED_INPUT_RUNTIME_REQUIRED")
        compiled_pool = node.params.get("compiled_weighted_action_pool")
        if not isinstance(compiled_pool, Mapping) or not isinstance(compiled_pool.get("actions"), list):
            raise ControllerProductError(f"WEIGHTED_ACTION_POOL_COMPILED_DATA_REQUIRED: {node.id}")
        pool_scope = str(compiled_pool.get("scope", "") or "").strip()
        actions_tuple = tuple(dict(item) for item in compiled_pool["actions"])
        config = node.params[WEIGHTED_ACTION_POOL_BINDING_PARAM]["payload_defaults"]
        idle_poll_ms = int(config.get("idle_poll_ms", WEIGHTED_ACTION_POOL_DEFAULT_IDLE_POLL_MS))
        max_action_ms = max(
            (
                int(a.get("hold_ms", 0) or 0) + int(a.get("wait_ms", 0) or 0)
                for a in actions_tuple
            ),
            default=0,
        )
        max_duration_ms = min(120000, max(1000, max_action_ms + idle_poll_ms + 1000))
        profile = ControllerProfileResource(
            profile_id=f"weighted_action_pool:{node.id}",
            controller_kind=WEIGHTED_ACTION_POOL_ACTION,
            executor_ref=WEIGHTED_ACTION_POOL_EXECUTOR_REF,
            max_duration_ms=max_duration_ms,
            required_newer_scene=False,
        )
        synthetic_profiles.append(profile)
        node_entries[node.id] = ControllerExecutorEntry(
            profile=profile,
            executor=WeightedActionPoolControllerExecutor(
                pool_scope=pool_scope,
                actions=actions_tuple,
                idle_poll_ms=idle_poll_ms,
                supervised_runtime=supervised_input_runtime,
                output_transport=node.params["compiled_output_transport"],
                sleep_fn=input_sleep_fn,
                cooldown_store=weighted_action_pool_cooldowns,
                cooldown_lock=weighted_action_pool_lock,
                scene_state_provider=scene_state_provider,
                facing_keys=compiled_pool.get("facing_keys", {}),
                action_pool_chooser=action_pool_chooser,
                replay_monotonic_fn=replay_monotonic_fn,
            ),
        )
    node_map = getattr(plan, "node_map")()
    for node_id, profile in direct_profiles.items():
        node = node_map[node_id]
        entry = profile_entries.get(profile.profile_id)
        if node_id in direct_bounded_supervised_nodes:
            assert scene_state_provider is not None and supervised_input_runtime is not None
            game_profile = _bounded_game_control_profile_for_node(plan, node)
            pulse_driver = SupervisedSemanticPulseDriver(
                profile=game_profile,
                supervised_runtime=supervised_input_runtime,
                plan=plan,
                owner=f"bounded_verified_controller:{node_id}",
                sleep_fn=input_sleep_fn,
                replay_monotonic_fn=replay_monotonic_fn,
                compiled_output_transport=dict(
                    getattr(node, "params", {}).get("compiled_output_transport", {}) or {}
                ),
            )
            semantic_executor = SemanticActionExecutor(
                profile=game_profile,
                input_sink=pulse_driver,
                scene_state_provider=scene_state_provider,
                sleep_fn=input_sleep_fn,
                now_ms=now_ms,
                monotonic_fn=replay_monotonic_fn,
            )
            entry = ControllerExecutorEntry(
                profile=profile,
                executor=BoundedVerifiedActionControllerExecutor(
                    profile=profile,
                    atomic_executor=semantic_executor,
                    scene_state_provider=scene_state_provider,
                    latest_scene_state_peek=latest_scene_state_peek,
                    scene_state_prefetcher=scene_state_prefetcher,
                    now_ms=now_ms,
                    replay_monotonic_fn=replay_monotonic_fn,
                    strategy_utility_projector=strategy_utility_projector,
                ),
            )
            synthetic_profiles.append(profile)
        elif entry is None:
            if profile.controller_kind == CONTINUOUS_MOVE_TO_CONTROLLER_KIND:
                assert scene_state_provider is not None and supervised_input_runtime is not None
                game_profile = _game_control_profile_for_node(plan, node)
                pulse_driver = SupervisedSemanticPulseDriver(
                    profile=game_profile,
                    supervised_runtime=supervised_input_runtime,
                    plan=plan,
                    owner=f"continuous_controller:{node_id}",
                    sleep_fn=input_sleep_fn,
                    replay_monotonic_fn=replay_monotonic_fn,
                    compiled_output_transport=dict(
                        getattr(node, "params", {}).get("compiled_output_transport", {}) or {}
                    ),
                )
                semantic_executor = SemanticActionExecutor(
                    profile=game_profile,
                    input_sink=pulse_driver,
                    scene_state_provider=scene_state_provider,
                    sleep_fn=input_sleep_fn,
                    now_ms=now_ms,
                    monotonic_fn=replay_monotonic_fn,
                )
                entry = ControllerExecutorEntry(
                    profile=profile,
                    executor=ContinuousMoveToControllerExecutor(
                        profile=profile,
                        atomic_executor=semantic_executor,
                        scene_state_provider=scene_state_provider,
                        input_driver=pulse_driver,
                        scene_state_prefetcher=scene_state_prefetcher,
                        now_ms=now_ms,
                        replay_monotonic_fn=replay_monotonic_fn,
                    ),
                )
            else:
                entry = make_entry(profile)
            profile_entries[profile.profile_id] = entry
            synthetic_profiles.append(profile)
        node_entries[node_id] = entry

    registry = ControllerExecutorRegistry(
        entries,
        node_entries=node_entries,
        profile_entries=profile_entries,
        weighted_action_pool_cooldowns=weighted_action_pool_cooldowns,
        weighted_action_pool_lock=weighted_action_pool_lock,
    )
    all_profiles = list(profiles_by_id.values()) + synthetic_profiles
    return ControllerProductRuntime(
        registry=registry,
        profiles=tuple(sorted(all_profiles, key=lambda item: item.profile_id)),
        binding_count=len(stateful_bindings) + len(direct_nodes) + len(timed_invocations) + len(pool_invocations),
        direct_authorable_count=len(direct_bounded_nodes),
        direct_continuous_count=len(direct_continuous_nodes),
        direct_recovery_count=sum(
            1 for node in direct_continuous_nodes
            if _recovery_policy_from_params(dict(getattr(node, "params", {}) or {})).get("enabled")
        ),
    )


__all__ = [
    "AUTHORABLE_CONTINUOUS_MOVE_TO_SPEC",
    "BOUNDED_VERIFIED_ACTION_CONTROLLER_KIND",
    "BOUNDED_VERIFIED_ACTION_EXECUTOR_REF",
    "AUTHORABLE_BOUNDED_VERIFIED_ACTION_SPEC",
    "AUTHORABLE_VERIFIED_ACTION_CONTROLLER_CONTRACT",
    "CONTINUOUS_MOVE_TO_CONTROLLER_KIND",
    "CONTINUOUS_MOVE_TO_EXECUTOR_REF",
    "CONTINUOUS_STATEFUL_REAL_CONTROLLER_CONTRACT",
    "BOUNDED_SINGLE_PROJECT_RECOVERY_CONTRACT",
    "CONTROLLER_PRODUCT_CONTRACT",
    "CONTROLLER_PRODUCT_SCHEMA",
    "CONTROLLER_PROFILE_RESOURCE_TYPE",
    "BoundedVerifiedActionControllerExecutor",
    "ContinuousMoveToControllerExecutor",
    "ControllerExecutorRegistry",
    "ControllerProductError",
    "ControllerProductRuntime",
    "ControllerProfileResource",
    "SupervisedSemanticPulseDriver",
    "TimedDirectionalActionControllerExecutor",
    "WeightedActionPoolControllerExecutor",
    "materialize_controller_product",
]
