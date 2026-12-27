from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Mapping

INTENT_ARBITER_OP = "intent_arbiter"
INTENT_CANDIDATE_SCHEMA_V1 = "behavior_intent_candidate_v0_1"
INTENT_CANDIDATE_SCHEMA = "behavior_intent_candidate_v0_2"
ACTIVE_INTENT_SCHEMA_V1 = "active_behavior_intent_v0_1"
ACTIVE_INTENT_SCHEMA = "active_behavior_intent_v0_2"
INTENT_ARBITRATION_RESULT_SCHEMA = "intent_arbitration_result_v0_2"
INTENT_ARBITRATION_CONTRACT = "fresh_generation_bound_reactive_intent_candidate_arbiter_v0_2"

RETENTION_TARGET_MUST_BE_PRESENT = "target_must_be_present"
RETENTION_REFRESH_REQUIRED_EACH_SCENE = "refresh_required_each_scene"
RETENTION_ALLOW_TEMPORARILY_LOST = "allow_temporarily_lost"
RETENTION_PERSISTENT_UNTIL_TERMINAL = "persistent_until_terminal"
INTENT_RETENTION_POLICIES = frozenset({
    RETENTION_TARGET_MUST_BE_PRESENT,
    RETENTION_REFRESH_REQUIRED_EACH_SCENE,
    RETENTION_ALLOW_TEMPORARILY_LOST,
    RETENTION_PERSISTENT_UNTIL_TERMINAL,
})
_NO_DEADLINE = 2**63 - 1


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _target_identity(target_ref: Mapping[str, Any] | None) -> str:
    ref = _dict(target_ref)
    return str(
        ref.get("track_id")
        or ref.get("stable_identity")
        or ref.get("entity_id")
        or ""
    )


def normalize_scene_identity(value: Any) -> dict[str, Any]:
    raw = _dict(value)
    if raw.get("source_kind") == "observation":
        return {key: raw.get(key, "") for key in (
            "source_kind", "materialization_id", "coordinate_space", "observation_id", "source_epochs"
        )}
    return {
        "materialization_id": str(raw.get("materialization_id", "") or ""),
        "source_generation": int(raw.get("source_generation", 0) or 0),
        "backend_generation": int(raw.get("backend_generation", 0) or 0),
        "device_generation": int(raw.get("device_generation", 0) or 0),
        "window_generation": int(raw.get("window_generation", 0) or 0),
        "coordinate_space": str(raw.get("coordinate_space", "") or ""),
        "frame_id": str(raw.get("frame_id", "") or ""),
    }


def scene_identity_from_scene_state(scene_state: Any) -> dict[str, Any]:
    scene = _dict(scene_state)
    perception = _dict(scene.get("perception"))
    observation = _dict(perception.get("observation_manifest"))
    if observation.get("sources"):
        epochs = {name: {k: source.get(k) for k in (
            "provider_id", "provider_version", "provider_kind", "source_locator_sha256", "generation", "window_hwnd"
        )} for name, source in observation["sources"].items()}
        for name, source in observation["sources"].items():
            process = _dict(source.get("process"))
            if process:
                epochs[name]["process"] = {k: process.get(k) for k in (
                    "pid", "creation_time_filetime", "executable_sha256", "architecture"
                )}
        if observation.get('capture_identity'):
            epochs['$capture'] = dict(observation['capture_identity'])
        return normalize_scene_identity(dict(source_kind="observation",
            materialization_id=observation.get("materialization_id"),
            coordinate_space=scene.get("coordinate_space"),
            observation_id=observation.get("observation_id"), source_epochs=epochs))
    manifest = _dict(perception.get("frame_manifest"))
    return normalize_scene_identity({
        **manifest,
        "frame_id": str(scene.get("frame_id", manifest.get("frame_id", "")) or ""),
        "coordinate_space": str(
            scene.get("coordinate_space", manifest.get("coordinate_space", "")) or ""
        ),
    })


def scene_identity_complete(value: Any) -> bool:
    identity = normalize_scene_identity(value)
    if identity.get("source_kind") == "observation":
        return bool(identity["materialization_id"] and identity["coordinate_space"]
                    and identity["observation_id"] and identity["source_epochs"])
    return bool(
        identity["materialization_id"]
        and identity["source_generation"] > 0
        and identity["backend_generation"] > 0
        and identity["device_generation"] > 0
        and identity["window_generation"] >= 0
        and identity["coordinate_space"]
        and identity["frame_id"]
    )


def scene_identity_matches(expected: Any, current: Any) -> bool:
    left = normalize_scene_identity(expected)
    right = normalize_scene_identity(current)
    if left.get("source_kind") == "observation" or right.get("source_kind") == "observation":
        return left == right
    keys = (
        "materialization_id",
        "source_generation",
        "backend_generation",
        "device_generation",
        "window_generation",
        "coordinate_space",
        "frame_id",
    )
    return all(left[key] == right[key] for key in keys)


def _retention_policy(value: Any, *, target_ref: Mapping[str, Any] | None = None) -> str:
    raw = str(value or "").strip()
    if not raw:
        raw = RETENTION_TARGET_MUST_BE_PRESENT if _target_identity(target_ref) else RETENTION_PERSISTENT_UNTIL_TERMINAL
    if raw not in INTENT_RETENTION_POLICIES:
        raise ValueError(f"unsupported intent retention_policy: {raw}")
    return raw


def _candidate_revision(
    *,
    now_ms: int,
    ordered_candidate_ids: Iterable[str],
    scene_identity: Mapping[str, Any],
    selected_candidate_id: str,
) -> str:
    payload = {
        "now_ms": int(now_ms),
        "ordered_candidate_ids": list(ordered_candidate_ids),
        "scene_identity": normalize_scene_identity(scene_identity),
        "selected_candidate_id": str(selected_candidate_id),
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:20]
    return f"arbitration:{digest}"


