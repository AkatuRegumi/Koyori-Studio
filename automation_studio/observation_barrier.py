from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

OBSERVATION_BARRIER_CONTRACT = (
    "action_receipt_anchored_same_generation_fresh_observation_barrier_v0_1"
)
OBSERVATION_BARRIER_REQUEST_SCHEMA = "observation_barrier_request_v0_1"
OBSERVATION_BARRIER_RESULT_SCHEMA = "observation_barrier_result_v0_1"

_GENERATION_KEYS = (
    "materialization_id",
    "source_generation",
    "backend_generation",
    "device_generation",
    "window_generation",
)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _float_or_none(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def frame_identity_from_manifest(value: Mapping[str, Any] | None) -> dict[str, Any]:
    manifest = _mapping(value)
    return {
        "materialization_id": str(manifest.get("materialization_id", "") or ""),
        "source_generation": int(manifest.get("source_generation", 0) or 0),
        "backend_generation": int(manifest.get("backend_generation", 0) or 0),
        "device_generation": int(manifest.get("device_generation", 0) or 0),
        "window_generation": int(manifest.get("window_generation", 0) or 0),
    }


def frame_identity_from_scene_state(value: Mapping[str, Any] | None) -> dict[str, Any]:
    scene = _mapping(value)
    perception = _mapping(scene.get("perception"))
    if _mapping(perception.get('observation_manifest')).get('sources'):
        from automation_studio.intent_arbiter import scene_identity_from_scene_state
        return scene_identity_from_scene_state(scene)
    return frame_identity_from_manifest(_mapping(perception.get("frame_manifest")))


def frame_identity_from_action_receipt(value: Mapping[str, Any] | None) -> dict[str, Any]:
    receipt = _mapping(value)
    if isinstance(receipt.get("input_result"), Mapping):
        receipt = _mapping(receipt.get("input_result"))
    metadata = _mapping(receipt.get("metadata"))
    action_target = _mapping(metadata.get("action_target"))
    target_meta = _mapping(action_target.get("metadata"))
    if target_meta.get('source_kind')=='observation':
        from automation_studio.intent_arbiter import normalize_scene_identity
        return normalize_scene_identity(target_meta)
    timing = _mapping(metadata.get("live_control_stage_timing"))
    correlation = _mapping(timing.get("correlation"))
    identity: dict[str, Any] = {}
    for key in _GENERATION_KEYS:
        raw = target_meta.get(key, correlation.get(key))
        if key == "materialization_id":
            identity[key] = str(raw or "")
        else:
            identity[key] = int(raw or 0)
    return identity


def action_receipt_anchor(value: Mapping[str, Any] | None) -> tuple[float | None, str]:
    receipt = _mapping(value)
    if isinstance(receipt.get("input_result"), Mapping):
        receipt = _mapping(receipt.get("input_result"))
    metadata = _mapping(receipt.get("metadata"))
    # Prefer the backend's dispatch-issuance boundary.  A synchronous user-mode
    # input call may return after the target application has already rendered a
    # new frame, so using only the completion boundary can incorrectly reject a
    # genuinely post-action observation and then wait forever on an otherwise
    # static scene.  Exact backend-provided application anchors remain supported;
    # supervised start/completion timestamps are conservative fallbacks.
    for key, kind in (
        ("input_dispatch_issued_at_monotonic", "input_dispatch_issued_at_monotonic"),
        ("input_applied_at_monotonic", "input_applied_at_monotonic"),
        ("input_dispatch_started_at_monotonic", "input_dispatch_started_at_monotonic"),
        ("input_dispatch_completed_at_monotonic", "input_dispatch_completed_at_monotonic"),
    ):
        value = _float_or_none(metadata.get(key))
        if value is not None and value > 0.0:
            return value, kind
    return None, ""


def identity_is_complete(value: Mapping[str, Any] | None) -> bool:
    identity = _mapping(value)
    if identity.get('source_kind')=='observation':
        from automation_studio.intent_arbiter import scene_identity_complete
        return scene_identity_complete(identity)
    return bool(
        str(identity.get("materialization_id", "") or "")
        and int(identity.get("source_generation", 0) or 0) > 0
        and int(identity.get("backend_generation", 0) or 0) > 0
        and int(identity.get("device_generation", 0) or 0) > 0
    )


def identity_mismatch(
    expected: Mapping[str, Any] | None,
    actual: Mapping[str, Any] | None,
) -> list[str]:
    expected_map = _mapping(expected)
    actual_map = _mapping(actual)
    if expected_map.get('source_kind')=='observation':
        return [key for key in ('source_kind','materialization_id','coordinate_space','source_epochs')
                if expected_map.get(key)!=actual_map.get(key)]
    mismatches: list[str] = []
    for key in _GENERATION_KEYS:
        expected_value = expected_map.get(key)
        if key == "materialization_id":
            expected_value = str(expected_value or "")
            actual_value = str(actual_map.get(key, "") or "")
            if expected_value and expected_value != actual_value:
                mismatches.append(key)
        else:
            expected_int = int(expected_value or 0)
            actual_int = int(actual_map.get(key, 0) or 0)
            if expected_int > 0 and expected_int != actual_int:
                mismatches.append(key)
    return mismatches


@dataclass(frozen=True)
class ObservationBarrierRequest:
    anchor_monotonic: float
    timeout_ms: int = 1000
    minimum_delta_ms: float = 0.0
    require_same_generation: bool = True
    prefetch_for_next_scene_source: bool = True
    expected_identity: dict[str, Any] = field(default_factory=dict)
    run_id: str = ""
    node_id: str = ""
    anchor_kind: str = "input_dispatch_issued_at_monotonic"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": OBSERVATION_BARRIER_REQUEST_SCHEMA,
            "contract": OBSERVATION_BARRIER_CONTRACT,
            "anchor_monotonic": float(self.anchor_monotonic),
            "anchor_kind": str(self.anchor_kind or ""),
            "timeout_ms": max(0, int(self.timeout_ms)),
            "minimum_delta_ms": max(0.0, float(self.minimum_delta_ms)),
            "require_same_generation": bool(self.require_same_generation),
            "prefetch_for_next_scene_source": bool(self.prefetch_for_next_scene_source),
            "expected_identity": dict(self.expected_identity or {}),
            "run_id": str(self.run_id or ""),
            "node_id": str(self.node_id or ""),
        }


