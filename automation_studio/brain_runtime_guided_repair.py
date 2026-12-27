from __future__ import annotations

"""BA4 runtime-evidence-guided Brain repair over the canonical product run path.

This module does not construct RuntimePlan objects and never instantiates the
Runner.  It consumes/schedules only the existing application-facing canonical
product service:

    Saved Blueprint v2 -> standard compiler -> unique Runner -> Result/Receipt

A caller-owned independent postcondition verifier then emits a bounded typed
fact.  Only when the canonical run is terminal, the effect is known, the
postcondition evidence is fresh, and the authored node set is safe-to-retry may
the same explicit Brain receive exactly one runtime-guided revision.  The
revised graph is materialized by the existing Brain Authoring substrate, saved
through the normal Blueprint v2 serializer, executed again through the same
canonical application service, and verified again by the independent verifier.

The Brain never receives filesystem paths, RuntimePlan internals, raw logs,
Runner objects, shell/argv/cwd, input authority, or hidden retry/fallback.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Callable, Mapping

from automation_studio.blueprint_draft_authoring import save_materialized_blueprint_draft
from automation_studio.brain_authoring_contract import (
    BrainAuthoringCycleRequest,
    BrainAuthoringCycleResult,
    BrainAuthoringDiagnostic,
    run_bounded_brain_authoring_revision,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_DRY_RUN,
    CanonicalApplicationRunOutcome,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProvider
from automation_studio.nodes import NodeRegistry


BA4_POSTCONDITION_EVIDENCE_SCHEMA = "brain_runtime_postcondition_evidence_v0_1"
BA4_RUNTIME_GUIDED_REPAIR_SCHEMA = "brain_runtime_guided_repair_cycle_result_v0_1"
BA4_RUNTIME_GUIDED_REPAIR_CONTRACT = (
    "normal_saved_blueprint_canonical_application_service_standard_compiler_unique_runner_"
    "terminal_result_receipt_independent_fresh_postcondition_effect_known_safe_retry_same_explicit_"
    "brain_one_revision_normal_blueprint_serializer_canonical_rerun_no_second_runtime_no_direct_runner_"
    "no_input_no_shell_no_path_to_brain_no_model_fallback_v0_1"
)

BA4_POSTCONDITION_NOT_SATISFIED = "BA4_POSTCONDITION_NOT_SATISFIED"
BA4_REPAIR_BLOCKED_EFFECT_UNKNOWN = "BA4_REPAIR_BLOCKED_EFFECT_UNKNOWN"
BA4_REPAIR_BLOCKED_STALE_EVIDENCE = "BA4_REPAIR_BLOCKED_STALE_EVIDENCE"
BA4_REPAIR_BLOCKED_NOT_RETRY_SAFE = "BA4_REPAIR_BLOCKED_NOT_RETRY_SAFE"


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=str,
    )


def _evidence_ref(prefix: str, payload: Mapping[str, Any]) -> str:
    digest = sha256(_canonical_json(dict(payload)).encode("utf-8")).hexdigest()
    return f"{prefix}:sha256:{digest}"


def _text(value: Any) -> str:
    return str(value or "").strip()


@dataclass(frozen=True, slots=True)
class RuntimePostconditionEvidence:
    """Independent task/postcondition fact bound to one canonical run.

    ``verified`` is intentionally distinct from Runner/result success.  A run
    may finish successfully while this fact remains false, which is the BA4
    repair trigger.
    """

    source_run_id: str
    verified: bool
    code: str
    subject: str
    expected: Any
    observed: Any
    fresh: bool
    effect_known: bool
    retry_safe: bool
    evidence_refs: tuple[str, ...] = ()
    observed_at_ms: int = 0
    independent_verifier: bool = True
    detail: str = ""
    schema: str = BA4_POSTCONDITION_EVIDENCE_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "source_run_id": self.source_run_id,
            "verified": bool(self.verified),
            "code": self.code,
            "subject": self.subject,
            "expected": deepcopy(self.expected),
            "observed": deepcopy(self.observed),
            "fresh": bool(self.fresh),
            "effect_known": bool(self.effect_known),
            "retry_safe": bool(self.retry_safe),
            "evidence_refs": list(self.evidence_refs),
            "observed_at_ms": int(self.observed_at_ms),
            "independent_verifier": bool(self.independent_verifier),
            "detail": self.detail,
        }


RuntimePostconditionVerifier = Callable[[CanonicalApplicationRunOutcome], RuntimePostconditionEvidence]


@dataclass(slots=True)
class BrainRuntimeGuidedRepairCycleResult:
    ok: bool
    terminal_reason: str
    request: BrainAuthoringCycleRequest
    initial_execution: dict[str, Any] = field(default_factory=dict)
    initial_postcondition: RuntimePostconditionEvidence | None = None
    diagnostic: BrainAuthoringDiagnostic | None = None
    revision: BrainAuthoringCycleResult | None = None
    revised_execution: dict[str, Any] = field(default_factory=dict)
    revised_postcondition: RuntimePostconditionEvidence | None = None
    error_code: str = ""
    detail: str = ""
    schema: str = BA4_RUNTIME_GUIDED_REPAIR_SCHEMA
    contract: str = BA4_RUNTIME_GUIDED_REPAIR_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "terminal_reason": self.terminal_reason,
            "request": self.request.to_dict(),
            "initial_execution": deepcopy(self.initial_execution),
            "initial_postcondition": self.initial_postcondition.to_dict() if self.initial_postcondition else None,
            "diagnostic": self.diagnostic.to_dict() if self.diagnostic else None,
            "revision": self.revision.to_dict() if self.revision else None,
            "revised_execution": deepcopy(self.revised_execution),
            "revised_postcondition": self.revised_postcondition.to_dict() if self.revised_postcondition else None,
            "error_code": self.error_code,
            "detail": self.detail,
            "canonical_application_service": True,
            "standard_compiler": True,
            "unique_runner": True,
            "second_runtime": False,
            "direct_runner": False,
            "runtime_plan_handbuilt": False,
            "brain_received_raw_path": False,
            "input_authority": False,
            "shell_authority": False,
            "model_fallback": False,
            "backend_graph_auto_repair": False,
        }


def _safe_execution_projection(outcome: CanonicalApplicationRunOutcome) -> dict[str, Any]:
    receipt = outcome.receipt
    result = outcome.result
    visited = tuple(str(item) for item in list(getattr(result, "visited", []) or [])[:32]) if result is not None else ()
    run_id = _text(getattr(outcome, "run_id", ""))
    result_run_id = _text(getattr(result, "run_id", "")) if result is not None else ""
    payload = {
        "run_id": run_id,
        "receipt_ok": bool(getattr(receipt, "ok", False)),
        "runner_result_ok": bool(getattr(result, "ok", False)) if result is not None else False,
        "terminal_reason": _text(getattr(receipt, "terminal_reason", "")),
        "run_state": _text(getattr(receipt, "run_state", "")),
        "runner_started": bool(getattr(receipt, "runner_started", False)),
        "runner_identity_match": bool(getattr(receipt, "identity_match", False)),
        "result_run_identity_match": bool(result_run_id and result_run_id == run_id),
        "standard_compiler": bool(getattr(receipt, "standard_compiler", False)),
        "unique_runner": bool(getattr(receipt, "unique_runner", False)),
        "second_runner": bool(getattr(receipt, "second_runner", True)),
        "canonical_product_service": bool(getattr(outcome, "canonical_product_service", False)),
        "visited_nodes": list(visited),
        "error": _text(getattr(result, "error", "")) if result is not None else _text(getattr(receipt, "error", "")),
        "source_path_exposed_to_brain": False,
        "raw_logs_exposed_to_brain": False,
        "runtime_plan_exposed_to_brain": False,
    }
    payload["evidence_ref"] = _evidence_ref("ba4-runtime-execution", payload)
    return payload


def _candidate_is_retry_safe(candidate: Mapping[str, Any], registry: NodeRegistry) -> tuple[bool, tuple[str, ...]]:
    unsafe: list[str] = []
    for row in list(candidate.get("nodes", []) or []):
        if not isinstance(row, Mapping):
            unsafe.append("<invalid-node>")
            continue
        authoring_id = _text(row.get("authoring_id"))
        if not authoring_id or not registry.has(authoring_id):
            unsafe.append(authoring_id or "<missing-authoring-id>")
            continue
        spec = registry.get(authoring_id)
        capabilities = {str(item) for item in list(spec.capabilities or [])}
        entry_noop_safe = "entry" in capabilities and "no_screen_change" in capabilities
        if "safe_to_retry" not in capabilities and not entry_noop_safe:
            unsafe.append(authoring_id)
    return not unsafe, tuple(unsafe)


def project_runtime_postcondition_evidence_for_brain(
    outcome: CanonicalApplicationRunOutcome,
    postcondition: RuntimePostconditionEvidence,
    *,
    document_revision: str,
) -> BrainAuthoringDiagnostic:
    """Project canonical run + independent postcondition evidence without raw paths."""

    if not isinstance(outcome, CanonicalApplicationRunOutcome):
        raise TypeError("BA4_CANONICAL_OUTCOME_REQUIRED")
    if not isinstance(postcondition, RuntimePostconditionEvidence):
        raise TypeError("BA4_POSTCONDITION_EVIDENCE_REQUIRED")
    execution = _safe_execution_projection(outcome)
    if _text(postcondition.source_run_id) != _text(outcome.run_id):
        raise ValueError("BA4_POSTCONDITION_RUN_ID_MISMATCH")
    evidence = {
        "execution": execution,
        "postcondition": postcondition.to_dict(),
        "repair_policy": {
            "effect_known_required": True,
            "fresh_evidence_required": True,
            "safe_to_retry_required": True,
            "one_revision_only": True,
        },
    }
    code = _text(postcondition.code) or BA4_POSTCONDITION_NOT_SATISFIED
    message = _text(postcondition.detail) or (
        f"Canonical execution completed, but the independent postcondition {postcondition.subject!r} "
        f"was not satisfied: expected {postcondition.expected!r}, observed {postcondition.observed!r}. "
        "Use the current bounded graph and this runtime evidence to make the smallest revision that satisfies "
        "the original goal. Do not change unrelated valid graph parts."
    )
    return BrainAuthoringDiagnostic(
        code=code,
        phase="runtime",
        document_revision=_text(document_revision),
        message=message,
        evidence=evidence,
    )


def _blocked_result(
    *,
    request: BrainAuthoringCycleRequest,
    terminal_reason: str,
    error_code: str,
    detail: str,
    initial_execution: dict[str, Any],
    initial_postcondition: RuntimePostconditionEvidence | None,
    diagnostic: BrainAuthoringDiagnostic | None = None,
) -> BrainRuntimeGuidedRepairCycleResult:
    return BrainRuntimeGuidedRepairCycleResult(
        ok=False,
        terminal_reason=terminal_reason,
        request=request,
        initial_execution=deepcopy(initial_execution),
        initial_postcondition=initial_postcondition,
        diagnostic=diagnostic,
        error_code=error_code,
        detail=detail,
    )


def run_bounded_brain_runtime_guided_repair_cycle(
    request: BrainAuthoringCycleRequest,
    registry: NodeRegistry,
    *,
    provider: ConstrainedGoalModelProvider | None,
    current_candidate: Mapping[str, Any],
    current_blueprint_path: str | Path,
    postcondition_verifier: RuntimePostconditionVerifier,
    application_service: CanonicalApplicationRunService | None = None,
    max_steps: int = 100,
    run_timeout_ms: int | None = None,
    skip_wait: bool = True,
) -> BrainRuntimeGuidedRepairCycleResult:
    """Execute -> independently verify -> one Brain revision -> re-execute -> verify.

    BA4 v0.1 deliberately repairs the important case where canonical execution
    itself succeeds but an independent postcondition does not.  Unknown effects,
    stale evidence, non-retry-safe graphs, canonical execution failures, and
    already-satisfied postconditions all fail/stop without asking the Brain to
    retry.
    """

    source = Path(current_blueprint_path).expanduser().resolve(strict=False)
    if not source.is_file():
        return _blocked_result(
            request=request,
            terminal_reason="SOURCE_BLUEPRINT_UNAVAILABLE",
            error_code="BA4_SOURCE_BLUEPRINT_REQUIRED",
            detail=source.as_posix(),
            initial_execution={},
            initial_postcondition=None,
        )
    if provider is None:
        return _blocked_result(
            request=request,
            terminal_reason="PROVIDER_UNAVAILABLE",
            error_code="BA0_PROVIDER_UNAVAILABLE",
            detail="",
            initial_execution={},
            initial_postcondition=None,
        )
    if not callable(postcondition_verifier):
        return _blocked_result(
            request=request,
            terminal_reason="POSTCONDITION_VERIFIER_UNAVAILABLE",
            error_code="BA4_POSTCONDITION_VERIFIER_REQUIRED",
            detail="",
            initial_execution={},
            initial_postcondition=None,
        )
    if request.target_path().exists():
        return _blocked_result(
            request=request,
            terminal_reason="REVISION_TARGET_ALREADY_EXISTS",
            error_code="BA0_TARGET_ALREADY_EXISTS",
            detail=request.target_path().as_posix(),
            initial_execution={},
            initial_postcondition=None,
        )

    candidate = deepcopy(dict(current_candidate))
    retry_safe_candidate, unsafe_nodes = _candidate_is_retry_safe(candidate, registry)
    service = application_service or CanonicalApplicationRunService()
    initial_outcome = service.run(
        CanonicalApplicationRunRequest(
            project_path=source,
            max_steps=max(1, int(max_steps)),
            run_timeout_ms=run_timeout_ms,
            execution_mode=APPLICATION_MODE_DRY_RUN,
            skip_wait=bool(skip_wait),
            source_surface="brain_authoring_ba4_runtime_guided_repair",
        )
    )
    initial_execution = _safe_execution_projection(initial_outcome)
    receipt = initial_outcome.receipt
    if not (
        initial_execution.get("canonical_product_service") is True
        and initial_execution.get("standard_compiler") is True
        and initial_execution.get("unique_runner") is True
        and initial_execution.get("second_runner") is False
        and initial_execution.get("runner_started") is True
        and initial_execution.get("runner_identity_match") is True
        and initial_execution.get("result_run_identity_match") is True
    ):
        return _blocked_result(
            request=request,
            terminal_reason="CANONICAL_EXECUTION_PROVENANCE_INVALID",
            error_code="BA4_CANONICAL_EXECUTION_PROVENANCE_INVALID",
            detail=_text(getattr(receipt, "terminal_reason", "")),
            initial_execution=initial_execution,
            initial_postcondition=None,
        )
    if initial_execution.get("receipt_ok") is not True or initial_execution.get("runner_result_ok") is not True:
        return _blocked_result(
            request=request,
            terminal_reason="CANONICAL_EXECUTION_FAILED",
            error_code="BA4_INITIAL_CANONICAL_EXECUTION_FAILED",
            detail=_text(getattr(receipt, "error", "")) or _text(getattr(receipt, "terminal_reason", "")),
            initial_execution=initial_execution,
            initial_postcondition=None,
        )

    try:
        initial_postcondition = postcondition_verifier(initial_outcome)
    except Exception as exc:
        return _blocked_result(
            request=request,
            terminal_reason="POSTCONDITION_VERIFIER_FAILED",
            error_code="BA4_POSTCONDITION_VERIFIER_EXCEPTION",
            detail=f"{type(exc).__name__}: {exc}",
            initial_execution=initial_execution,
            initial_postcondition=None,
        )
    if not isinstance(initial_postcondition, RuntimePostconditionEvidence):
        return _blocked_result(
            request=request,
            terminal_reason="POSTCONDITION_VERIFIER_FAILED",
            error_code="BA4_POSTCONDITION_RESULT_TYPE_INVALID",
            detail=type(initial_postcondition).__name__,
            initial_execution=initial_execution,
            initial_postcondition=None,
        )
    if _text(initial_postcondition.source_run_id) != _text(initial_outcome.run_id):
        return _blocked_result(
            request=request,
            terminal_reason="POSTCONDITION_EVIDENCE_INVALID",
            error_code="BA4_POSTCONDITION_RUN_ID_MISMATCH",
            detail=f"{initial_postcondition.source_run_id!r}!={initial_outcome.run_id!r}",
            initial_execution=initial_execution,
            initial_postcondition=initial_postcondition,
        )
    if not initial_postcondition.independent_verifier:
        return _blocked_result(
            request=request,
            terminal_reason="POSTCONDITION_EVIDENCE_INVALID",
            error_code="BA4_INDEPENDENT_POSTCONDITION_REQUIRED",
            detail="",
            initial_execution=initial_execution,
            initial_postcondition=initial_postcondition,
        )
    if initial_postcondition.verified:
        return BrainRuntimeGuidedRepairCycleResult(
            ok=True,
            terminal_reason="POSTCONDITION_ALREADY_SATISFIED_NO_REPAIR",
            request=request,
            initial_execution=initial_execution,
            initial_postcondition=initial_postcondition,
        )
    if not initial_postcondition.fresh:
        return _blocked_result(
            request=request,
            terminal_reason="REPAIR_BLOCKED",
            error_code=BA4_REPAIR_BLOCKED_STALE_EVIDENCE,
            detail="runtime postcondition evidence is not fresh",
            initial_execution=initial_execution,
            initial_postcondition=initial_postcondition,
        )
    if not initial_postcondition.effect_known:
        return _blocked_result(
            request=request,
            terminal_reason="REPAIR_BLOCKED",
            error_code=BA4_REPAIR_BLOCKED_EFFECT_UNKNOWN,
            detail="canonical effect is unknown; automatic retry/revision is forbidden",
            initial_execution=initial_execution,
            initial_postcondition=initial_postcondition,
        )
    if not initial_postcondition.retry_safe or not retry_safe_candidate:
        return _blocked_result(
            request=request,
            terminal_reason="REPAIR_BLOCKED",
            error_code=BA4_REPAIR_BLOCKED_NOT_RETRY_SAFE,
            detail=(
                "independent verifier did not authorize retry"
                if not initial_postcondition.retry_safe
                else f"candidate contains NodeSpecs without safe_to_retry: {list(unsafe_nodes)}"
            ),
            initial_execution=initial_execution,
            initial_postcondition=initial_postcondition,
        )

    diagnostic = project_runtime_postcondition_evidence_for_brain(
        initial_outcome,
        initial_postcondition,
        document_revision=request.document_revision,
    )
    revision = run_bounded_brain_authoring_revision(
        request,
        registry,
        provider=provider,
        current_candidate=candidate,
        diagnostic=diagnostic,
    )
    if not revision.ok or revision.draft is None:
        return BrainRuntimeGuidedRepairCycleResult(
            ok=False,
            terminal_reason="RUNTIME_GUIDED_REVISION_FAILED",
            request=request,
            initial_execution=initial_execution,
            initial_postcondition=initial_postcondition,
            diagnostic=diagnostic,
            revision=revision,
            error_code=revision.error_code or "BA4_RUNTIME_GUIDED_REVISION_FAILED",
            detail=revision.detail,
        )

    try:
        revised_path = save_materialized_blueprint_draft(revision.draft, registry)
    except Exception as exc:
        return BrainRuntimeGuidedRepairCycleResult(
            ok=False,
            terminal_reason="REVISED_BLUEPRINT_SAVE_FAILED",
            request=request,
            initial_execution=initial_execution,
            initial_postcondition=initial_postcondition,
            diagnostic=diagnostic,
            revision=revision,
            error_code="BA4_REVISED_BLUEPRINT_SAVE_FAILED",
            detail=f"{type(exc).__name__}: {exc}",
        )

    revised_outcome = service.run(
        CanonicalApplicationRunRequest(
            project_path=revised_path,
            max_steps=max(1, int(max_steps)),
            run_timeout_ms=run_timeout_ms,
            execution_mode=APPLICATION_MODE_DRY_RUN,
            skip_wait=bool(skip_wait),
            source_surface="brain_authoring_ba4_runtime_guided_repair_rerun",
        )
    )
    revised_execution = _safe_execution_projection(revised_outcome)
    if not (
        revised_execution.get("receipt_ok") is True
        and revised_execution.get("runner_result_ok") is True
        and revised_execution.get("canonical_product_service") is True
        and revised_execution.get("standard_compiler") is True
        and revised_execution.get("unique_runner") is True
        and revised_execution.get("second_runner") is False
        and revised_execution.get("runner_identity_match") is True
        and revised_execution.get("result_run_identity_match") is True
    ):
        return BrainRuntimeGuidedRepairCycleResult(
            ok=False,
            terminal_reason="REVISED_CANONICAL_EXECUTION_FAILED",
            request=request,
            initial_execution=initial_execution,
            initial_postcondition=initial_postcondition,
            diagnostic=diagnostic,
            revision=revision,
            revised_execution=revised_execution,
            error_code="BA4_REVISED_CANONICAL_EXECUTION_FAILED",
            detail=_text(getattr(revised_outcome.receipt, "error", "")) or _text(getattr(revised_outcome.receipt, "terminal_reason", "")),
        )

    try:
        revised_postcondition = postcondition_verifier(revised_outcome)
    except Exception as exc:
        return BrainRuntimeGuidedRepairCycleResult(
            ok=False,
            terminal_reason="REVISED_POSTCONDITION_VERIFIER_FAILED",
            request=request,
            initial_execution=initial_execution,
            initial_postcondition=initial_postcondition,
            diagnostic=diagnostic,
            revision=revision,
            revised_execution=revised_execution,
            error_code="BA4_POSTCONDITION_VERIFIER_EXCEPTION",
            detail=f"{type(exc).__name__}: {exc}",
        )
    if not isinstance(revised_postcondition, RuntimePostconditionEvidence):
        return BrainRuntimeGuidedRepairCycleResult(
            ok=False,
            terminal_reason="REVISED_POSTCONDITION_VERIFIER_FAILED",
            request=request,
            initial_execution=initial_execution,
            initial_postcondition=initial_postcondition,
            diagnostic=diagnostic,
            revision=revision,
            revised_execution=revised_execution,
            error_code="BA4_POSTCONDITION_RESULT_TYPE_INVALID",
            detail=type(revised_postcondition).__name__,
        )
    if _text(revised_postcondition.source_run_id) != _text(revised_outcome.run_id):
        return BrainRuntimeGuidedRepairCycleResult(
            ok=False,
            terminal_reason="REVISED_POSTCONDITION_EVIDENCE_INVALID",
            request=request,
            initial_execution=initial_execution,
            initial_postcondition=initial_postcondition,
            diagnostic=diagnostic,
            revision=revision,
            revised_execution=revised_execution,
            revised_postcondition=revised_postcondition,
            error_code="BA4_POSTCONDITION_RUN_ID_MISMATCH",
            detail=f"{revised_postcondition.source_run_id!r}!={revised_outcome.run_id!r}",
        )
    if not revised_postcondition.fresh:
        return BrainRuntimeGuidedRepairCycleResult(
            ok=False,
            terminal_reason="REVISED_POSTCONDITION_STALE",
            request=request,
            initial_execution=initial_execution,
            initial_postcondition=initial_postcondition,
            diagnostic=diagnostic,
            revision=revision,
            revised_execution=revised_execution,
            revised_postcondition=revised_postcondition,
            error_code=BA4_REPAIR_BLOCKED_STALE_EVIDENCE,
            detail="revised postcondition evidence is not fresh",
        )
    if not revised_postcondition.verified:
        return BrainRuntimeGuidedRepairCycleResult(
            ok=False,
            terminal_reason="RUNTIME_REPAIR_POSTCONDITION_NOT_SATISFIED",
            request=request,
            initial_execution=initial_execution,
            initial_postcondition=initial_postcondition,
            diagnostic=diagnostic,
            revision=revision,
            revised_execution=revised_execution,
            revised_postcondition=revised_postcondition,
            error_code=_text(revised_postcondition.code) or BA4_POSTCONDITION_NOT_SATISFIED,
            detail=_text(revised_postcondition.detail),
        )

    return BrainRuntimeGuidedRepairCycleResult(
        ok=True,
        terminal_reason="RUNTIME_POSTCONDITION_PASS_AFTER_ONE_BOUNDED_REVISION",
        request=request,
        initial_execution=initial_execution,
        initial_postcondition=initial_postcondition,
        diagnostic=diagnostic,
        revision=revision,
        revised_execution=revised_execution,
        revised_postcondition=revised_postcondition,
    )


__all__ = [
    "BA4_POSTCONDITION_EVIDENCE_SCHEMA",
    "BA4_RUNTIME_GUIDED_REPAIR_SCHEMA",
    "BA4_RUNTIME_GUIDED_REPAIR_CONTRACT",
    "BA4_POSTCONDITION_NOT_SATISFIED",
    "BA4_REPAIR_BLOCKED_EFFECT_UNKNOWN",
    "BA4_REPAIR_BLOCKED_STALE_EVIDENCE",
    "BA4_REPAIR_BLOCKED_NOT_RETRY_SAFE",
    "RuntimePostconditionEvidence",
    "RuntimePostconditionVerifier",
    "BrainRuntimeGuidedRepairCycleResult",
    "project_runtime_postcondition_evidence_for_brain",
    "run_bounded_brain_runtime_guided_repair_cycle",
]