@dataclass(frozen=True)
class BehaviorIntentCandidate:
    candidate_id: str
    intent_kind: str
    priority: int
    utility: int = 0
    strategy_id: str = ""
    memory_scope_id: str = ""
    strategy_set_revision: str = ""
    base_utility: int = 0
    memory_utility_delta: int = 0
    utility_provenance: dict[str, Any] = field(default_factory=dict)
    strategy_snapshot_revision: int = 0
    strategy_snapshot_hash: str = ""
    calibration_deficit: int = 0
    partition_complete: bool = True
    payload: dict[str, Any] = field(default_factory=dict)
    source_evidence_ids: tuple[str, ...] = field(default_factory=tuple)
    dedupe_key: str = ""
    created_at_ms: int = 0
    expires_at_ms: int = 0
    valid: bool = True
    enabled: bool = True
    rejection_reason: str = ""
    interruptible: bool = True
    semantic_kind: str = ""
    target_ref: dict[str, Any] = field(default_factory=dict)
    scene_identity: dict[str, Any] = field(default_factory=dict)
    observed_at_ms: int = 0
    deadline_at_monotonic_ms: int = 0
    confidence: float = 0.0
    retention_policy: str = RETENTION_PERSISTENT_UNTIL_TERMINAL
    schema_version: str = INTENT_CANDIDATE_SCHEMA

    def __post_init__(self) -> None:
        if (
            not self.strategy_id
            and not self.memory_scope_id
            and int(self.memory_utility_delta) == 0
            and int(self.base_utility) == 0
        ):
            object.__setattr__(self, "base_utility", int(self.utility))

    @property
    def stable_key(self) -> str:
        return str(self.dedupe_key or self.candidate_id)

    @property
    def target_identity(self) -> str:
        return _target_identity(self.target_ref)

    @property
    def target_bound(self) -> bool:
        return bool(self.target_identity)

    @property
    def rank_key(self) -> tuple[int, int, int, int, float, int, str, str]:
        # Hard priority first; earliest deadline next; bounded approved peer
        # calibration deficit next; then soft effective utility and tie-breakers.
        deadline = int(self.deadline_at_monotonic_ms) if self.deadline_at_monotonic_ms > 0 else _NO_DEADLINE
        return (
            -int(self.priority),
            deadline,
            -max(0, int(self.calibration_deficit)),
            -int(self.utility),
            -float(self.confidence),
            int(self.created_at_ms),
            self.target_identity,
            str(self.candidate_id),
        )

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["source_evidence_ids"] = list(self.source_evidence_ids)
        payload["stable_key"] = self.stable_key
        payload["target_identity"] = self.target_identity
        payload["target_bound"] = self.target_bound
        return payload


@dataclass(frozen=True)
class ActiveIntent:
    intent_id: str
    candidate_id: str
    intent_kind: str
    priority: int
    utility: int
    strategy_id: str = ""
    memory_scope_id: str = ""
    strategy_set_revision: str = ""
    base_utility: int = 0
    memory_utility_delta: int = 0
    utility_provenance: dict[str, Any] = field(default_factory=dict)
    strategy_snapshot_revision: int = 0
    strategy_snapshot_hash: str = ""
    calibration_deficit: int = 0
    partition_complete: bool = True
    payload: dict[str, Any] = field(default_factory=dict)
    source_evidence_ids: tuple[str, ...] = field(default_factory=tuple)
    dedupe_key: str = ""
    selected_at_ms: int = 0
    expires_at_ms: int = 0
    interruptible: bool = True
    semantic_kind: str = ""
    target_ref: dict[str, Any] = field(default_factory=dict)
    scene_identity: dict[str, Any] = field(default_factory=dict)
    observed_at_ms: int = 0
    deadline_at_monotonic_ms: int = 0
    confidence: float = 0.0
    retention_policy: str = RETENTION_PERSISTENT_UNTIL_TERMINAL
    arbitration_revision: str = ""
    min_utility: float | None = None
    schema_version: str = ACTIVE_INTENT_SCHEMA

    def __post_init__(self) -> None:
        if (
            not self.strategy_id
            and not self.memory_scope_id
            and int(self.memory_utility_delta) == 0
            and int(self.base_utility) == 0
        ):
            object.__setattr__(self, "base_utility", int(self.utility))

    @property
    def stable_key(self) -> str:
        return str(self.dedupe_key or self.candidate_id)

    @property
    def target_identity(self) -> str:
        return _target_identity(self.target_ref)

    @property
    def target_bound(self) -> bool:
        return bool(self.target_identity)

    @property
    def rank_key(self) -> tuple[int, int, int, int, float, int, str, str]:
        deadline = int(self.deadline_at_monotonic_ms) if self.deadline_at_monotonic_ms > 0 else _NO_DEADLINE
        return (
            -int(self.priority),
            deadline,
            -max(0, int(self.calibration_deficit)),
            -int(self.utility),
            -float(self.confidence),
            int(self.selected_at_ms),
            self.target_identity,
            str(self.candidate_id),
        )

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["source_evidence_ids"] = list(self.source_evidence_ids)
        payload["stable_key"] = self.stable_key
        payload["target_identity"] = self.target_identity
        payload["target_bound"] = self.target_bound
        payload["selected_from_scene_identity"] = dict(self.scene_identity)
        if self.min_utility is None:
            payload.pop("min_utility", None)
        return payload


