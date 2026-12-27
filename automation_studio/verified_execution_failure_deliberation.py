from __future__ import annotations

"""RA1 verified execution-failure deliberation activation.

RA1 consumes *already-finished* canonical product evidence only: ProductRunTrace,
receipt/result summaries, a fresh SceneState, and host-approved detached visual artifact
metadata.  It never owns execution.  Repeated equivalent verified failures are required
before a bounded D3 model-free deliberation is allowed to form an alternate capability /
plan candidate.

The slice is deliberately post-run and reference-only:

    completed canonical product run evidence
      -> verified failure projection
      -> repeated-failure gate (distinct run + strictly newer scene)
      -> fresh process-local CognitiveState
      -> D2/D3 bounded deliberation over Registry + Strategy snapshot
      -> alternate candidate only

No Runner, RuntimePlan, Controller, InputOwnership, Arbiter submission, model call,
External-Agent call, automatic retry, or Strategy/LearnedCapability write is performed.
"""

from collections import deque
from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence

from automation_studio.cognitive_state import (
    CognitiveBelief,
    CognitiveBudgetSnapshot,
    CognitiveConfidenceSummary,
    CognitiveRejectedCandidateRef,
    create_cognitive_state,
)
from automation_studio.deliberation_operation_scheduler import DeliberationBudget
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryMatch,
    LearnedCapabilityRegistryQuery,
    LearnedCapabilityRegistryResult,
)
from automation_studio.model_free_deliberation import (
    CapabilityRegistryReadPort,
    DeliberationIntentCandidateRef,
    ModelFreeDeliberationLoop,
    ModelFreeDeliberationResult,
)
from automation_studio.product_run_trace import ProductRunFailureCause, ProductRunTrace
from automation_studio.resident_visual_context import (
    RESIDENT_VISUAL_ARTIFACT_SCHEMA,
    RESIDENT_VISUAL_CONTEXT_CONTRACT,
)
from automation_studio.scene_state_source import compare_scene_state_recency


RA1_SCHEMA = "verified_execution_failure_deliberation_v0_1"
RA1_CONTRACT = (
    "repeated_verified_canonical_failure_fresh_scene_approved_visual_evidence_"
    "bounded_alternate_candidate_no_execution_authority_v0_1"
)
RA1_VERIFIED_FAILURE_SCHEMA = "verified_execution_failure_evidence_v0_1"
RA1_VERIFIED_FAILURE_CONTRACT = (
    "canonical_receipt_trace_result_fresh_scene_detached_visual_reference_only_v0_1"
)
RA1_GATE_SCHEMA = "repeated_verified_failure_gate_v0_1"

EXPECTED_CANONICAL_RECEIPT_SCHEMA = "canonical_product_run_service_v0_1"
EXPECTED_CANONICAL_RECEIPT_CONTRACT = (
    "saved_blueprint_standard_compiler_unique_runner_single_product_run_identity_v0_1"
)

RA1_EXECUTION_AUTHORITY = False
RA1_RUNTIME_PLAN_AUTHORITY = False
RA1_INPUT_AUTHORITY = False
RA1_ARBITER_SUBMISSION_PRESENT = False
RA1_MODEL_REASONING_AUTOMATIC = False
RA1_EXTERNAL_ADVICE_AUTOMATIC = False
RA1_STRATEGY_MEMORY_WRITE_AUTHORITY = False
RA1_LEARNED_CAPABILITY_WRITE_AUTHORITY = False
RA1_BACKGROUND_THREAD_PRESENT = False

MAX_APPROVED_VISUAL_EVIDENCE = 4
MAX_FAILURE_STREAK = 8
DEFAULT_REQUIRED_REPETITIONS = 2


class VerifiedExecutionFailureDeliberationError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _identifier(value: Any, *, code: str) -> str:
    text = _stable_text(value)
    if not text or len(text) > 512 or any(ord(ch) < 32 for ch in text):
        raise VerifiedExecutionFailureDeliberationError(code)
    return text


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha_ref(prefix: str, value: Any) -> str:
    return f"{prefix}:sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise VerifiedExecutionFailureDeliberationError(code)
    return dict(value)


def _summary_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, (tuple, list)):
        try:
            return {str(key): item for key, item in value}
        except Exception as exc:  # pragma: no cover - defensive fail closed
            raise VerifiedExecutionFailureDeliberationError("RA1_RESULT_SUMMARY_INVALID") from exc
    raise VerifiedExecutionFailureDeliberationError("RA1_RESULT_SUMMARY_INVALID")


