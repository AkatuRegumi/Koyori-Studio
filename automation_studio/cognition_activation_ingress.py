from __future__ import annotations

"""Product-owned synchronous ingress for RA1 / RA2 cognition activation.

This module closes the product-reachability gap without creating an execution path.
It consumes evidence that is already owned by normal product/application surfaces and
returns bounded RA1/RA2 proposal-only results.

It deliberately owns no RuntimePlan, Runner, Controller, InputOwnership, Capture,
Arbiter submission, background scheduler, retry loop, or durable cognition state.
"""

from collections import deque
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
import threading
import uuid
from typing import Any, Callable, Mapping, Sequence

from automation_studio.behavior_reuse import REUSE_MODE_LEARNED
from automation_studio.cognition_candidate_final_admission import CognitionCandidateEnvelope
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.deliberation_operation_scheduler import DeliberationBudget
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryQuery,
)
from automation_studio.low_confidence_ambiguity_deliberation import (
    LowConfidenceAmbiguityDeliberator,
    project_scene_ambiguity,
)
from automation_studio.product_run_trace import ProductRunTrace
from automation_studio.verified_execution_failure_deliberation import (
    VerifiedExecutionFailureDeliberator,
    project_verified_execution_failure,
)


COGNITION_ACTIVATION_INGRESS_SCHEMA = "cognition_activation_ingress_v0_1"
COGNITION_ACTIVATION_INGRESS_CONTRACT = (
    "product_owned_synchronous_ra1_ra2_proposal_only_activation_no_execution_"
    "no_runtimeplan_no_runner_no_arbiter_no_capture_no_input_v0_1"
)
COGNITION_ACTIVATION_HEALTH_SCHEMA = "cognition_activation_ingress_health_v0_1"

ACTIVATION_RA1 = "RA1_VERIFIED_EXECUTION_FAILURE"
ACTIVATION_RA2 = "RA2_SCENE_AMBIGUITY"

RA1_SOURCE_CONTEXT_UNAVAILABLE = "RA1_SOURCE_CAPABILITY_CONTEXT_UNAVAILABLE"
RA1_DUPLICATE_FINALIZED_RUN_IGNORED = "RA1_DUPLICATE_FINALIZED_RUN_IGNORED"
RA1_NOT_VERIFIED_RUNNER_FAILURE = "RA1_NOT_VERIFIED_RUNNER_FAILURE"
RA1_ACTIVATION_FAILED = "RA1_ACTIVATION_FAILED"
RA2_ACTIVATION_FAILED = "RA2_ACTIVATION_FAILED"
RA1_CANDIDATE_CLAIM_SCHEMA = "ra1_candidate_activation_claim_v0_1"
RA1_CANDIDATE_CLAIM_OK = "RA1_CANDIDATE_ACTIVATION_CLAIMED"
RA1_CANDIDATE_CLAIM_UNAVAILABLE = "RA1_CANDIDATE_ACTIVATION_UNAVAILABLE"
RA1_CANDIDATE_CLAIM_MISMATCH = "RA1_CANDIDATE_ACTIVATION_EXPECTATION_MISMATCH"
RA1_CANDIDATE_ALREADY_CLAIMED = "RA1_CANDIDATE_ACTIVATION_ALREADY_CLAIMED"