@dataclass(frozen=True)
class CandidateDecision:
    candidate_id: str
    intent_kind: str
    accepted: bool
    reason: str
    stable_key: str
    priority: int
    utility: int
    deadline_at_monotonic_ms: int = 0
    confidence: float = 0.0
    target_identity: str = ""
    arbitration_outcome: str = ""
    wait_reason: str = ""
    decision_channel: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class IntentArbitrationResult:
    ok: bool
    outcome: str
    active_intent: ActiveIntent | None = None
    selected_candidate_id: str = ""
    preempted_intent_id: str = ""
    invalidated_intent_id: str = ""
    arbitration_revision: str = ""
    candidate_decisions: list[CandidateDecision] = field(default_factory=list)
    ordered_candidate_ids: list[str] = field(default_factory=list)
    detail: str = ""
    diagnostics: dict[str, Any] = field(default_factory=dict)
    schema_version: str = INTENT_ARBITRATION_RESULT_SCHEMA
    contract: str = INTENT_ARBITRATION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "outcome": str(self.outcome),
            "active_intent": self.active_intent.to_dict() if self.active_intent is not None else None,
            "selected_candidate_id": str(self.selected_candidate_id),
            "preempted_intent_id": str(self.preempted_intent_id),
            "invalidated_intent_id": str(self.invalidated_intent_id),
            "arbitration_revision": str(self.arbitration_revision),
            "candidate_decisions": [item.to_dict() for item in self.candidate_decisions],
            "ordered_candidate_ids": list(self.ordered_candidate_ids),
            "detail": str(self.detail),
            "diagnostics": dict(self.diagnostics),
            "schema_version": self.schema_version,
            "contract": self.contract,
        }


def normalize_intent_candidate(value: Any) -> BehaviorIntentCandidate:
    if isinstance(value, BehaviorIntentCandidate):
        return value
    if not isinstance(value, dict):
        raise TypeError(f"intent candidate must be dict or BehaviorIntentCandidate, got {type(value).__name__}")
    candidate_id = str(value.get("candidate_id", "") or "").strip()
    intent_kind = str(value.get("intent_kind", value.get("kind", "")) or "").strip()
    if not candidate_id:
        raise ValueError("intent candidate missing candidate_id")
    if not intent_kind:
        raise ValueError(f"intent candidate {candidate_id} missing intent_kind")
    evidence = value.get("source_evidence_ids", value.get("evidence_ids", ()))
    if isinstance(evidence, str):
        evidence = (evidence,)
    target_ref = _dict(value.get("target_ref"))
    scene_identity = normalize_scene_identity(value.get("scene_identity", target_ref.get("scene_identity", {})))
    retention = _retention_policy(value.get("retention_policy"), target_ref=target_ref)
    return BehaviorIntentCandidate(
        candidate_id=candidate_id,
        intent_kind=intent_kind,
        priority=int(value.get("priority", 0) or 0),
        utility=int(value.get("utility", 0) or 0),
        strategy_id=str(value.get("strategy_id", "") or ""),
        memory_scope_id=str(value.get("memory_scope_id", "") or ""),
        strategy_set_revision=str(value.get("strategy_set_revision", "") or ""),
        base_utility=int(value.get("base_utility", value.get("utility", 0)) or 0),
        memory_utility_delta=int(value.get("memory_utility_delta", 0) or 0),
        utility_provenance=dict(value.get("utility_provenance", {}) or {}),
        strategy_snapshot_revision=int(value.get("strategy_snapshot_revision", 0) or 0),
        strategy_snapshot_hash=str(value.get("strategy_snapshot_hash", "") or ""),
        calibration_deficit=max(0, int(value.get("calibration_deficit", 0) or 0)),
        partition_complete=bool(value.get("partition_complete", True)),
        payload=dict(value.get("payload", {}) or {}),
        source_evidence_ids=tuple(str(item) for item in (evidence or ()) if str(item)),
        dedupe_key=str(value.get("dedupe_key", "") or ""),
        created_at_ms=int(value.get("created_at_ms", 0) or 0),
        expires_at_ms=int(value.get("expires_at_ms", 0) or 0),
        valid=bool(value.get("valid", True)),
        enabled=bool(value.get("enabled", True)),
        rejection_reason=str(value.get("rejection_reason", "") or ""),
        interruptible=bool(value.get("interruptible", True)),
        semantic_kind=str(value.get("semantic_kind", intent_kind) or intent_kind),
        target_ref=target_ref,
        scene_identity=scene_identity,
        observed_at_ms=int(value.get("observed_at_ms", value.get("created_at_ms", 0)) or 0),
        deadline_at_monotonic_ms=int(value.get("deadline_at_monotonic_ms", value.get("deadline_at_ms", 0)) or 0),
        confidence=max(0.0, min(1.0, float(value.get("confidence", 0.0) or 0.0))),
        retention_policy=retention,
        schema_version=str(value.get("schema_version", INTENT_CANDIDATE_SCHEMA) or INTENT_CANDIDATE_SCHEMA),
    )