def _scene_order_projection(scene_state: Mapping[str, Any]) -> dict[str, Any]:
    scene = dict(scene_state)
    perception = dict(scene.get("perception") or {}) if isinstance(scene.get("perception"), Mapping) else {}
    manifest = dict(perception.get("frame_manifest") or {}) if isinstance(perception.get("frame_manifest"), Mapping) else {}
    return {
        "frame_id": _stable_text(scene.get("frame_id") or manifest.get("frame_id")),
        "materialization_id": _stable_text(manifest.get("materialization_id")),
        "source_generation": int(manifest.get("source_generation") or 0),
        "backend_generation": int(manifest.get("backend_generation") or 0),
        "device_generation": int(manifest.get("device_generation") or 0),
        "window_generation": int(manifest.get("window_generation") or 0),
        "coordinate_space": _stable_text(scene.get("coordinate_space") or manifest.get("coordinate_space")),
        "captured_at_monotonic": float(manifest.get("captured_at_monotonic") or 0.0),
        "observed_at_ms": float(scene.get("observed_at_ms") or 0.0),
        "fresh": scene.get("fresh") is True,
    }


def _scene_ref(scene_state: Mapping[str, Any]) -> str:
    projection = _scene_order_projection(scene_state)
    if not projection["fresh"]:
        raise VerifiedExecutionFailureDeliberationError("RA1_FRESH_SCENE_STATE_REQUIRED")
    if not (
        projection["frame_id"]
        or projection["materialization_id"]
        or projection["captured_at_monotonic"] > 0
        or projection["observed_at_ms"] > 0
    ):
        raise VerifiedExecutionFailureDeliberationError("RA1_SCENE_IDENTITY_OR_ORDER_FACT_REQUIRED")
    return _sha_ref("scene-state", projection)


def _validate_visual_artifact(
    raw: Any,
    *,
    scene_state: Mapping[str, Any],
) -> "ApprovedVisualEvidenceRef":
    data = _mapping(raw, code="RA1_VISUAL_ARTIFACT_OBJECT_REQUIRED")
    if _stable_text(data.get("schema")) != RESIDENT_VISUAL_ARTIFACT_SCHEMA:
        raise VerifiedExecutionFailureDeliberationError("RA1_VISUAL_ARTIFACT_SCHEMA_UNSUPPORTED")
    if _stable_text(data.get("contract")) != RESIDENT_VISUAL_CONTEXT_CONTRACT:
        raise VerifiedExecutionFailureDeliberationError("RA1_VISUAL_ARTIFACT_CONTRACT_UNSUPPORTED")
    if data.get("ephemeral") is not True or data.get("durable_memory") is not False:
        raise VerifiedExecutionFailureDeliberationError("RA1_VISUAL_ARTIFACT_DURABILITY_INVALID")
    forbidden_true = (
        "raw_pixel_payload_in_control_response",
        "framelease_persisted",
        "live_capture_state_persisted",
        "second_capture_producer",
        "model_invoked",
        "execution_authority",
        "input_authority",
        "shell_authority",
    )
    if any(data.get(key) is not False for key in forbidden_true):
        raise VerifiedExecutionFailureDeliberationError("RA1_VISUAL_ARTIFACT_AUTHORITY_OR_RAW_PAYLOAD_INVALID")

    artifact_id = _identifier(data.get("artifact_id"), code="RA1_VISUAL_ARTIFACT_ID_INVALID")
    digest = _identifier(data.get("sha256"), code="RA1_VISUAL_ARTIFACT_HASH_INVALID")
    if len(digest) != 64 or any(ch not in "0123456789abcdefABCDEF" for ch in digest):
        raise VerifiedExecutionFailureDeliberationError("RA1_VISUAL_ARTIFACT_HASH_INVALID")
    role = _identifier(data.get("role"), code="RA1_VISUAL_ARTIFACT_ROLE_INVALID")
    manifest = _mapping(data.get("source_frame_manifest") or {}, code="RA1_VISUAL_FRAME_MANIFEST_INVALID")
    scene_projection = _scene_order_projection(scene_state)
    comparable = 0
    for key in (
        "frame_id",
        "materialization_id",
        "source_generation",
        "backend_generation",
        "device_generation",
        "window_generation",
        "coordinate_space",
    ):
        left = scene_projection.get(key)
        right = manifest.get(key)
        if left not in (None, "", 0) and right not in (None, "", 0):
            comparable += 1
            if str(left) != str(right):
                raise VerifiedExecutionFailureDeliberationError("RA1_VISUAL_ARTIFACT_SCENE_IDENTITY_MISMATCH")
    if comparable == 0:
        raise VerifiedExecutionFailureDeliberationError("RA1_VISUAL_ARTIFACT_SCENE_IDENTITY_UNPROVEN")
    return ApprovedVisualEvidenceRef(
        evidence_ref=f"approved-visual:{artifact_id}:sha256:{digest.lower()}",
        artifact_id=artifact_id,
        sha256=digest.lower(),
        role=role,
    )


