from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Mapping

from automation_studio.intent_arbiter import scene_identity_from_scene_state

SCENE_STATE_SOURCE_OP = "scene_state_source"
SCENE_STATE_SOURCE_RESULT_SCHEMA = "runtime_scene_state_source_result_v0_1"
SCENE_STATE_SOURCE_CONTRACT = "runner_host_scene_state_source_v0_1"
SCENE_STATE_REENTRY_FRESHNESS_CONTRACT = (
    "same_scene_source_strictly_newer_reentry_observation_v0_1"
)
SCENE_STATE_AGE_VALIDITY_CONTRACT = (
    "published_scene_state_monotonic_age_fail_closed_validity_v0_1"
)
DEFAULT_SCENE_STATE_MAX_AGE_MS = 5_000


@dataclass(frozen=True)
class RuntimeSceneStateSourceResult:
    ok: bool
    scene_state: dict[str, Any] = field(default_factory=dict)
    detail: str = ""
    diagnostics: dict[str, Any] = field(default_factory=dict)
    schema_version: str = SCENE_STATE_SOURCE_RESULT_SCHEMA
    contract: str = SCENE_STATE_SOURCE_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SceneStateAgeValidity:
    status: str
    is_current: bool
    observed_at_ms: float = 0.0
    now_ms: float = 0.0
    age_ms: float = 0.0
    max_age_ms: int = DEFAULT_SCENE_STATE_MAX_AGE_MS
    reason: str = ""
    clock_basis: str = ""
    contract: str = SCENE_STATE_AGE_VALIDITY_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SceneStateRecencyResult:
    is_newer: bool
    reason: str
    reference_identity: dict[str, Any] = field(default_factory=dict)
    candidate_identity: dict[str, Any] = field(default_factory=dict)
    reference_captured_at_monotonic: float = 0.0
    candidate_captured_at_monotonic: float = 0.0
    reference_observed_at_ms: float = 0.0
    candidate_observed_at_ms: float = 0.0
    contract: str = SCENE_STATE_REENTRY_FRESHNESS_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _captured_at_monotonic(scene_state: Mapping[str, Any] | None) -> float:
    scene = _mapping(scene_state)
    perception = _mapping(scene.get("perception"))
    manifest = _mapping(perception.get("frame_manifest"))
    return _float(manifest.get("captured_at_monotonic", 0.0))


def _observed_at_ms(scene_state: Mapping[str, Any] | None) -> float:
    return _float(_mapping(scene_state).get("observed_at_ms", 0.0))


def project_scene_state_age_validity(
    scene_state: Mapping[str, Any] | None,
    *,
    now_ms: float,
    max_age_ms: int = DEFAULT_SCENE_STATE_MAX_AGE_MS,
) -> SceneStateAgeValidity:
    """Classify one already-published SceneState by producer-monotonic age.

    Unified perception timestamps are monotonic, not Unix epoch wall-clock.
    Capture captured_at_monotonic is preferred when available; otherwise
    SceneState observed_at_ms is the monotonic-millisecond fallback. The caller
    must pass the current monotonic clock in milliseconds. This helper never
    captures, observes, runs inference, executes a Runner, or mutates SceneState.
    """

    scene = _mapping(scene_state)
    observed = _observed_at_ms(scene)
    captured_s = _captured_at_monotonic(scene)
    if captured_s > 0.0:
        source_time_ms = captured_s * 1000.0
        clock_basis = "captured_at_monotonic"
    else:
        source_time_ms = observed
        clock_basis = "observed_at_ms_monotonic"
    try:
        current = float(now_ms)
    except (TypeError, ValueError):
        current = 0.0
    bounded_max_age = max(1, int(max_age_ms or DEFAULT_SCENE_STATE_MAX_AGE_MS))
    expires_at = _float(scene.get("expires_at_ms", 0.0))
    effective_max_age = bounded_max_age
    if expires_at > source_time_ms > 0.0:
        effective_max_age = min(bounded_max_age, max(1, int(expires_at - source_time_ms)))

    def finish(status: str, current_truth: bool, age: float, reason: str) -> SceneStateAgeValidity:
        return SceneStateAgeValidity(
            status=status,
            is_current=bool(current_truth),
            observed_at_ms=float(observed),
            now_ms=float(current),
            age_ms=float(max(0.0, age)),
            max_age_ms=effective_max_age,
            reason=reason,
            clock_basis=clock_basis,
        )

    if not scene:
        return finish("UNKNOWN", False, 0.0, "scene_state_missing")
    if scene.get("fresh") is not True:
        return finish("STALE", False, 0.0, "producer_marked_not_fresh")
    if source_time_ms <= 0.0 or current <= 0.0:
        return finish("UNKNOWN", False, 0.0, "observation_time_unavailable")
    age = current - source_time_ms
    if age < -1_000.0:
        return finish("UNKNOWN", False, 0.0, "observation_time_in_future")
    age = max(0.0, age)
    if expires_at > 0.0 and current > expires_at:
        return finish("STALE", False, age, "scene_expires_at_exceeded")
    if age > float(effective_max_age):
        return finish("STALE", False, age, "observation_age_exceeded")
    return finish("CURRENT", True, age, "scene_expires_at_not_exceeded" if expires_at > 0.0 else "observation_age_within_limit")


def _identity_changed(reference: Mapping[str, Any], candidate: Mapping[str, Any]) -> bool:
    keys = (
        "materialization_id",
        "source_generation",
        "backend_generation",
        "device_generation",
        "window_generation",
        "coordinate_space",
        "frame_id",
    )
    comparable = False
    for key in keys:
        left = reference.get(key)
        right = candidate.get(key)
        if left not in (None, "", 0) or right not in (None, "", 0):
            comparable = True
        if left != right:
            return True
    return False if comparable else False