def normalize_active_intent(value: Any) -> ActiveIntent | None:
    if value is None or value == {}:
        return None
    if isinstance(value, ActiveIntent):
        return value
    if not isinstance(value, dict):
        raise TypeError(f"active intent must be dict or ActiveIntent, got {type(value).__name__}")
    evidence = value.get("source_evidence_ids", value.get("evidence_ids", ()))
    if isinstance(evidence, str):
        evidence = (evidence,)
    candidate_id = str(value.get("candidate_id", value.get("intent_id", "")) or "").strip()
    intent_kind = str(value.get("intent_kind", value.get("kind", "")) or "").strip()
    intent_id = str(value.get("intent_id", candidate_id) or candidate_id).strip()
    if not intent_id or not candidate_id or not intent_kind:
        raise ValueError("active intent requires intent_id, candidate_id and intent_kind")
    target_ref = _dict(value.get("target_ref"))
    scene_identity = normalize_scene_identity(
        value.get("scene_identity", value.get("selected_from_scene_identity", target_ref.get("scene_identity", {})))
    )
    return ActiveIntent(
        intent_id=intent_id,
        candidate_id=candidate_id,
        intent_kind=intent_kind,
        priority=int(value.get("priority", 0) or 0),
        utility=int(value.get("utility", 0) or 0),
        strategy_id=str(value.get("strategy_id", "") or ""),
        memory_scope_id=str(value.get("memory_scope_id", "") or ""),
        strategy_set_revision=str(value.get("strategy_set_revision", "") or ""),
        base_utility=int(value.get("base_utility", value.get("utility", 0)) or 0),
        memory_utility_delta=int(value.get("memory_utility_delta", 0) or 0),
        utility_provenance=dict(value.get("utility_provenance", {}) or {}),
        strategy_snapshot_revision=int(value.get("strategy_snapshot_revision", 0) or 0),
        strategy_snapshot_hash=str(value.get("strategy_snapshot_hash", "") or ""),
        calibration_deficit=max(0, int(value.get("calibration_deficit", 0) or 0)),
        partition_complete=bool(value.get("partition_complete", True)),
        payload=dict(value.get("payload", {}) or {}),
        source_evidence_ids=tuple(str(item) for item in (evidence or ()) if str(item)),
        dedupe_key=str(value.get("dedupe_key", "") or ""),
        selected_at_ms=int(value.get("selected_at_ms", 0) or 0),
        expires_at_ms=int(value.get("expires_at_ms", 0) or 0),
        interruptible=bool(value.get("interruptible", True)),
        semantic_kind=str(value.get("semantic_kind", intent_kind) or intent_kind),
        target_ref=target_ref,
        scene_identity=scene_identity,
        observed_at_ms=int(value.get("observed_at_ms", 0) or 0),
        deadline_at_monotonic_ms=int(value.get("deadline_at_monotonic_ms", value.get("deadline_at_ms", 0)) or 0),
        confidence=max(0.0, min(1.0, float(value.get("confidence", 0.0) or 0.0))),
        retention_policy=_retention_policy(value.get("retention_policy"), target_ref=target_ref),
        arbitration_revision=str(value.get("arbitration_revision", "") or ""),
        min_utility=_require_optional_min_utility(value.get("min_utility")),
        schema_version=str(value.get("schema_version", ACTIVE_INTENT_SCHEMA) or ACTIVE_INTENT_SCHEMA),
    )


def _parse_optional_min_utility(value: Any) -> tuple[float | None, str]:
    if value is None:
        return None, ""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None, "invalid_min_utility_threshold"
    numeric = float(value)
    if not math.isfinite(numeric):
        return None, "invalid_min_utility_threshold"
    return numeric, ""


def _require_optional_min_utility(value: Any) -> float | None:
    parsed, err = _parse_optional_min_utility(value)
    if err:
        raise ValueError(f"{err}: {value!r}")
    return parsed


def intent_candidate_rank_key(value: Any) -> tuple[int, int, int, int, float, int, str, str]:
    """Return the canonical deterministic rank key used by ``IntentArbiter``.

    Exact-issue admission and any other downstream revalidation must reuse this
    ordering instead of re-implementing a partial ``priority`` comparison.  The
    tuple intentionally remains identical to ``BehaviorIntentCandidate.rank_key``:

    priority → deadline → calibration deficit → utility → confidence → creation time
    → target identity → candidate id.
    """

    return normalize_intent_candidate(value).rank_key


def intent_candidate_outranks(candidate: Any, incumbent: Any) -> bool:
    """Whether ``candidate`` outranks ``incumbent`` under canonical arbitration."""

    return intent_candidate_rank_key(candidate) < intent_candidate_rank_key(incumbent)


def _scene_target_identities(scene_state: Any) -> set[str]:
    """Return identities that are visibly present in the current SceneState.

    Temporal tracks are deliberately excluded.  They are continuity memory, not
    proof that a target is present in the current observation.  Retention
    policies such as ``allow_temporarily_lost`` decide whether an already active
    intent may survive a temporary loss; ``target_must_be_present`` and fresh
    candidate admission must remain fail-closed against current entities only.
    """

    scene = _dict(scene_state)
    result: set[str] = set()
    for entity in list(scene.get("entities", []) or []):
        if not isinstance(entity, Mapping):
            continue
        if entity.get("visible") is not True:
            continue
        for key in ("track_id", "stable_identity", "entity_id"):
            value = str(entity.get(key, "") or "")
            if value:
                result.add(value)
    return result


def _candidate_rejection_reason(
    candidate: BehaviorIntentCandidate,
    *,
    now_ms: int,
    scene_fresh: bool,
    current_scene_identity: Mapping[str, Any] | None,
    current_target_identities: set[str] | None,
    min_utility: float | None = None,
) -> str:
    if not candidate.enabled:
        return "candidate_disabled"
    if not candidate.valid:
        return candidate.rejection_reason or "candidate_invalid"
    if not scene_fresh:
        return "scene_state_stale"
    if min_utility is not None and float(candidate.utility) < float(min_utility):
        return "utility_below_min_threshold"
    if candidate.expires_at_ms > 0 and int(now_ms) > int(candidate.expires_at_ms):
        return "candidate_expired"
    if candidate.deadline_at_monotonic_ms > 0 and int(now_ms) >= int(candidate.deadline_at_monotonic_ms):
        return "candidate_deadline_expired"
    if candidate.target_bound:
        if candidate.scene_identity and current_scene_identity is not None:
            if not scene_identity_matches(candidate.scene_identity, current_scene_identity):
                return "candidate_scene_identity_mismatch"
        if current_target_identities is not None and candidate.target_identity not in current_target_identities:
            return "candidate_target_not_present"
    return ""