def _primary_failure(trace: ProductRunTrace) -> ProductRunFailureCause:
    if not isinstance(trace, ProductRunTrace):
        raise VerifiedExecutionFailureDeliberationError("RA1_PRODUCT_RUN_TRACE_REQUIRED")
    terminal = trace.terminal_explanation
    if not trace.terminal:
        raise VerifiedExecutionFailureDeliberationError("RA1_TERMINAL_PRODUCT_RUN_TRACE_REQUIRED")
    if terminal.classification != "runner_failure":
        raise VerifiedExecutionFailureDeliberationError("RA1_VERIFIED_RUNNER_FAILURE_REQUIRED")
    if _stable_text(terminal.terminal_state).upper() != "FAILED":
        raise VerifiedExecutionFailureDeliberationError("RA1_FAILED_TERMINAL_STATE_REQUIRED")
    if not trace.failure_chain:
        raise VerifiedExecutionFailureDeliberationError("RA1_FAILURE_CAUSE_CHAIN_REQUIRED")
    if trace.truncated:
        raise VerifiedExecutionFailureDeliberationError("RA1_TRUNCATED_FAILURE_TRACE_REJECTED")
    if terminal.primary_cause_sequence is None:
        raise VerifiedExecutionFailureDeliberationError("RA1_PRIMARY_FAILURE_CAUSE_REQUIRED")
    by_sequence = {item.sequence: item for item in trace.failure_chain}
    cause = by_sequence.get(terminal.primary_cause_sequence)
    if cause is None:
        cause = trace.failure_chain[-1]
    return cause


@dataclass(frozen=True, slots=True)
class ApprovedVisualEvidenceRef:
    evidence_ref: str
    artifact_id: str
    sha256: str
    role: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_ref": self.evidence_ref,
            "artifact_id": self.artifact_id,
            "sha256": self.sha256,
            "role": self.role,
            "approved": True,
            "reference_only": True,
            "raw_pixels_present": False,
            "execution_authority": False,
        }


@dataclass(frozen=True, slots=True)
class VerifiedExecutionFailureEvidence:
    run_id: str
    goal_ref: str
    attempted_capability_id: str
    attempted_capability_ref: str
    attempt_binding_ref: str
    failure_fingerprint: str
    failure_kind: str
    failure_event: str
    failure_reason: str
    terminal_reason: str
    receipt_ref: str
    result_ref: str
    trace_ref: str
    scene_state_ref: str
    scene_order_projection: Mapping[str, Any]
    approved_visual_evidence: tuple[ApprovedVisualEvidenceRef, ...]
    evidence_refs: tuple[str, ...]
    schema: str = RA1_VERIFIED_FAILURE_SCHEMA
    contract: str = RA1_VERIFIED_FAILURE_CONTRACT
    verified: bool = True
    reference_only: bool = True
    execution_authority: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "run_id": self.run_id,
            "goal_ref": self.goal_ref,
            "attempted_capability_id": self.attempted_capability_id,
            "attempted_capability_ref": self.attempted_capability_ref,
            "attempt_binding_ref": self.attempt_binding_ref,
            "failure_fingerprint": self.failure_fingerprint,
            "failure_kind": self.failure_kind,
            "failure_event": self.failure_event,
            "failure_reason": self.failure_reason,
            "terminal_reason": self.terminal_reason,
            "receipt_ref": self.receipt_ref,
            "result_ref": self.result_ref,
            "trace_ref": self.trace_ref,
            "scene_state_ref": self.scene_state_ref,
            "scene_order_projection": dict(self.scene_order_projection),
            "approved_visual_evidence": [item.to_dict() for item in self.approved_visual_evidence],
            "evidence_refs": list(self.evidence_refs),
            "verified": True,
            "reference_only": True,
            "execution_authority": False,
        }