_MAX_CONSUMED_FAILURE_RUNS = 64


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _json_hash(prefix: str, payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        dict(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return f"{prefix}:sha256:{sha256(encoded).hexdigest()}"


def _safe_reason(exc: Exception, fallback: str) -> str:
    text = _stable_text(exc)
    if text:
        return text[:512]
    return fallback


@dataclass(frozen=True, slots=True)
class CognitionActivationResult:
    activation_kind: str
    ok: bool
    activated: bool
    reason: str
    source_ref: str = ""
    ra1_result: Mapping[str, Any] = field(default_factory=dict)
    ra2_result: Mapping[str, Any] = field(default_factory=dict)
    schema: str = COGNITION_ACTIVATION_INGRESS_SCHEMA
    contract: str = COGNITION_ACTIVATION_INGRESS_CONTRACT
    proposal_only: bool = True
    execution_authority: bool = False
    runtime_plan_authority: bool = False
    runner_authority: bool = False
    controller_authority: bool = False
    input_authority: bool = False
    capture_authority: bool = False
    arbiter_submission: bool = False
    automatic_retry: bool = False
    background_thread_present: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "activation_kind": self.activation_kind,
            "ok": bool(self.ok),
            "activated": bool(self.activated),
            "reason": self.reason,
            "source_ref": self.source_ref,
            "ra1_result": dict(self.ra1_result or {}),
            "ra2_result": dict(self.ra2_result or {}),
            "proposal_only": True,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "controller_authority": False,
            "input_authority": False,
            "capture_authority": False,
            "arbiter_submission": False,
            "automatic_retry": False,
            "background_thread_present": False,
        }


@dataclass(frozen=True, slots=True)
class RA1CandidateActivationClaim:
    claimed: bool
    reason: str
    claim_token: str = ""
    envelope: CognitionCandidateEnvelope | None = None
    schema: str = RA1_CANDIDATE_CLAIM_SCHEMA
    single_holder: bool = True
    queue_created: bool = False
    worker_created: bool = False
    scheduler_created: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "claimed": bool(self.claimed),
            "reason": self.reason,
            "claim_token": self.claim_token,
            "intent_candidate_id": (
                self.envelope.intent_candidate.intent_candidate_id
                if self.envelope is not None
                else ""
            ),
            "source_run_id": self.envelope.source_run_id if self.envelope is not None else "",
            "single_holder": True,
            "queue_created": False,
            "worker_created": False,
            "scheduler_created": False,
        }


@dataclass(frozen=True, slots=True)
class _RA1AttemptContext:
    goal_ref: str
    environment_contract_id: str
    learning_scope_id: str
    attempted_capability_id: str
    attempted_capability_ref: str
    attempt_binding_ref: str


def _load_ra1_attempt_context(source_blueprint_path: str | Path) -> _RA1AttemptContext | None:
    """Read immutable authoring provenance needed to identify the failed capability.

    RA1 is meaningful only when the normal Saved Blueprint carries exact learned-behavior
    reuse metadata.  A generic Blueprint without that provenance is a safe no-op rather
    than a guessed capability identity.
    """

    path = Path(source_blueprint_path).expanduser().resolve(strict=False)
    if not path.is_file():
        return None
    project = load_blueprint_v2(path)
    meta = dict(getattr(project, "meta", {}) or {})
    reuse = dict(meta.get("behavior_reuse", {}) or {}) if isinstance(meta.get("behavior_reuse"), Mapping) else {}
    if _stable_text(reuse.get("mode")) != REUSE_MODE_LEARNED:
        return None

    goal_ref = _stable_text(reuse.get("goal_id"))
    capability_id = _stable_text(reuse.get("selected_capability_id"))
    revision = _stable_text(reuse.get("selected_capability_revision_or_hash"))
    environment_contract_id = _stable_text(reuse.get("environment_contract_id"))
    learning_scope_id = _stable_text(reuse.get("learning_scope_id"))
    behavior_revision = _stable_text(reuse.get("selected_behavior_revision_id"))
    source_sha = _stable_text(reuse.get("selected_source_blueprint_sha256"))
    if not goal_ref or not capability_id or not revision:
        return None

    capability_ref = f"learned-capability:{capability_id}@{revision}"
    binding_ref = _json_hash(
        "attempt-binding",
        {
            "source_blueprint_path": str(path),
            "capability_id": capability_id,
            "capability_revision_or_hash": revision,
            "behavior_revision_id": behavior_revision,
            "selected_source_blueprint_sha256": source_sha,
        },
    )
    return _RA1AttemptContext(
        goal_ref=goal_ref,
        environment_contract_id=environment_contract_id,
        learning_scope_id=learning_scope_id,
        attempted_capability_id=capability_id,
        attempted_capability_ref=capability_ref,
        attempt_binding_ref=binding_ref,
    )