def _active_expired(active: ActiveIntent | None, now_ms: int) -> bool:
    return bool(
        active is not None
        and (
            (active.expires_at_ms > 0 and int(now_ms) > int(active.expires_at_ms))
            or (
                active.deadline_at_monotonic_ms > 0
                and int(now_ms) >= int(active.deadline_at_monotonic_ms)
            )
        )
    )


def _terminal_goal_retires_active(active: ActiveIntent | None, terminal_goal_record: Any) -> tuple[bool, str]:
    if active is None or terminal_goal_record in (None, {}):
        return False, ""
    raw = terminal_goal_record
    if isinstance(raw, dict):
        for key in ("closed_goal", "goal_record", "current_active_goal", "active_goal"):
            if isinstance(raw.get(key), dict):
                raw = raw[key]
                break
    if not isinstance(raw, dict):
        return False, ""
    state = str(raw.get("state", "") or "").strip().upper()
    if state not in {"RESOLVED", "FAILED", "CANCELLED"}:
        return False, ""
    goal_intent_id = str(raw.get("intent_id", "") or "")
    goal_dedupe_key = str(raw.get("dedupe_key", "") or "")
    matches = bool(
        (goal_intent_id and goal_intent_id == active.intent_id)
        or (goal_dedupe_key and active.dedupe_key and goal_dedupe_key == active.dedupe_key)
    )
    return matches, str(raw.get("goal_id", "") or "")


def _candidate_to_active(
    candidate: BehaviorIntentCandidate,
    *,
    now_ms: int,
    arbitration_revision: str,
    min_utility: float | None = None,
) -> ActiveIntent:
    return ActiveIntent(
        intent_id=f"intent:{candidate.candidate_id}",
        candidate_id=candidate.candidate_id,
        intent_kind=candidate.intent_kind,
        priority=candidate.priority,
        utility=candidate.utility,
        strategy_id=candidate.strategy_id,
        memory_scope_id=candidate.memory_scope_id,
        strategy_set_revision=candidate.strategy_set_revision,
        base_utility=candidate.base_utility,
        memory_utility_delta=candidate.memory_utility_delta,
        utility_provenance=dict(candidate.utility_provenance),
        strategy_snapshot_revision=candidate.strategy_snapshot_revision,
        strategy_snapshot_hash=candidate.strategy_snapshot_hash,
        calibration_deficit=int(candidate.calibration_deficit),
        partition_complete=bool(candidate.partition_complete),
        payload=dict(candidate.payload),
        source_evidence_ids=tuple(candidate.source_evidence_ids),
        dedupe_key=candidate.dedupe_key,
        selected_at_ms=int(now_ms),
        expires_at_ms=int(candidate.expires_at_ms),
        interruptible=bool(candidate.interruptible),
        semantic_kind=candidate.semantic_kind,
        target_ref=dict(candidate.target_ref),
        scene_identity=dict(candidate.scene_identity),
        observed_at_ms=int(candidate.observed_at_ms),
        deadline_at_monotonic_ms=int(candidate.deadline_at_monotonic_ms),
        confidence=float(candidate.confidence),
        retention_policy=candidate.retention_policy,
        arbitration_revision=arbitration_revision,
        min_utility=min_utility,
    )


def _candidate_channel(candidate: BehaviorIntentCandidate | ActiveIntent | None) -> str:
    if candidate is None or not isinstance(candidate.payload, Mapping):
        return ""
    return str(candidate.payload.get("decision_channel", "") or "").strip()


def _decision(
    candidate: BehaviorIntentCandidate,
    *,
    accepted: bool,
    reason: str,
    arbitration_outcome: str = "",
    wait_reason: str = "",
) -> CandidateDecision:
    resolved_outcome = arbitration_outcome or ("eligible" if accepted else "rejected")
    return CandidateDecision(
        candidate_id=candidate.candidate_id,
        intent_kind=candidate.intent_kind,
        accepted=accepted,
        reason=reason,
        stable_key=candidate.stable_key,
        priority=candidate.priority,
        utility=candidate.utility,
        deadline_at_monotonic_ms=candidate.deadline_at_monotonic_ms,
        confidence=candidate.confidence,
        target_identity=candidate.target_identity,
        arbitration_outcome=resolved_outcome,
        wait_reason=wait_reason,
        decision_channel=_candidate_channel(candidate),
    )