@dataclass(frozen=True, slots=True)
class RepeatedVerifiedFailureGateResult:
    triggered: bool
    reason_code: str
    failure_fingerprint: str
    streak_count: int
    required_repetitions: int
    distinct_run_ids: tuple[str, ...]
    newest_run_id: str
    schema: str = RA1_GATE_SCHEMA
    execution_authority: bool = False


@dataclass(frozen=True, slots=True)
class VerifiedFailureDeliberationResult:
    ok: bool
    terminal_reason: str
    gate: RepeatedVerifiedFailureGateResult
    failure_evidence: VerifiedExecutionFailureEvidence
    model_free_result: ModelFreeDeliberationResult | None
    alternate_intent_candidate: DeliberationIntentCandidateRef | None
    failed_capability_excluded: bool
    schema: str = RA1_SCHEMA
    contract: str = RA1_CONTRACT
    candidate_only: bool = True
    execution_authority: bool = False
    runtime_plan_created: bool = False
    input_authority: bool = False
    arbiter_submission: bool = False
    model_reasoning_used: bool = False
    external_advice_used: bool = False
    automatic_retry: bool = False
    background_thread_present: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "terminal_reason": self.terminal_reason,
            "gate": {
                "schema": self.gate.schema,
                "triggered": self.gate.triggered,
                "reason_code": self.gate.reason_code,
                "failure_fingerprint": self.gate.failure_fingerprint,
                "streak_count": self.gate.streak_count,
                "required_repetitions": self.gate.required_repetitions,
                "distinct_run_ids": list(self.gate.distinct_run_ids),
                "newest_run_id": self.gate.newest_run_id,
                "execution_authority": False,
            },
            "failure_evidence": self.failure_evidence.to_dict(),
            "model_free_result": self.model_free_result.to_dict() if self.model_free_result is not None else None,
            "alternate_intent_candidate": (
                self.alternate_intent_candidate.to_dict() if self.alternate_intent_candidate is not None else None
            ),
            "failed_capability_excluded": bool(self.failed_capability_excluded),
            "candidate_only": True,
            "execution_authority": False,
            "runtime_plan_created": False,
            "input_authority": False,
            "arbiter_submission": False,
            "model_reasoning_used": False,
            "external_advice_used": False,
            "automatic_retry": False,
            "background_thread_present": False,
        }


def _capability_identity_from_ref(value: Any, *, code: str) -> tuple[str, str]:
    text = _identifier(value, code=code)
    for prefix in ("capability:", "learned-capability:"):
        if text.startswith(prefix):
            payload = text[len(prefix):]
            capability_id, sep, revision = payload.rpartition("@")
            capability_id = _stable_text(capability_id)
            revision = _stable_text(revision)
            if sep and capability_id and revision:
                return capability_id, revision
            break
    raise VerifiedExecutionFailureDeliberationError(code)