@dataclass(frozen=True)
class ObservationBarrierResult:
    ok: bool
    status: str
    reason: str
    waited_ms: float
    attempts: int
    idle_count: int = 0
    stale_observation_count: int = 0
    scene_state: dict[str, Any] = field(default_factory=dict)
    frame_manifest: dict[str, Any] = field(default_factory=dict)
    expected_identity: dict[str, Any] = field(default_factory=dict)
    actual_identity: dict[str, Any] = field(default_factory=dict)
    mismatched_identity_fields: tuple[str, ...] = ()
    prefetched_for_next_scene_source: bool = False
    anchor_monotonic: float = 0.0
    observed_at_monotonic: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": OBSERVATION_BARRIER_RESULT_SCHEMA,
            "contract": OBSERVATION_BARRIER_CONTRACT,
            "ok": bool(self.ok),
            "status": str(self.status or ""),
            "reason": str(self.reason or ""),
            "waited_ms": max(0.0, float(self.waited_ms)),
            "attempts": max(0, int(self.attempts)),
            "idle_count": max(0, int(self.idle_count)),
            "stale_observation_count": max(0, int(self.stale_observation_count)),
            "scene_state": dict(self.scene_state or {}),
            "frame_manifest": dict(self.frame_manifest or {}),
            "expected_identity": dict(self.expected_identity or {}),
            "actual_identity": dict(self.actual_identity or {}),
            "mismatched_identity_fields": list(self.mismatched_identity_fields),
            "prefetched_for_next_scene_source": bool(self.prefetched_for_next_scene_source),
            "anchor_monotonic": float(self.anchor_monotonic),
            "observed_at_monotonic": float(self.observed_at_monotonic),
        }


__all__ = [
    "OBSERVATION_BARRIER_CONTRACT",
    "OBSERVATION_BARRIER_REQUEST_SCHEMA",
    "OBSERVATION_BARRIER_RESULT_SCHEMA",
    "ObservationBarrierRequest",
    "ObservationBarrierResult",
    "action_receipt_anchor",
    "frame_identity_from_action_receipt",
    "frame_identity_from_manifest",
    "frame_identity_from_scene_state",
    "identity_is_complete",
    "identity_mismatch",
]