def _finalize_candidate_decisions(
    decisions: list[CandidateDecision],
    ordered: list[BehaviorIntentCandidate],
    *,
    outcome: str,
    winner_candidate_id: str = "",
    winner_priority: int = 0,
    winner_channel: str = "",
    kept_active_candidate_id: str = "",
) -> tuple[list[CandidateDecision], list[str], dict[str, list[str]]]:
    """Differentiate Selected vs Wait (with reason) vs Rejected cleanly.

    Preserves ``accepted=True`` on eligible candidates for wire compatibility,
    while guaranteeing only the actual winning candidate receives
    ``arbitration_outcome='selected'``. Non-selected eligible candidates receive
    ``arbitration_outcome='wait'`` and an explicit ``wait_reason`` so learning
    never penalizes queued/preempted candidates as failures.
    """

    ordered_by_id = {item.candidate_id: item for item in ordered}
    finalized: list[CandidateDecision] = []
    waiting_ids: list[str] = []
    channel_contention: dict[str, list[str]] = {}
    for item in ordered:
        ch = _candidate_channel(item)
        if ch:
            channel_contention.setdefault(ch, []).append(item.candidate_id)

    for dec in decisions:
        if not dec.accepted:
            finalized.append(dec)
            continue
        if outcome == "selected" and dec.candidate_id == winner_candidate_id:
            finalized.append(
                CandidateDecision(
                    candidate_id=dec.candidate_id,
                    intent_kind=dec.intent_kind,
                    accepted=True,
                    reason=dec.reason,
                    stable_key=dec.stable_key,
                    priority=dec.priority,
                    utility=dec.utility,
                    deadline_at_monotonic_ms=dec.deadline_at_monotonic_ms,
                    confidence=dec.confidence,
                    target_identity=dec.target_identity,
                    arbitration_outcome="selected",
                    wait_reason="",
                    decision_channel=dec.decision_channel,
                )
            )
            continue
        cand = ordered_by_id.get(dec.candidate_id)
        if outcome == "kept_active":
            w_reason = f"active_intent_kept:{kept_active_candidate_id}"
        elif outcome == "no_candidate":
            w_reason = "no_candidate_selected"
        elif winner_channel and dec.decision_channel and dec.decision_channel == winner_channel:
            w_reason = f"channel_conflict:{winner_channel}:{winner_candidate_id}"
        elif cand is not None and winner_priority > int(cand.priority):
            w_reason = f"preempted_by_priority:{winner_candidate_id}"
        else:
            w_reason = f"outranked_by:{winner_candidate_id}"
        waiting_ids.append(dec.candidate_id)
        finalized.append(
            CandidateDecision(
                candidate_id=dec.candidate_id,
                intent_kind=dec.intent_kind,
                accepted=True,
                reason=dec.reason,
                stable_key=dec.stable_key,
                priority=dec.priority,
                utility=dec.utility,
                deadline_at_monotonic_ms=dec.deadline_at_monotonic_ms,
                confidence=dec.confidence,
                target_identity=dec.target_identity,
                arbitration_outcome="wait",
                wait_reason=w_reason,
                decision_channel=dec.decision_channel,
            )
        )
    contended = {ch: cids for ch, cids in channel_contention.items() if len(cids) > 1}
    return finalized, waiting_ids, contended


def _active_requires_current_refresh(active: ActiveIntent) -> bool:
    return active.retention_policy in {
        RETENTION_TARGET_MUST_BE_PRESENT,
        RETENTION_REFRESH_REQUIRED_EACH_SCENE,
    }


def _scene_generation_matches(left: Any, right: Any) -> bool:
    a = normalize_scene_identity(left)
    b = normalize_scene_identity(right)
    keys = (
        "materialization_id",
        "source_generation",
        "backend_generation",
        "device_generation",
        "window_generation",
        "coordinate_space",
    )
    return all(a[key] == b[key] for key in keys)


def _active_refresh_clear_reason(
    active: ActiveIntent | None,
    *,
    current_scene_identity: Mapping[str, Any] | None,
    current_target_identities: set[str] | None,
    current_candidates: Iterable[BehaviorIntentCandidate],
) -> str:
    if active is None or not _active_requires_current_refresh(active):
        return ""
    if active.scene_identity and current_scene_identity and not _scene_generation_matches(
        active.scene_identity, current_scene_identity
    ):
        return "active_scene_generation_changed"
    if active.target_bound and current_target_identities is not None and active.target_identity not in current_target_identities:
        return "active_target_not_present"
    if active.retention_policy == RETENTION_REFRESH_REQUIRED_EACH_SCENE:
        refreshed = any(
            candidate.stable_key == active.stable_key
            or (
                candidate.target_identity
                and candidate.target_identity == active.target_identity
                and candidate.intent_kind == active.intent_kind
            )
            for candidate in current_candidates
        )
        if not refreshed:
            return "active_candidate_not_refreshed"
    return ""