def project_verified_execution_failure(
    *,
    receipt: Mapping[str, Any],
    run_trace: ProductRunTrace,
    result_summary: Any,
    scene_state: Mapping[str, Any],
    visual_artifacts: Sequence[Mapping[str, Any]],
    goal_ref: str,
    attempted_capability_id: str,
    attempted_capability_ref: str,
    attempt_binding_ref: str,
) -> VerifiedExecutionFailureEvidence:
    receipt_data = _mapping(receipt, code="RA1_CANONICAL_RECEIPT_OBJECT_REQUIRED")
    if _stable_text(receipt_data.get("schema")) != EXPECTED_CANONICAL_RECEIPT_SCHEMA:
        raise VerifiedExecutionFailureDeliberationError("RA1_CANONICAL_RECEIPT_SCHEMA_UNSUPPORTED")
    if _stable_text(receipt_data.get("contract")) != EXPECTED_CANONICAL_RECEIPT_CONTRACT:
        raise VerifiedExecutionFailureDeliberationError("RA1_CANONICAL_RECEIPT_CONTRACT_UNSUPPORTED")
    if receipt_data.get("ok") is not False:
        raise VerifiedExecutionFailureDeliberationError("RA1_FAILED_CANONICAL_RECEIPT_REQUIRED")
    if receipt_data.get("runner_started") is not True:
        raise VerifiedExecutionFailureDeliberationError("RA1_RUNNER_STARTED_FAILURE_REQUIRED")
    if receipt_data.get("standard_compiler") is not True or receipt_data.get("unique_runner") is not True:
        raise VerifiedExecutionFailureDeliberationError("RA1_CANONICAL_PRODUCT_PATH_REQUIRED")
    if receipt_data.get("second_runner") is not False:
        raise VerifiedExecutionFailureDeliberationError("RA1_SECOND_RUNNER_FORBIDDEN")
    if receipt_data.get("identity_match") is not True:
        raise VerifiedExecutionFailureDeliberationError("RA1_RUN_IDENTITY_MATCH_REQUIRED")

    trace = run_trace
    cause = _primary_failure(trace)
    run_id = _identifier(receipt_data.get("run_id"), code="RA1_RUN_ID_INVALID")
    if run_id != trace.run_id:
        raise VerifiedExecutionFailureDeliberationError("RA1_RECEIPT_TRACE_RUN_ID_MISMATCH")
    terminal_reason = _identifier(receipt_data.get("terminal_reason"), code="RA1_TERMINAL_REASON_INVALID")
    result_data = _summary_mapping(result_summary)
    if not result_data:
        raise VerifiedExecutionFailureDeliberationError("RA1_RESULT_SUMMARY_REQUIRED")
    if _stable_text(result_data.get("run_id")) and _stable_text(result_data.get("run_id")) != run_id:
        raise VerifiedExecutionFailureDeliberationError("RA1_RESULT_RUN_ID_MISMATCH")
    if result_data.get("ok") is not False:
        raise VerifiedExecutionFailureDeliberationError("RA1_FAILED_RESULT_SUMMARY_REQUIRED")

    scene_data = _mapping(scene_state, code="RA1_SCENE_STATE_OBJECT_REQUIRED")
    scene_state_ref = _scene_ref(scene_data)
    if not isinstance(visual_artifacts, (list, tuple)) or not visual_artifacts:
        raise VerifiedExecutionFailureDeliberationError("RA1_APPROVED_VISUAL_EVIDENCE_REQUIRED")
    if len(visual_artifacts) > MAX_APPROVED_VISUAL_EVIDENCE:
        raise VerifiedExecutionFailureDeliberationError("RA1_APPROVED_VISUAL_EVIDENCE_LIMIT")
    approved = tuple(_validate_visual_artifact(item, scene_state=scene_data) for item in visual_artifacts)

    goal = _identifier(goal_ref, code="RA1_GOAL_REF_INVALID")
    capability_id = _identifier(attempted_capability_id, code="RA1_ATTEMPTED_CAPABILITY_ID_INVALID")
    capability_ref = _identifier(attempted_capability_ref, code="RA1_ATTEMPTED_CAPABILITY_REF_INVALID")
    binding_ref = _identifier(attempt_binding_ref, code="RA1_ATTEMPT_BINDING_REF_INVALID")
    capability_ref_id, _capability_ref_revision = _capability_identity_from_ref(
        capability_ref, code="RA1_ATTEMPTED_CAPABILITY_REF_INVALID"
    )
    if capability_ref_id != capability_id:
        raise VerifiedExecutionFailureDeliberationError("RA1_ATTEMPTED_CAPABILITY_REF_ID_MISMATCH")
    failure_semantic = {
        "goal_ref": goal,
        "attempted_capability_id": capability_id,
        "attempted_capability_ref": capability_ref,
        "attempt_binding_ref": binding_ref,
        "failure_kind": _stable_text(cause.kind),
        "failure_event": _stable_text(cause.event),
        "failure_reason": _stable_text(cause.reason),
        "terminal_classification": trace.terminal_explanation.classification,
        "terminal_reason": terminal_reason,
    }
    fingerprint = _sha_ref("verified-failure", failure_semantic)
    receipt_ref = _sha_ref(
        "canonical-receipt",
        {
            key: receipt_data.get(key)
            for key in (
                "run_id",
                "ok",
                "phase",
                "run_state",
                "terminal_reason",
                "runner_started",
                "runner_run_id",
                "identity_match",
                "standard_compiler",
                "unique_runner",
                "second_runner",
            )
        },
    )
    result_ref = _sha_ref("canonical-result", result_data)
    trace_ref = _sha_ref(
        "product-run-trace",
        {
            "run_id": trace.run_id,
            "revision": trace.revision,
            "terminal_explanation": trace.terminal_explanation.to_dict(),
            "failure_chain": [item.to_dict() for item in trace.failure_chain],
            "truncated": trace.truncated,
        },
    )
    evidence_refs = (
        receipt_ref,
        result_ref,
        trace_ref,
        scene_state_ref,
        *(item.evidence_ref for item in approved),
        binding_ref,
    )
    return VerifiedExecutionFailureEvidence(
        run_id=run_id,
        goal_ref=goal,
        attempted_capability_id=capability_id,
        attempted_capability_ref=capability_ref,
        attempt_binding_ref=binding_ref,
        failure_fingerprint=fingerprint,
        failure_kind=_stable_text(cause.kind),
        failure_event=_stable_text(cause.event),
        failure_reason=_stable_text(cause.reason),
        terminal_reason=terminal_reason,
        receipt_ref=receipt_ref,
        result_ref=result_ref,
        trace_ref=trace_ref,
        scene_state_ref=scene_state_ref,
        scene_order_projection=_scene_order_projection(scene_data),
        approved_visual_evidence=approved,
        evidence_refs=tuple(evidence_refs),
    )