class CognitionActivationIngress:
    """Single product/application-layer synchronous entry into RA1 and RA2.

    The object is intentionally a bounded projection/admission surface, not a runtime.
    It serializes activation calls only to protect RA1's process-local repetition gate;
    there is no worker thread or hidden queue.
    """

    execution_authority = False
    runtime_plan_authority = False
    runner_authority = False
    controller_authority = False
    input_authority = False
    capture_authority = False
    arbiter_submission = False
    automatic_retry = False
    background_thread_present = False

    def __init__(
        self,
        *,
        capability_registry: Any,
        strategy_snapshot_provider: Callable[[], Mapping[str, Any]],
        model_reasoning_adapter: Any | None = None,
        required_ra1_repetitions: int = 2,
    ) -> None:
        if not hasattr(capability_registry, "query"):
            raise ValueError("COGNITION_ACTIVATION_CAPABILITY_REGISTRY_REQUIRED")
        if not callable(strategy_snapshot_provider):
            raise ValueError("COGNITION_ACTIVATION_STRATEGY_SNAPSHOT_PROVIDER_REQUIRED")
        self._registry = capability_registry
        self._strategy_snapshot_provider = strategy_snapshot_provider
        self._model_reasoning_adapter = model_reasoning_adapter
        self._ra1 = VerifiedExecutionFailureDeliberator(
            capability_registry=capability_registry,
            strategy_snapshot_provider=strategy_snapshot_provider,
            required_repetitions=required_ra1_repetitions,
        )
        self._lock = threading.RLock()
        self._consumed_failure_runs: deque[str] = deque(maxlen=_MAX_CONSUMED_FAILURE_RUNS)
        self._consumed_failure_set: set[str] = set()
        self._ra1_activation_count = 0
        self._ra2_activation_count = 0
        self._last_result: dict[str, Any] = {}
        self._latest_ra1_candidate_envelope: CognitionCandidateEnvelope | None = None
        self._ra1_candidate_claim_token = ""
        self._ra1_candidate_claim_candidate_id = ""
        self._ra1_candidate_claim_source_run_id = ""

    @staticmethod
    def _copy_candidate_envelope(
        envelope: CognitionCandidateEnvelope,
    ) -> CognitionCandidateEnvelope:
        return CognitionCandidateEnvelope(
            source_run_id=envelope.source_run_id,
            goal_ref=envelope.goal_ref,
            environment_contract_id=envelope.environment_contract_id,
            learning_scope_id=envelope.learning_scope_id,
            intent_candidate=envelope.intent_candidate,
            failure_fingerprint=envelope.failure_fingerprint,
            source_scene_projection=deepcopy(dict(envelope.source_scene_projection or {})),
            source_evidence_refs=tuple(envelope.source_evidence_refs),
        )

    def _clear_candidate_claim_locked(self) -> None:
        self._ra1_candidate_claim_token = ""
        self._ra1_candidate_claim_candidate_id = ""
        self._ra1_candidate_claim_source_run_id = ""

    def _remember_failure_run_locked(self, run_id: str) -> bool:
        if run_id in self._consumed_failure_set:
            return False
        if len(self._consumed_failure_runs) >= self._consumed_failure_runs.maxlen:
            oldest = self._consumed_failure_runs.popleft()
            self._consumed_failure_set.discard(oldest)
        self._consumed_failure_runs.append(run_id)
        self._consumed_failure_set.add(run_id)
        return True

    def _record_locked(self, result: CognitionActivationResult) -> CognitionActivationResult:
        if result.activation_kind == ACTIVATION_RA1 and result.activated:
            self._ra1_activation_count += 1
        elif result.activation_kind == ACTIVATION_RA2 and result.activated:
            self._ra2_activation_count += 1
        self._last_result = result.to_dict()
        return result

    def consume_finalized_failure(
        self,
        *,
        source_blueprint_path: str | Path,
        receipt: Mapping[str, Any],
        run_trace: ProductRunTrace,
        result_summary: Any,
        scene_state: Mapping[str, Any],
        visual_artifacts: Sequence[Mapping[str, Any]],
        capability_query: LearnedCapabilityRegistryQuery | None = None,
    ) -> CognitionActivationResult:
        receipt_data = dict(receipt or {})
        run_id = _stable_text(receipt_data.get("run_id"))
        source_ref = f"canonical-run:{run_id}" if run_id else "canonical-run:unknown"
        with self._lock:
            if run_id and not self._remember_failure_run_locked(run_id):
                return self._record_locked(
                    CognitionActivationResult(
                        activation_kind=ACTIVATION_RA1,
                        ok=True,
                        activated=False,
                        reason=RA1_DUPLICATE_FINALIZED_RUN_IGNORED,
                        source_ref=source_ref,
                    )
                )
            if receipt_data.get("ok") is not False or receipt_data.get("runner_started") is not True:
                return self._record_locked(
                    CognitionActivationResult(
                        activation_kind=ACTIVATION_RA1,
                        ok=True,
                        activated=False,
                        reason=RA1_NOT_VERIFIED_RUNNER_FAILURE,
                        source_ref=source_ref,
                    )
                )
            try:
                attempt = _load_ra1_attempt_context(source_blueprint_path)
            except Exception as exc:
                return self._record_locked(
                    CognitionActivationResult(
                        activation_kind=ACTIVATION_RA1,
                        ok=False,
                        activated=False,
                        reason=f"{RA1_SOURCE_CONTEXT_UNAVAILABLE}:{_safe_reason(exc, RA1_SOURCE_CONTEXT_UNAVAILABLE)}",
                        source_ref=source_ref,
                    )
                )
            if attempt is None:
                return self._record_locked(
                    CognitionActivationResult(
                        activation_kind=ACTIVATION_RA1,
                        ok=True,
                        activated=False,
                        reason=RA1_SOURCE_CONTEXT_UNAVAILABLE,
                        source_ref=source_ref,
                    )
                )
            query = capability_query or LearnedCapabilityRegistryQuery.create(
                f"ra1.product.{run_id or 'unknown'}",
                max_results=32,
            )
            try:
                evidence = project_verified_execution_failure(
                    receipt=receipt_data,
                    run_trace=run_trace,
                    result_summary=result_summary,
                    scene_state=scene_state,
                    visual_artifacts=visual_artifacts,
                    goal_ref=attempt.goal_ref,
                    attempted_capability_id=attempt.attempted_capability_id,
                    attempted_capability_ref=attempt.attempted_capability_ref,
                    attempt_binding_ref=attempt.attempt_binding_ref,
                )
                ra1 = self._ra1.observe_and_deliberate(
                    failure_evidence=evidence,
                    capability_query=query,
                )
            except Exception as exc:
                return self._record_locked(
                    CognitionActivationResult(
                        activation_kind=ACTIVATION_RA1,
                        ok=False,
                        activated=False,
                        reason=f"{RA1_ACTIVATION_FAILED}:{_safe_reason(exc, RA1_ACTIVATION_FAILED)}",
                        source_ref=source_ref,
                    )
                )
            if ra1.alternate_intent_candidate is not None:
                self._latest_ra1_candidate_envelope = CognitionCandidateEnvelope(
                    source_run_id=ra1.failure_evidence.run_id,
                    goal_ref=ra1.failure_evidence.goal_ref,
                    environment_contract_id=attempt.environment_contract_id,
                    learning_scope_id=attempt.learning_scope_id,
                    intent_candidate=ra1.alternate_intent_candidate,
                    failure_fingerprint=ra1.failure_evidence.failure_fingerprint,
                    source_scene_projection=deepcopy(dict(ra1.failure_evidence.scene_order_projection or {})),
                    source_evidence_refs=tuple(ra1.failure_evidence.evidence_refs),
                )
                # A newer RA1 candidate supersedes any claim on an older envelope.
                # The old activation holder can no longer retire or mutate this new
                # candidate because commit/release require the exact claim token/id/run.
                self._clear_candidate_claim_locked()
            else:
                # A newer RA1 activation that has not produced an alternate candidate
                # invalidates any older candidate.  Final admission must never replay a
                # candidate from a previous failure context merely because RA2/health
                # state still references it.
                self._latest_ra1_candidate_envelope = None
                self._clear_candidate_claim_locked()
            return self._record_locked(
                CognitionActivationResult(
                    activation_kind=ACTIVATION_RA1,
                    ok=bool(ra1.ok),
                    activated=True,
                    reason=ra1.terminal_reason,
                    source_ref=source_ref,
                    ra1_result=ra1.to_dict(),
                )
            )

    def latest_ra1_candidate_envelope(self) -> CognitionCandidateEnvelope | None:
        """Return the latest process-local RA1 alternate candidate handoff.

        This is a read-only application-layer snapshot.  It does not admit, arbitrate,
        materialize, submit, execute, or persist the candidate.
        """

        with self._lock:
            envelope = self._latest_ra1_candidate_envelope
            if envelope is None:
                return None
            return self._copy_candidate_envelope(envelope)

    def claim_latest_ra1_candidate(
        self,
        *,
        intent_candidate_id: str,
        source_run_id: str,
    ) -> RA1CandidateActivationClaim:
        """Atomically claim the exact latest RA1 candidate for one activation attempt.

        The claim is process-local and single-holder.  It creates no queue, worker,
        retry loop, or scheduler.  Rejected/error activation must release the claim;
        accepted product submission must commit it and retire the exact candidate.
        """

        expected_candidate_id = _stable_text(intent_candidate_id)
        expected_source_run_id = _stable_text(source_run_id)
        with self._lock:
            envelope = self._latest_ra1_candidate_envelope
            if envelope is None:
                return RA1CandidateActivationClaim(
                    claimed=False,
                    reason=RA1_CANDIDATE_CLAIM_UNAVAILABLE,
                )
            actual_candidate_id = envelope.intent_candidate.intent_candidate_id
            actual_source_run_id = envelope.source_run_id
            if (
                not expected_candidate_id
                or not expected_source_run_id
                or expected_candidate_id != actual_candidate_id
                or expected_source_run_id != actual_source_run_id
            ):
                return RA1CandidateActivationClaim(
                    claimed=False,
                    reason=RA1_CANDIDATE_CLAIM_MISMATCH,
                    envelope=self._copy_candidate_envelope(envelope),
                )
            if self._ra1_candidate_claim_token:
                return RA1CandidateActivationClaim(
                    claimed=False,
                    reason=RA1_CANDIDATE_ALREADY_CLAIMED,
                    envelope=self._copy_candidate_envelope(envelope),
                )
            token = f"ra1.claim.{uuid.uuid4().hex}"
            self._ra1_candidate_claim_token = token
            self._ra1_candidate_claim_candidate_id = actual_candidate_id
            self._ra1_candidate_claim_source_run_id = actual_source_run_id
            return RA1CandidateActivationClaim(
                claimed=True,
                reason=RA1_CANDIDATE_CLAIM_OK,
                claim_token=token,
                envelope=self._copy_candidate_envelope(envelope),
            )

    def release_ra1_candidate_activation_claim(
        self,
        *,
        claim_token: str,
        intent_candidate_id: str,
        source_run_id: str,
    ) -> bool:
        """Release one rejected/errored activation claim while retaining candidate."""

        token = _stable_text(claim_token)
        candidate_id = _stable_text(intent_candidate_id)
        run_id = _stable_text(source_run_id)
        if not token or not candidate_id or not run_id:
            return False
        with self._lock:
            if (
                token != self._ra1_candidate_claim_token
                or candidate_id != self._ra1_candidate_claim_candidate_id
                or run_id != self._ra1_candidate_claim_source_run_id
            ):
                return False
            self._clear_candidate_claim_locked()
            return True

    def commit_ra1_candidate_activation_claim(
        self,
        *,
        claim_token: str,
        intent_candidate_id: str,
        source_run_id: str,
    ) -> bool:
        """Commit one accepted submission and retire only the exact claimed candidate."""

        token = _stable_text(claim_token)
        candidate_id = _stable_text(intent_candidate_id)
        run_id = _stable_text(source_run_id)
        if not token or not candidate_id or not run_id:
            return False
        with self._lock:
            if (
                token != self._ra1_candidate_claim_token
                or candidate_id != self._ra1_candidate_claim_candidate_id
                or run_id != self._ra1_candidate_claim_source_run_id
            ):
                return False
            self._clear_candidate_claim_locked()
            envelope = self._latest_ra1_candidate_envelope
            if (
                envelope is None
                or envelope.intent_candidate.intent_candidate_id != candidate_id
                or envelope.source_run_id != run_id
            ):
                return False
            self._latest_ra1_candidate_envelope = None
            return True

    def retire_latest_ra1_candidate(self, intent_candidate_id: str) -> bool:
        """Retire the exact latest RA1 candidate after an accepted explicit product submission."""

        candidate_id = _stable_text(intent_candidate_id)
        if not candidate_id:
            return False
        with self._lock:
            envelope = self._latest_ra1_candidate_envelope
            if envelope is None or envelope.intent_candidate.intent_candidate_id != candidate_id:
                return False
            if self._ra1_candidate_claim_token:
                return False
            self._latest_ra1_candidate_envelope = None
            return True

    def consume_current_scene_ambiguity(
        self,
        *,
        scene_state: Mapping[str, Any],
        goal_ref: str,
        subject_ref: str,
        confidence_threshold: float = 0.70,
        semantic_terms: Sequence[str] = (),
    ) -> CognitionActivationResult:
        source_ref = _json_hash(
            "ra2-scene-source",
            {
                "goal_ref": _stable_text(goal_ref),
                "subject_ref": _stable_text(subject_ref),
                "frame_id": _stable_text(dict(scene_state or {}).get("frame_id")),
            },
        )
        with self._lock:
            try:
                evidence = project_scene_ambiguity(
                    scene_state=scene_state,
                    goal_ref=goal_ref,
                    subject_ref=subject_ref,
                    confidence_threshold=confidence_threshold,
                )
                query = LearnedCapabilityRegistryQuery.create(
                    f"ra2.product.{sha256(source_ref.encode('utf-8')).hexdigest()[:16]}",
                    semantic_terms=tuple(_stable_text(item) for item in semantic_terms if _stable_text(item)),
                    max_results=16,
                )
                budget = DeliberationBudget(
                    max_cycles=3,
                    wall_clock_ms=5_000,
                    max_memory_queries=0,
                    max_capability_queries=1,
                    max_model_calls=1 if self._model_reasoning_adapter is not None else 0,
                    max_external_consults=0,
                    max_observation_requests=1,
                )
                ra2 = LowConfidenceAmbiguityDeliberator(
                    ambiguity_evidence=evidence,
                    budget=budget,
                    capability_registry=self._registry,
                    capability_query=query,
                    model_reasoning_adapter=self._model_reasoning_adapter,
                    root_request_id=f"ra2.product:{_stable_text(goal_ref)}:{_stable_text(subject_ref)}",
                ).run()
            except Exception as exc:
                return self._record_locked(
                    CognitionActivationResult(
                        activation_kind=ACTIVATION_RA2,
                        ok=False,
                        activated=False,
                        reason=f"{RA2_ACTIVATION_FAILED}:{_safe_reason(exc, RA2_ACTIVATION_FAILED)}",
                        source_ref=source_ref,
                    )
                )
            return self._record_locked(
                CognitionActivationResult(
                    activation_kind=ACTIVATION_RA2,
                    ok=bool(ra2.ok),
                    activated=True,
                    reason=ra2.terminal_reason,
                    source_ref=source_ref,
                    ra2_result=ra2.to_dict(),
                )
            )

    def health(self) -> dict[str, Any]:
        with self._lock:
            return {
                "schema": COGNITION_ACTIVATION_HEALTH_SCHEMA,
                "contract": COGNITION_ACTIVATION_INGRESS_CONTRACT,
                "ra1_activation_count": int(self._ra1_activation_count),
                "ra2_activation_count": int(self._ra2_activation_count),
                "consumed_failure_run_count": len(self._consumed_failure_runs),
                "ra1_candidate_claimed": bool(self._ra1_candidate_claim_token),
                "last_result": dict(self._last_result),
                "product_owned_synchronous_ingress": True,
                "proposal_only": True,
                "execution_authority": False,
                "runtime_plan_authority": False,
                "runner_authority": False,
                "controller_authority": False,
                "input_authority": False,
                "capture_authority": False,
                "arbiter_submission": False,
                "automatic_retry": False,
                "background_thread_present": False,
            }


__all__ = [
    "COGNITION_ACTIVATION_INGRESS_SCHEMA",
    "COGNITION_ACTIVATION_INGRESS_CONTRACT",
    "COGNITION_ACTIVATION_HEALTH_SCHEMA",
    "ACTIVATION_RA1",
    "ACTIVATION_RA2",
    "RA1_CANDIDATE_CLAIM_SCHEMA",
    "RA1_CANDIDATE_CLAIM_OK",
    "RA1_CANDIDATE_CLAIM_UNAVAILABLE",
    "RA1_CANDIDATE_CLAIM_MISMATCH",
    "RA1_CANDIDATE_ALREADY_CLAIMED",
    "CognitionActivationResult",
    "RA1CandidateActivationClaim",
    "CognitionActivationIngress",
]