def arbitrate_intent_candidates(
    candidates: Iterable[Any],
    *,
    now_ms: int = 0,
    scene_fresh: bool = True,
    current_active_intent: Any = None,
    terminal_goal_record: Any = None,
    current_scene_state: Any = None,
    current_scene_identity: Any = None,
    min_utility: float | None = None,
) -> IntentArbitrationResult:
    """Select exactly one semantic ActiveIntent without dispatching input.

    V0.2 keeps the existing pure decision architecture while adding target and
    generation admission, deadlines, deterministic confidence tie-breaking and
    an immutable arbitration revision for downstream dispatch admission.
    """

    parsed_min_utility, min_utility_err = _parse_optional_min_utility(min_utility)
    if min_utility_err:
        return IntentArbitrationResult(
            ok=False,
            outcome="failure",
            detail=f"{min_utility_err}: {min_utility!r}",
            diagnostics={"malformed_candidate_count": 0, "real_input": False},
        )

    inferred_identity = (
        normalize_scene_identity(current_scene_identity)
        if current_scene_identity not in (None, {})
        else scene_identity_from_scene_state(current_scene_state)
    )
    identity_available = scene_identity_complete(inferred_identity)
    target_identities = (
        _scene_target_identities(current_scene_state)
        if isinstance(current_scene_state, Mapping)
        else None
    )
    accepted: list[BehaviorIntentCandidate] = []
    decisions: list[CandidateDecision] = []
    malformed_count = 0
    for raw in list(candidates or []):
        try:
            candidate = normalize_intent_candidate(raw)
        except (TypeError, ValueError) as exc:
            malformed_count += 1
            decisions.append(CandidateDecision(
                candidate_id=str(raw.get("candidate_id", "<malformed>")) if isinstance(raw, dict) else "<malformed>",
                intent_kind=str(raw.get("intent_kind", "")) if isinstance(raw, dict) else "",
                accepted=False,
                reason=f"malformed_candidate:{type(exc).__name__}",
                stable_key="",
                priority=0,
                utility=0,
            ))
            continue
        reason = _candidate_rejection_reason(
            candidate,
            now_ms=now_ms,
            scene_fresh=scene_fresh,
            current_scene_identity=(inferred_identity if identity_available else None),
            current_target_identities=target_identities,
            min_utility=parsed_min_utility,
        )
        if reason:
            decisions.append(_decision(candidate, accepted=False, reason=reason))
        else:
            accepted.append(candidate)

    deduped: dict[str, BehaviorIntentCandidate] = {}
    for candidate in accepted:
        current = deduped.get(candidate.stable_key)
        if current is None or candidate.rank_key < current.rank_key:
            if current is not None:
                decisions.append(_decision(current, accepted=False, reason=f"deduped_by:{candidate.candidate_id}"))
            deduped[candidate.stable_key] = candidate
        else:
            decisions.append(_decision(candidate, accepted=False, reason=f"deduped_by:{current.candidate_id}"))

    ordered = sorted(deduped.values(), key=lambda item: item.rank_key)
    ordered_ids = [item.candidate_id for item in ordered]
    for candidate in ordered:
        decisions.append(_decision(candidate, accepted=True, reason="eligible"))

    try:
        active = normalize_active_intent(current_active_intent)
    except (TypeError, ValueError) as exc:
        return IntentArbitrationResult(
            ok=False,
            outcome="failure",
            candidate_decisions=decisions,
            ordered_candidate_ids=ordered_ids,
            detail=f"invalid current active intent: {type(exc).__name__}: {exc}",
            diagnostics={"malformed_candidate_count": malformed_count, "real_input": False},
        )

    if _active_expired(active, now_ms):
        active = None
    active_retired, retired_goal_id = _terminal_goal_retires_active(active, terminal_goal_record)
    if active_retired:
        active = None
    retirement_diagnostics = {
        "active_intent_retired_by_terminal_goal": bool(active_retired),
        "retired_goal_id": retired_goal_id,
    }
    active_refresh_clear_reason = _active_refresh_clear_reason(
        active,
        current_scene_identity=(inferred_identity if identity_available else None),
        current_target_identities=target_identities,
        current_candidates=ordered,
    )
    cleared_active_intent_id = active.intent_id if active is not None and active_refresh_clear_reason else ""
    if active_refresh_clear_reason:
        active = None
    refresh_diagnostics = {
        "active_intent_cleared_before_ranking": bool(active_refresh_clear_reason),
        "active_intent_clear_reason": active_refresh_clear_reason,
        "clear_reason": "target_not_refreshed" if active_refresh_clear_reason else "",
        "cleared_active_intent_id": cleared_active_intent_id,
    }

    if not scene_fresh:
        final_decisions, waiting_ids, contended = _finalize_candidate_decisions(
            decisions, ordered, outcome="no_candidate"
        )
        return IntentArbitrationResult(
            ok=True,
            outcome="no_candidate",
            invalidated_intent_id=cleared_active_intent_id,
            candidate_decisions=final_decisions,
            ordered_candidate_ids=ordered_ids,
            detail="scene state stale; active intent cleared and no candidate selected",
            diagnostics={
                "malformed_candidate_count": malformed_count,
                "real_input": False,
                **retirement_diagnostics,
                **refresh_diagnostics,
                "active_intent_cleared": active is not None or bool(cleared_active_intent_id),
                "clear_reason": "scene_state_stale",
                "waiting_candidate_ids": waiting_ids,
                "selected_decision_channel": "",
                "channel_contention": contended,
            },
        )

    if not ordered:
        if active is not None and _active_requires_current_refresh(active):
            return IntentArbitrationResult(
                ok=True,
                outcome="no_candidate",
                invalidated_intent_id=(cleared_active_intent_id or active.intent_id),
                candidate_decisions=decisions,
                ordered_candidate_ids=ordered_ids,
                detail="target-bound active intent was not refreshed by the current candidate set",
                diagnostics={
                    "malformed_candidate_count": malformed_count,
                    "real_input": False,
                    **retirement_diagnostics,
                    **refresh_diagnostics,
                    "active_intent_cleared": True,
                    "clear_reason": "target_not_refreshed",
                    "cleared_target_identity": active.target_identity,
                    "waiting_candidate_ids": [],
                    "selected_decision_channel": "",
                    "channel_contention": {},
                },
            )
        if active is not None:
            if parsed_min_utility is not None and float(active.utility) < parsed_min_utility:
                return IntentArbitrationResult(
                    ok=True,
                    outcome="no_candidate",
                    invalidated_intent_id=(cleared_active_intent_id or active.intent_id),
                    candidate_decisions=decisions,
                    ordered_candidate_ids=ordered_ids,
                    detail="persistent active intent utility fell below min_utility threshold",
                    diagnostics={
                        "malformed_candidate_count": malformed_count,
                        "real_input": False,
                        **retirement_diagnostics,
                        **refresh_diagnostics,
                        "active_intent_cleared": True,
                        "clear_reason": "active_utility_below_min_threshold",
                        "min_utility": parsed_min_utility,
                        "waiting_candidate_ids": [],
                        "selected_decision_channel": "",
                        "channel_contention": {},
                    },
                )
            return IntentArbitrationResult(
                ok=True,
                outcome="kept_active",
                active_intent=active,
                selected_candidate_id=active.candidate_id,
                arbitration_revision=active.arbitration_revision,
                candidate_decisions=decisions,
                ordered_candidate_ids=ordered_ids,
                detail="no eligible replacement candidate; persistent active intent kept",
                diagnostics={
                    "malformed_candidate_count": malformed_count,
                    "real_input": False,
                    **retirement_diagnostics,
                    **refresh_diagnostics,
                    "waiting_candidate_ids": [],
                    "selected_decision_channel": _candidate_channel(active),
                    "channel_contention": {},
                },
            )
        return IntentArbitrationResult(
            ok=True,
            outcome="no_candidate",
            invalidated_intent_id=cleared_active_intent_id,
            candidate_decisions=decisions,
            ordered_candidate_ids=ordered_ids,
            detail="no eligible intent candidate",
            diagnostics={
                "malformed_candidate_count": malformed_count,
                "real_input": False,
                **retirement_diagnostics,
                **refresh_diagnostics,
                "waiting_candidate_ids": [],
                "selected_decision_channel": "",
                "channel_contention": {},
            },
        )

    selected = ordered[0]
    selected_channel = _candidate_channel(selected)
    revision = _candidate_revision(
        now_ms=now_ms,
        ordered_candidate_ids=ordered_ids,
        scene_identity=(selected.scene_identity or inferred_identity),
        selected_candidate_id=selected.candidate_id,
    )
    selected_active = _candidate_to_active(
        selected,
        now_ms=now_ms,
        arbitration_revision=revision,
        min_utility=parsed_min_utility,
    )
    shared_diagnostics = {
        "malformed_candidate_count": malformed_count,
        "real_input": False,
        **retirement_diagnostics,
        **refresh_diagnostics,
        "scene_identity_admission_enabled": identity_available,
        "target_presence_admission_enabled": target_identities is not None,
        "deadline_ordering_enabled": True,
        "confidence_tie_break_enabled": True,
    }
    if active is None:
        final_decisions, waiting_ids, contended = _finalize_candidate_decisions(
            decisions,
            ordered,
            outcome="selected",
            winner_candidate_id=selected.candidate_id,
            winner_priority=selected.priority,
            winner_channel=selected_channel,
        )
        return IntentArbitrationResult(
            ok=True,
            outcome="selected",
            active_intent=selected_active,
            selected_candidate_id=selected.candidate_id,
            invalidated_intent_id=cleared_active_intent_id,
            arbitration_revision=revision,
            candidate_decisions=final_decisions,
            ordered_candidate_ids=ordered_ids,
            detail=f"selected {selected.intent_kind} candidate {selected.candidate_id}",
            diagnostics={
                **shared_diagnostics,
                "waiting_candidate_ids": waiting_ids,
                "selected_decision_channel": selected_channel,
                "channel_contention": contended,
            },
        )

    if selected.stable_key == active.stable_key:
        final_decisions, waiting_ids, contended = _finalize_candidate_decisions(
            decisions,
            ordered,
            outcome="selected",
            winner_candidate_id=selected.candidate_id,
            winner_priority=selected.priority,
            winner_channel=selected_channel,
        )
        return IntentArbitrationResult(
            ok=True,
            outcome="selected",
            active_intent=selected_active,
            selected_candidate_id=selected.candidate_id,
            arbitration_revision=revision,
            candidate_decisions=final_decisions,
            ordered_candidate_ids=ordered_ids,
            detail=f"refreshed active semantic goal with candidate {selected.candidate_id}",
            diagnostics={
                **shared_diagnostics,
                "active_refreshed": True,
                "waiting_candidate_ids": waiting_ids,
                "selected_decision_channel": selected_channel,
                "channel_contention": contended,
            },
        )

    selected_beats_active = selected.rank_key < active.rank_key
    if selected_beats_active and active.interruptible:
        final_decisions, waiting_ids, contended = _finalize_candidate_decisions(
            decisions,
            ordered,
            outcome="selected",
            winner_candidate_id=selected.candidate_id,
            winner_priority=selected.priority,
            winner_channel=selected_channel,
        )
        return IntentArbitrationResult(
            ok=True,
            outcome="selected",
            active_intent=selected_active,
            selected_candidate_id=selected.candidate_id,
            preempted_intent_id=active.intent_id,
            arbitration_revision=revision,
            candidate_decisions=final_decisions,
            ordered_candidate_ids=ordered_ids,
            detail=f"selected {selected.intent_kind}; preempted interruptible active intent {active.intent_id}",
            diagnostics={
                **shared_diagnostics,
                "preemption_required": True,
                "waiting_candidate_ids": waiting_ids,
                "selected_decision_channel": selected_channel,
                "channel_contention": contended,
            },
        )

    final_decisions, waiting_ids, contended = _finalize_candidate_decisions(
        decisions,
        ordered,
        outcome="kept_active",
        kept_active_candidate_id=active.candidate_id,
    )
    return IntentArbitrationResult(
        ok=True,
        outcome="kept_active",
        active_intent=active,
        selected_candidate_id=active.candidate_id,
        arbitration_revision=active.arbitration_revision,
        candidate_decisions=final_decisions,
        ordered_candidate_ids=ordered_ids,
        detail="current active intent kept; replacement did not outrank or active intent is non-interruptible",
        diagnostics={
            **shared_diagnostics,
            "waiting_candidate_ids": waiting_ids,
            "selected_decision_channel": _candidate_channel(active),
            "channel_contention": contended,
        },
    )


__all__ = [
    "ACTIVE_INTENT_SCHEMA",
    "ACTIVE_INTENT_SCHEMA_V1",
    "INTENT_ARBITER_OP",
    "INTENT_ARBITRATION_CONTRACT",
    "INTENT_ARBITRATION_RESULT_SCHEMA",
    "INTENT_CANDIDATE_SCHEMA",
    "INTENT_CANDIDATE_SCHEMA_V1",
    "INTENT_RETENTION_POLICIES",
    "RETENTION_ALLOW_TEMPORARILY_LOST",
    "RETENTION_PERSISTENT_UNTIL_TERMINAL",
    "RETENTION_REFRESH_REQUIRED_EACH_SCENE",
    "RETENTION_TARGET_MUST_BE_PRESENT",
    "ActiveIntent",
    "BehaviorIntentCandidate",
    "CandidateDecision",
    "IntentArbitrationResult",
    "arbitrate_intent_candidates",
    "intent_candidate_outranks",
    "intent_candidate_rank_key",
    "normalize_active_intent",
    "normalize_intent_candidate",
    "normalize_scene_identity",
    "scene_identity_complete",
    "scene_identity_from_scene_state",
    "scene_identity_matches",
]