class RepeatedVerifiedFailureGate:
    """Bounded process-local consecutive repeated-failure gate.

    Equivalent failures must come from distinct run_ids and a strictly newer SceneState.
    A different fingerprint starts a fresh streak instead of accumulating stale history.
    """

    execution_authority = False
    durable = False
    background_thread_present = False

    def __init__(self, *, required_repetitions: int = DEFAULT_REQUIRED_REPETITIONS) -> None:
        if isinstance(required_repetitions, bool) or not isinstance(required_repetitions, int):
            raise VerifiedExecutionFailureDeliberationError("RA1_REPETITION_COUNT_INVALID")
        if required_repetitions < 2 or required_repetitions > MAX_FAILURE_STREAK:
            raise VerifiedExecutionFailureDeliberationError("RA1_REPETITION_COUNT_INVALID")
        self._required = int(required_repetitions)
        self._fingerprint = ""
        self._streak: deque[VerifiedExecutionFailureEvidence] = deque(maxlen=MAX_FAILURE_STREAK)

    def observe(self, evidence: VerifiedExecutionFailureEvidence) -> RepeatedVerifiedFailureGateResult:
        if not isinstance(evidence, VerifiedExecutionFailureEvidence) or not evidence.verified:
            raise VerifiedExecutionFailureDeliberationError("RA1_VERIFIED_FAILURE_EVIDENCE_REQUIRED")
        if evidence.failure_fingerprint != self._fingerprint:
            self._fingerprint = evidence.failure_fingerprint
            self._streak.clear()
            self._streak.append(evidence)
            return self._result("FIRST_VERIFIED_FAILURE")

        if any(item.run_id == evidence.run_id for item in self._streak):
            return self._result("DUPLICATE_RUN_IGNORED")
        previous = self._streak[-1]
        recency = compare_scene_state_recency(
            _scene_state_from_projection(previous.scene_order_projection),
            _scene_state_from_projection(evidence.scene_order_projection),
        )
        if not recency.is_newer:
            raise VerifiedExecutionFailureDeliberationError(
                "RA1_REPEATED_FAILURE_SCENE_NOT_STRICTLY_NEWER:" + recency.reason
            )
        self._streak.append(evidence)
        return self._result("REPEATED_VERIFIED_FAILURE" if len(self._streak) >= self._required else "VERIFIED_FAILURE_STREAK_GROWING")

    def _result(self, reason: str) -> RepeatedVerifiedFailureGateResult:
        runs = tuple(item.run_id for item in self._streak)
        return RepeatedVerifiedFailureGateResult(
            triggered=len(self._streak) >= self._required,
            reason_code=reason,
            failure_fingerprint=self._fingerprint,
            streak_count=len(self._streak),
            required_repetitions=self._required,
            distinct_run_ids=runs,
            newest_run_id=runs[-1] if runs else "",
        )


def _scene_state_from_projection(projection: Mapping[str, Any]) -> dict[str, Any]:
    p = dict(projection)
    manifest = {
        "frame_id": p.get("frame_id", ""),
        "materialization_id": p.get("materialization_id", ""),
        "source_generation": p.get("source_generation", 0),
        "backend_generation": p.get("backend_generation", 0),
        "device_generation": p.get("device_generation", 0),
        "window_generation": p.get("window_generation", 0),
        "coordinate_space": p.get("coordinate_space", ""),
        "captured_at_monotonic": p.get("captured_at_monotonic", 0.0),
    }
    return {
        "frame_id": p.get("frame_id", ""),
        "coordinate_space": p.get("coordinate_space", ""),
        "observed_at_ms": p.get("observed_at_ms", 0.0),
        "fresh": p.get("fresh") is True,
        "perception": {"frame_manifest": manifest},
    }