def compare_scene_state_recency(
    reference_scene_state: Mapping[str, Any] | None,
    candidate_scene_state: Mapping[str, Any] | None,
) -> SceneStateRecencyResult:
    """Compare two committed SceneState observations without requesting capture.

    Capture monotonic time is the primary order fact.  If two distinct frames are
    quantized to the same timestamp, a changed formal Scene identity breaks the
    tie.  An explicitly older timestamp never receives an identity fallback.
    When capture timestamps are unavailable, observed_at_ms is used with the same
    rule; as a final bounded fallback, a changed formal identity proves that the
    provider returned a distinct observation.

    This contract deliberately does *not* require the same capture generation:
    after a Controller terminal, a newly materialized/window generation must be
    eligible for fresh high-level re-arbitration instead of resurrecting stale
    targets from the prior generation.
    """

    reference = _mapping(reference_scene_state)
    candidate = _mapping(candidate_scene_state)
    reference_identity = scene_identity_from_scene_state(reference)
    candidate_identity = scene_identity_from_scene_state(candidate)
    reference_captured = _captured_at_monotonic(reference)
    candidate_captured = _captured_at_monotonic(candidate)
    reference_observed = _observed_at_ms(reference)
    candidate_observed = _observed_at_ms(candidate)
    epsilon = 1e-9

    def finish(value: bool, reason: str) -> SceneStateRecencyResult:
        return SceneStateRecencyResult(
            is_newer=bool(value),
            reason=str(reason),
            reference_identity=dict(reference_identity),
            candidate_identity=dict(candidate_identity),
            reference_captured_at_monotonic=float(reference_captured),
            candidate_captured_at_monotonic=float(candidate_captured),
            reference_observed_at_ms=float(reference_observed),
            candidate_observed_at_ms=float(candidate_observed),
        )

    if not reference:
        return finish(True, "no_reference_scene")
    if not candidate:
        return finish(False, "candidate_scene_missing")

    identity_changed = _identity_changed(reference_identity, candidate_identity)

    if reference_captured > 0.0 and candidate_captured > 0.0:
        if candidate_captured > reference_captured + epsilon:
            return finish(True, "capture_monotonic_newer")
        if candidate_captured < reference_captured - epsilon:
            return finish(False, "capture_monotonic_older")
        manifest = _mapping(_mapping(candidate.get("perception")).get("frame_manifest"))
        if _mapping(manifest.get("metadata")).get("source_content_changed") == "false":
            return finish(False, "same_source_frame")
        return finish(identity_changed, "equal_capture_timestamp_distinct_identity" if identity_changed else "same_capture_observation")

    if reference_observed > 0.0 and candidate_observed > 0.0:
        if candidate_observed > reference_observed:
            return finish(True, "observed_at_newer")
        if candidate_observed < reference_observed:
            return finish(False, "observed_at_older")
        return finish(identity_changed, "equal_observed_timestamp_distinct_identity" if identity_changed else "same_observed_scene")

    if identity_changed:
        return finish(True, "distinct_scene_identity_without_order_timestamp")
    return finish(False, "scene_order_unproven")


def normalize_scene_state_source_result(value: Any) -> RuntimeSceneStateSourceResult:
    if isinstance(value, RuntimeSceneStateSourceResult):
        return value
    if not isinstance(value, dict):
        raise TypeError(
            "scene state provider result must be dict or RuntimeSceneStateSourceResult, "
            f"got {type(value).__name__}"
        )

    if "scene_state" in value or "ok" in value:
        scene_state = value.get("scene_state", {})
        ok = bool(value.get("ok", bool(scene_state)))
        detail = str(value.get("detail", "") or "")
        diagnostics = dict(value.get("diagnostics", {}) or {})
    else:
        scene_state = value
        ok = True
        detail = "scene_state_provider_returned_scene_state"
        diagnostics = {}

    if scene_state is None:
        scene_state = {}
    if not isinstance(scene_state, dict):
        raise TypeError(f"scene_state must be dict, got {type(scene_state).__name__}")
    if ok and not scene_state:
        return RuntimeSceneStateSourceResult(
            ok=False,
            scene_state={},
            detail=detail or "SCENE_STATE_PROVIDER_EMPTY_RESULT",
            diagnostics={**diagnostics, "empty_scene_state": True},
        )
    return RuntimeSceneStateSourceResult(
        ok=ok,
        scene_state=dict(scene_state),
        detail=detail or ("scene_state_observed" if ok else "scene_state_provider_failed"),
        diagnostics=diagnostics,
        schema_version=str(value.get("schema_version", SCENE_STATE_SOURCE_RESULT_SCHEMA) or SCENE_STATE_SOURCE_RESULT_SCHEMA),
        contract=str(value.get("contract", SCENE_STATE_SOURCE_CONTRACT) or SCENE_STATE_SOURCE_CONTRACT),
    )


__all__ = [
    "DEFAULT_SCENE_STATE_MAX_AGE_MS",
    "SCENE_STATE_AGE_VALIDITY_CONTRACT",
    "SCENE_STATE_REENTRY_FRESHNESS_CONTRACT",
    "SCENE_STATE_SOURCE_CONTRACT",
    "SCENE_STATE_SOURCE_OP",
    "SCENE_STATE_SOURCE_RESULT_SCHEMA",
    "RuntimeSceneStateSourceResult",
    "SceneStateAgeValidity",
    "SceneStateRecencyResult",
    "compare_scene_state_recency",
    "normalize_scene_state_source_result",
    "project_scene_state_age_validity",
]