class _FailureExcludingRegistry:
    """Read-only Registry projection that prevents unchanged retry of failed capability."""

    def __init__(self, inner: CapabilityRegistryReadPort, *, excluded_capability_ids: Iterable[str]) -> None:
        self._inner = inner
        self._excluded = frozenset(_stable_text(item) for item in excluded_capability_ids if _stable_text(item))
        self.last_filtered_count = 0

    def query(self, query: LearnedCapabilityRegistryQuery, *, ensure_current: bool = True) -> LearnedCapabilityRegistryResult:
        result = self._inner.query(query, ensure_current=ensure_current)
        if not isinstance(result, LearnedCapabilityRegistryResult):
            raise VerifiedExecutionFailureDeliberationError("RA1_CAPABILITY_REGISTRY_RESULT_INVALID")
        kept: list[LearnedCapabilityRegistryMatch] = []
        filtered = 0
        for match in result.matches:
            if match.entry.capability_id in self._excluded:
                filtered += 1
            else:
                kept.append(match)
        self.last_filtered_count = filtered
        return LearnedCapabilityRegistryResult(
            query_id=result.query_id,
            registry_revision=result.registry_revision,
            matches=tuple(kept),
            legacy_unindexed_paths=result.legacy_unindexed_paths,
        )


class VerifiedExecutionFailureDeliberator:
    """Turn repeated verified product failures into one bounded alternate candidate."""

    execution_authority = False
    runtime_plan_authority = False
    input_authority = False
    arbiter_submission = False
    model_reasoning_automatic = False
    external_advice_automatic = False
    background_thread_present = False

    def __init__(
        self,
        *,
        capability_registry: CapabilityRegistryReadPort,
        strategy_snapshot_provider: Callable[[], Mapping[str, Any]],
        required_repetitions: int = DEFAULT_REQUIRED_REPETITIONS,
    ) -> None:
        if not hasattr(capability_registry, "query"):
            raise VerifiedExecutionFailureDeliberationError("RA1_CAPABILITY_REGISTRY_REQUIRED")
        if not callable(strategy_snapshot_provider):
            raise VerifiedExecutionFailureDeliberationError("RA1_STRATEGY_SNAPSHOT_PROVIDER_REQUIRED")
        self._registry = capability_registry
        self._strategy_snapshot_provider = strategy_snapshot_provider
        self._gate = RepeatedVerifiedFailureGate(required_repetitions=required_repetitions)

    def observe_and_deliberate(
        self,
        *,
        failure_evidence: VerifiedExecutionFailureEvidence,
        capability_query: LearnedCapabilityRegistryQuery,
        cancel_requested: Callable[[], bool] | None = None,
        monotonic_ms: Callable[[], int] | None = None,
        self_id: str = "koyori.local",
        user_scope_id: str = "local_owner",
    ) -> VerifiedFailureDeliberationResult:
        if not isinstance(capability_query, LearnedCapabilityRegistryQuery):
            raise VerifiedExecutionFailureDeliberationError("RA1_CAPABILITY_QUERY_REQUIRED")
        gate = self._gate.observe(failure_evidence)
        if not gate.triggered:
            return VerifiedFailureDeliberationResult(
                ok=True,
                terminal_reason="WAITING_FOR_REPEATED_VERIFIED_FAILURE",
                gate=gate,
                failure_evidence=failure_evidence,
                model_free_result=None,
                alternate_intent_candidate=None,
                failed_capability_excluded=False,
            )

        failure_streak_ref = (
            f"verified-failure-streak:{failure_evidence.failure_fingerprint}:count:{gate.streak_count}"
        )
        evidence_refs = tuple(dict.fromkeys((*failure_evidence.evidence_refs, failure_streak_ref)))
        rejected_failed = CognitiveRejectedCandidateRef(
            candidate_id=f"failed-capability:{failure_evidence.attempted_capability_id}",
            candidate_kind="CAPABILITY",
            reason_code="REPEATED_VERIFIED_EXECUTION_FAILURE",
            evidence_refs=evidence_refs[:16],
        )
        belief = CognitiveBelief(
            belief_id="belief.repeated_verified_execution_failure",
            proposition=(
                "The previously attempted capability has repeatedly produced an equivalent "
                "verified execution failure and must not be retried unchanged in this deliberation."
            ),
            confidence=1.0,
            supporting_evidence_refs=evidence_refs[:16],
            conflicting_evidence_refs=(),
            freshness="FRESH",
            source_kind="RA1_VERIFIED_FAILURE_GATE",
            source_ref=failure_streak_ref,
        )
        state = create_cognitive_state(
            goal_ref=failure_evidence.goal_ref,
            root_request_id=f"ra1:{failure_evidence.goal_ref}",
            self_id=self_id,
            user_scope_id=user_scope_id,
            beliefs=(belief,),
            evidence_refs=evidence_refs,
            rejected_candidates=(rejected_failed,),
            confidence_summary=CognitiveConfidenceSummary(
                overall_confidence=1.0,
                evidence_coverage=1.0,
            ),
            budget=CognitiveBudgetSnapshot(),
        )
        filtered_registry = _FailureExcludingRegistry(
            self._registry,
            excluded_capability_ids=(failure_evidence.attempted_capability_id,),
        )
        loop = ModelFreeDeliberationLoop(
            initial_state=state,
            budget=DeliberationBudget(
                max_cycles=5,
                wall_clock_ms=10_000,
                max_memory_queries=1,
                max_capability_queries=1,
                max_model_calls=0,
                max_external_consults=0,
                max_observation_requests=0,
            ),
            capability_registry=filtered_registry,
            capability_query=capability_query,
            strategy_snapshot_provider=self._strategy_snapshot_provider,
            cancel_requested=cancel_requested,
            monotonic_ms=monotonic_ms,
        )
        model_free = loop.run()
        candidate = model_free.intent_candidate
        if candidate is None:
            terminal = "NO_ALTERNATE_CAPABILITY" if model_free.terminal_reason == "NO_ACTION" else model_free.terminal_reason
            return VerifiedFailureDeliberationResult(
                ok=model_free.ok,
                terminal_reason=terminal,
                gate=gate,
                failure_evidence=failure_evidence,
                model_free_result=model_free,
                alternate_intent_candidate=None,
                failed_capability_excluded=filtered_registry.last_filtered_count > 0,
            )
        candidate_capability_id, _candidate_revision = _capability_identity_from_ref(
            candidate.capability_ref, code="RA1_ALTERNATE_CAPABILITY_REF_INVALID"
        )
        if candidate_capability_id == failure_evidence.attempted_capability_id:
            raise VerifiedExecutionFailureDeliberationError("RA1_FAILED_CAPABILITY_RESELECTED")
        return VerifiedFailureDeliberationResult(
            ok=model_free.ok,
            terminal_reason="ALTERNATE_CANDIDATE_AVAILABLE" if model_free.ok else model_free.terminal_reason,
            gate=gate,
            failure_evidence=failure_evidence,
            model_free_result=model_free,
            alternate_intent_candidate=candidate,
            failed_capability_excluded=filtered_registry.last_filtered_count > 0,
        )


__all__ = [
    "RA1_SCHEMA",
    "RA1_CONTRACT",
    "RA1_VERIFIED_FAILURE_SCHEMA",
    "RA1_VERIFIED_FAILURE_CONTRACT",
    "RA1_GATE_SCHEMA",
    "RA1_EXECUTION_AUTHORITY",
    "RA1_RUNTIME_PLAN_AUTHORITY",
    "RA1_INPUT_AUTHORITY",
    "RA1_ARBITER_SUBMISSION_PRESENT",
    "RA1_MODEL_REASONING_AUTOMATIC",
    "RA1_EXTERNAL_ADVICE_AUTOMATIC",
    "RA1_STRATEGY_MEMORY_WRITE_AUTHORITY",
    "RA1_LEARNED_CAPABILITY_WRITE_AUTHORITY",
    "RA1_BACKGROUND_THREAD_PRESENT",
    "ApprovedVisualEvidenceRef",
    "VerifiedExecutionFailureEvidence",
    "RepeatedVerifiedFailureGateResult",
    "VerifiedFailureDeliberationResult",
    "VerifiedExecutionFailureDeliberationError",
    "RepeatedVerifiedFailureGate",
    "VerifiedExecutionFailureDeliberator",
    "project_verified_execution_failure",
]
