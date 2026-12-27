from __future__ import annotations

"""Phase 16D generalized multi-stage self-authoring product gate.

This module closes the Phase 16 authoring loop without creating a second
runtime or agent execution path.  A schema-constrained provider may only
propose/revise typed Phase16 candidates.  Every candidate is revalidated by the
Phase16A capability-composition boundary.  Only a gap-free plan may be
materialized as a normal Saved Blueprint v2, and execution is admitted only by
``CanonicalApplicationRunService`` and its unique Runner path.

The product gate intentionally owns no RuntimePlan construction, Runner,
Executor, Controller, input backend, shell, or durable execution state.
Postcondition verification is host-owned: the default verifier accepts only a
successful canonical terminal receipt/result, while callers may inject an
independent read-only verifier over the immutable canonical outcome.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Callable, Iterable

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_DRY_RUN,
    CanonicalApplicationAdmissionError,
    CanonicalApplicationRunOutcome,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.canonical_authoring_contract import compile_blueprint_authoring_preview
from automation_studio.constrained_multi_stage_goal_decomposition import (
    DEFAULT_MAX_CONNECTIONS,
    DEFAULT_MAX_STAGES,
    ConstrainedMultiStageDecompositionResult,
    decompose_natural_language_multi_stage_goal,
)
from automation_studio.bounded_capability_gap_replanning import (
    DEFAULT_MAX_REVISIONS,
    BoundedCapabilityGapReplanningResult,
    replan_capability_gaps_bounded,
)
from automation_studio.generalized_multi_stage_authoring import (
    GeneralizedMultiStageAuthoringResult,
    GeneralizedMultiStageCompositionPlan,
    materialize_generalized_multi_stage_blueprint,
)
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProvider
from automation_studio.nodes import NodeRegistry
from automation_studio.typed_advisor_escalation import (
    DEFAULT_ADVISOR_TIMEOUT_MS,
    DEFAULT_MAX_CONSULTATIONS_PER_ROOT_GOAL,
    AdvisorConsultationBudget,
    TypedAdvisorEscalationResult,
    consult_typed_advisor,
    consultation_trigger_for_replanning_terminal,
)


GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PRODUCT_SCHEMA = (
    "generalized_multi_stage_self_authoring_product_result_v0_1"
)
GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PRODUCT_REQUEST_SCHEMA = (
    "generalized_multi_stage_self_authoring_product_request_v0_1"
)
GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PRODUCT_VERIFICATION_SCHEMA = (
    "generalized_multi_stage_self_authoring_product_verification_v0_1"
)
GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PREPARATION_SCHEMA = (
    "generalized_multi_stage_self_authoring_preparation_result_v0_1"
)
GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PREPARATION_CONTRACT = (
    "complex_natural_language_schema_constrained_stage_decomposition_phase16a_typed_capability_"
    "composition_bounded_capability_gap_replanning_normal_saved_blueprintv2_standard_validation_"
    "standard_compile_optional_typed_advisor_escalation_then_same_replanning_prepared_for_external_"
    "canonical_host_no_runtimeplan_no_runner_no_direct_execution_no_input_no_shell_v0_2"
)
GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PRODUCT_CONTRACT = (
    "complex_natural_language_schema_constrained_stage_decomposition_phase16a_typed_capability_"
    "composition_bounded_capability_gap_replanning_normal_saved_blueprintv2_standard_validation_"
    "standard_compile_optional_typed_advisor_escalation_then_canonical_application_service_unique_"
    "runner_terminal_postcondition_verification_no_second_runtime_no_direct_runner_no_runtimeplan_"
    "planner_no_input_no_shell_v0_2"
)

PHASE_DECOMPOSITION = "DECOMPOSITION"
PHASE_REPLANNING = "REPLANNING"
PHASE_MATERIALIZATION = "MATERIALIZATION"
PHASE_CANONICAL_EXECUTION = "CANONICAL_EXECUTION"
PHASE_POSTCONDITION = "POSTCONDITION"
PHASE_COMPLETE = "COMPLETE"

TERMINAL_COMPLETE = "COMPLETE"
TERMINAL_DECOMPOSITION_FAILED = "DECOMPOSITION_FAILED"
TERMINAL_REPLANNING_FAILED = "REPLANNING_FAILED"
TERMINAL_REPLANNING_UNRESOLVED = "REPLANNING_UNRESOLVED"
TERMINAL_MATERIALIZATION_FAILED = "MATERIALIZATION_FAILED"
TERMINAL_CANONICAL_ADMISSION_FAILED = "CANONICAL_ADMISSION_FAILED"
TERMINAL_CANONICAL_EXECUTION_FAILED = "CANONICAL_EXECUTION_FAILED"
TERMINAL_POSTCONDITION_FAILED = "POSTCONDITION_FAILED"


PostconditionVerifier = Callable[[CanonicalApplicationRunOutcome], "GeneralizedMultiStageProductVerification"]


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _sha256_text(value: str) -> str:
    return sha256(str(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class GeneralizedMultiStageSelfAuthoringProductRequest:
    raw_goal_text: str
    locale: str
    project_name: str
    target_blueprint_path: str | Path
    provider_id: str
    model_id: str
    capability_blueprint_paths: tuple[str | Path, ...] = ()
    required_stage_capability_ids: tuple[str, ...] = ()
    seed_blueprint_path: str | Path | None = None
    provider_timeout_ms: int = 5_000
    max_stages: int = DEFAULT_MAX_STAGES
    max_connections: int = DEFAULT_MAX_CONNECTIONS
    max_revisions: int = DEFAULT_MAX_REVISIONS
    enable_advisor_escalation: bool = False
    advisor_provider_id: str = ""
    advisor_model_id: str = ""
    advisor_timeout_ms: int = DEFAULT_ADVISOR_TIMEOUT_MS
    max_consultations: int = DEFAULT_MAX_CONSULTATIONS_PER_ROOT_GOAL
    execution_mode: str = APPLICATION_MODE_DRY_RUN
    max_steps: int | None = None
    run_timeout_ms: int | None = None
    self_check: bool = False
    skip_wait: bool = False
    operator_confirmed_real_input: bool = False
    operator_confirmed_target_preparation: bool = False
    emergency_stop_armed: bool = False
    human_takeover_priority: bool = False
    requested_run_id: str = ""
    event_retention: int = 64
    overwrite_target: bool = False
    schema: str = GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PRODUCT_REQUEST_SCHEMA

    def target_path(self) -> Path:
        return Path(self.target_blueprint_path).expanduser().resolve(strict=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "goal_text_sha256": _sha256_text(" ".join(self.raw_goal_text.strip().split())),
            "locale": self.locale,
            "project_name": self.project_name,
            "target_blueprint_path": self.target_path().as_posix(),
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "capability_blueprint_count": len(self.capability_blueprint_paths),
            "required_stage_capability_ids": list(self.required_stage_capability_ids),
            "seed_blueprint_present": self.seed_blueprint_path is not None,
            "provider_timeout_ms": int(self.provider_timeout_ms),
            "max_stages": int(self.max_stages),
            "max_connections": int(self.max_connections),
            "max_revisions": int(self.max_revisions),
            "enable_advisor_escalation": bool(self.enable_advisor_escalation),
            "advisor_provider_id": self.advisor_provider_id,
            "advisor_model_id": self.advisor_model_id,
            "advisor_timeout_ms": int(self.advisor_timeout_ms),
            "max_consultations": int(self.max_consultations),
            "execution_mode": self.execution_mode,
            "max_steps": self.max_steps,
            "run_timeout_ms": self.run_timeout_ms,
            "self_check": bool(self.self_check),
            "skip_wait": bool(self.skip_wait),
            "operator_confirmed_real_input": bool(self.operator_confirmed_real_input),
            "operator_confirmed_target_preparation": bool(self.operator_confirmed_target_preparation),
            "emergency_stop_armed": bool(self.emergency_stop_armed),
            "human_takeover_priority": bool(self.human_takeover_priority),
            "requested_run_id": self.requested_run_id,
            "event_retention": int(self.event_retention),
            "overwrite_target": bool(self.overwrite_target),
            "raw_goal_text_persisted": False,
        }


@dataclass(frozen=True, slots=True)
class GeneralizedMultiStageProductVerification:
    ok: bool
    code: str = "CANONICAL_TERMINAL_SUCCESS"
    detail: str = ""
    diagnostics: dict[str, Any] = field(default_factory=dict)
    independent_external_ground_truth: bool = False
    schema: str = GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PRODUCT_VERIFICATION_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "ok": bool(self.ok),
            "code": self.code,
            "detail": self.detail,
            "diagnostics": deepcopy(self.diagnostics),
            "independent_external_ground_truth": bool(self.independent_external_ground_truth),
        }


@dataclass(slots=True)
class GeneralizedMultiStageSelfAuthoringPreparationResult:
    """Authoring-only Phase 16 result for hosts that already own execution.

    This result never contains runtime-plan state, Runner, canonical reservation, or
    direct input authority.  A successful result means only that a normal Saved
    Blueprint v2 was materialized and revalidated/recompiled through the
    standard authoring boundary.
    """

    ok: bool
    phase: str
    terminal_reason: str
    request: GeneralizedMultiStageSelfAuthoringProductRequest
    decomposition: ConstrainedMultiStageDecompositionResult | None = None
    pre_advisor_replanning: BoundedCapabilityGapReplanningResult | None = None
    advisor_escalation: TypedAdvisorEscalationResult | None = None
    replanning: BoundedCapabilityGapReplanningResult | None = None
    authoring: GeneralizedMultiStageAuthoringResult | None = None
    error_code: str = ""
    detail: str = ""
    schema: str = GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PREPARATION_SCHEMA
    contract: str = GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PREPARATION_CONTRACT

    @property
    def saved_blueprint_path(self) -> str:
        if self.authoring is None:
            return ""
        return self.authoring.saved_path.as_posix()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "phase": self.phase,
            "terminal_reason": self.terminal_reason,
            "request": self.request.to_dict(),
            "decomposition": self.decomposition.to_dict() if self.decomposition is not None else None,
            "pre_advisor_replanning": self.pre_advisor_replanning.to_dict() if self.pre_advisor_replanning is not None else None,
            "advisor_escalation": self.advisor_escalation.to_dict() if self.advisor_escalation is not None else None,
            "replanning": self.replanning.to_dict() if self.replanning is not None else None,
            "authoring": self.authoring.to_dict() if self.authoring is not None else None,
            "saved_blueprint_path": self.saved_blueprint_path,
            "error_code": self.error_code,
            "detail": self.detail,
            "natural_language_decomposition_performed": bool(self.decomposition and self.decomposition.ok),
            "bounded_replanning_performed": bool(
                (self.pre_advisor_replanning and self.pre_advisor_replanning.revisions_used)
                or (self.replanning and self.replanning.revisions_used)
            ),
            "advisor_escalation_performed": bool(self.advisor_escalation and self.advisor_escalation.escalated),
            "normal_saved_blueprint_v2": bool(self.authoring is not None),
            "standard_validation_ok": bool(self.authoring and self.authoring.draft.standard_validation_ok),
            "standard_compile_preview_ok": bool(self.authoring and self.authoring.draft.standard_compile_preview_ok),
            "canonical_execution_performed": False,
            "runtime_plan_generated": False,
            "runner_created": False,
            "provider_direct_execution": False,
            "planner_input_authority": False,
            "shell_enabled": False,
        }


@dataclass(slots=True)
class GeneralizedMultiStageSelfAuthoringProductResult:
    ok: bool
    phase: str
    terminal_reason: str
    request: GeneralizedMultiStageSelfAuthoringProductRequest
    decomposition: ConstrainedMultiStageDecompositionResult | None = None
    pre_advisor_replanning: BoundedCapabilityGapReplanningResult | None = None
    advisor_escalation: TypedAdvisorEscalationResult | None = None
    replanning: BoundedCapabilityGapReplanningResult | None = None
    authoring: GeneralizedMultiStageAuthoringResult | None = None
    canonical_outcome: CanonicalApplicationRunOutcome | None = None
    verification: GeneralizedMultiStageProductVerification | None = None
    error_code: str = ""
    detail: str = ""
    schema: str = GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PRODUCT_SCHEMA
    contract: str = GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PRODUCT_CONTRACT

    @property
    def saved_blueprint_path(self) -> str:
        if self.authoring is None:
            return ""
        return self.authoring.saved_path.as_posix()

    @property
    def run_id(self) -> str:
        return self.canonical_outcome.run_id if self.canonical_outcome is not None else ""

    def to_dict(self) -> dict[str, Any]:
        outcome = self.canonical_outcome
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "phase": self.phase,
            "terminal_reason": self.terminal_reason,
            "request": self.request.to_dict(),
            "decomposition": self.decomposition.to_dict() if self.decomposition is not None else None,
            "pre_advisor_replanning": self.pre_advisor_replanning.to_dict() if self.pre_advisor_replanning is not None else None,
            "advisor_escalation": self.advisor_escalation.to_dict() if self.advisor_escalation is not None else None,
            "replanning": self.replanning.to_dict() if self.replanning is not None else None,
            "authoring": self.authoring.to_dict() if self.authoring is not None else None,
            "saved_blueprint_path": self.saved_blueprint_path,
            "run_id": self.run_id,
            "canonical_receipt": outcome.receipt.to_dict() if outcome is not None else None,
            "verification": self.verification.to_dict() if self.verification is not None else None,
            "error_code": self.error_code,
            "detail": self.detail,
            "natural_language_decomposition_performed": bool(self.decomposition and self.decomposition.ok),
            "bounded_replanning_performed": bool(
                (self.pre_advisor_replanning and self.pre_advisor_replanning.revisions_used)
                or (self.replanning and self.replanning.revisions_used)
            ),
            "advisor_escalation_performed": bool(self.advisor_escalation and self.advisor_escalation.escalated),
            "normal_saved_blueprint_v2_required": True,
            "standard_compiler_required": True,
            "canonical_application_service_required": True,
            "unique_runner_required": True,
            "provider_direct_execution": False,
            "provider_blueprint_mutation": False,
            "planner_runtime_plan_generation": False,
            "planner_runner_creation": False,
            "planner_input_authority": False,
            "shell_enabled": False,
            "second_runtime": False,
        }


def _preparation_fail(
    request: GeneralizedMultiStageSelfAuthoringProductRequest,
    *,
    phase: str,
    terminal_reason: str,
    error_code: str,
    detail: str = "",
    decomposition: ConstrainedMultiStageDecompositionResult | None = None,
    pre_advisor_replanning: BoundedCapabilityGapReplanningResult | None = None,
    advisor_escalation: TypedAdvisorEscalationResult | None = None,
    replanning: BoundedCapabilityGapReplanningResult | None = None,
    authoring: GeneralizedMultiStageAuthoringResult | None = None,
) -> GeneralizedMultiStageSelfAuthoringPreparationResult:
    return GeneralizedMultiStageSelfAuthoringPreparationResult(
        ok=False,
        phase=phase,
        terminal_reason=terminal_reason,
        request=request,
        decomposition=decomposition,
        pre_advisor_replanning=pre_advisor_replanning,
        advisor_escalation=advisor_escalation,
        replanning=replanning,
        authoring=authoring,
        error_code=str(error_code or terminal_reason),
        detail=str(detail or ""),
    )


def _fail(
    request: GeneralizedMultiStageSelfAuthoringProductRequest,
    *,
    phase: str,
    terminal_reason: str,
    error_code: str,
    detail: str = "",
    decomposition: ConstrainedMultiStageDecompositionResult | None = None,
    pre_advisor_replanning: BoundedCapabilityGapReplanningResult | None = None,
    advisor_escalation: TypedAdvisorEscalationResult | None = None,
    replanning: BoundedCapabilityGapReplanningResult | None = None,
    authoring: GeneralizedMultiStageAuthoringResult | None = None,
    canonical_outcome: CanonicalApplicationRunOutcome | None = None,
    verification: GeneralizedMultiStageProductVerification | None = None,
) -> GeneralizedMultiStageSelfAuthoringProductResult:
    return GeneralizedMultiStageSelfAuthoringProductResult(
        ok=False,
        phase=phase,
        terminal_reason=terminal_reason,
        request=request,
        decomposition=decomposition,
        pre_advisor_replanning=pre_advisor_replanning,
        advisor_escalation=advisor_escalation,
        replanning=replanning,
        authoring=authoring,
        canonical_outcome=canonical_outcome,
        verification=verification,
        error_code=str(error_code or terminal_reason),
        detail=str(detail or ""),
    )


def _default_verification(outcome: CanonicalApplicationRunOutcome) -> GeneralizedMultiStageProductVerification:
    result_ok = bool(outcome.result is not None and getattr(outcome.result, "ok", False))
    receipt_ok = bool(outcome.receipt.ok)
    identity_ok = bool(outcome.receipt.identity_match)
    standard_compiler = bool(outcome.receipt.standard_compiler)
    unique_runner = bool(outcome.receipt.unique_runner and not outcome.receipt.second_runner)
    ok = receipt_ok and result_ok and identity_ok and standard_compiler and unique_runner
    return GeneralizedMultiStageProductVerification(
        ok=ok,
        code=("CANONICAL_TERMINAL_SUCCESS" if ok else "CANONICAL_TERMINAL_VERIFICATION_FAILED"),
        diagnostics={
            "receipt_ok": receipt_ok,
            "result_ok": result_ok,
            "identity_match": identity_ok,
            "standard_compiler": standard_compiler,
            "unique_runner": unique_runner,
            "terminal_reason": outcome.receipt.terminal_reason,
        },
        independent_external_ground_truth=False,
    )


def _annotate_product_provenance(
    path: Path,
    registry: NodeRegistry,
    *,
    request: GeneralizedMultiStageSelfAuthoringProductRequest,
    final_plan: GeneralizedMultiStageCompositionPlan,
    decomposition: ConstrainedMultiStageDecompositionResult,
    pre_advisor_replanning: BoundedCapabilityGapReplanningResult | None,
    advisor_escalation: TypedAdvisorEscalationResult | None,
    replanning: BoundedCapabilityGapReplanningResult | None,
) -> None:
    project = load_blueprint_v2(path)
    meta = dict(project.meta or {})
    base = dict(meta.get("generalized_multi_stage_authoring", {}) or {})
    base.update(
        {
            "natural_language_decomposition_performed": True,
            "bounded_replanning_performed": bool(
                (pre_advisor_replanning and pre_advisor_replanning.revisions_used)
                or (replanning and replanning.revisions_used)
            ),
            "advisor_escalation_performed": bool(advisor_escalation and advisor_escalation.escalated),
            "runtime_authority": False,
            "input_authority": False,
        }
    )
    meta["generalized_multi_stage_authoring"] = base
    meta["generalized_multi_stage_self_authoring_product"] = {
        "schema": GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PRODUCT_SCHEMA,
        "contract": GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PRODUCT_CONTRACT,
        "goal_id": final_plan.goal_id,
        "goal_text_sha256": _sha256_text(" ".join(request.raw_goal_text.strip().split())),
        "locale": request.locale,
        "decomposition_request_id": decomposition.request_id,
        "decomposition_request_sha256": decomposition.request_sha256,
        "decomposition_response_sha256": decomposition.response_sha256,
        "provider_id": decomposition.provider_id,
        "model_id": decomposition.model_id,
        "catalog_revision": final_plan.catalog.catalog_revision,
        "final_plan_id": final_plan.plan_id,
        "pre_advisor_replanning_terminal_reason": (
            pre_advisor_replanning.terminal_reason if pre_advisor_replanning is not None else "NOT_USED"
        ),
        "pre_advisor_replanning_revision_ids": (
            [item.revision_id for item in pre_advisor_replanning.revisions]
            if pre_advisor_replanning is not None else []
        ),
        "advisor_escalation_performed": bool(advisor_escalation and advisor_escalation.escalated),
        "advisor_trigger": (advisor_escalation.trigger if advisor_escalation is not None else ""),
        "advisor_request_id": (advisor_escalation.request_id if advisor_escalation is not None else ""),
        "advisor_request_sha256": (advisor_escalation.request_sha256 if advisor_escalation is not None else ""),
        "advisor_response_sha256": (advisor_escalation.response_sha256 if advisor_escalation is not None else ""),
        "advisor_provider_id": (advisor_escalation.provider_id if advisor_escalation is not None else ""),
        "advisor_model_id": (advisor_escalation.model_id if advisor_escalation is not None else ""),
        "advisor_consultation_index": int(advisor_escalation.consultation_index if advisor_escalation is not None else 0),
        "advisor_advice_persisted": False,
        "replanning_terminal_reason": (replanning.terminal_reason if replanning is not None else "NO_REPLANNING_REQUIRED"),
        "replanning_revision_ids": (
            [item.revision_id for item in replanning.revisions] if replanning is not None else []
        ),
        "replanning_revisions_used": int(replanning.revisions_used if replanning is not None else 0),
        "raw_goal_text_persisted": False,
        "provider_direct_execution": False,
        "provider_blueprint_mutation": False,
        "planner_runtime_plan_generation": False,
        "planner_runner_creation": False,
        "planner_input_authority": False,
        "canonical_application_execution_required": True,
    }
    project.meta = meta
    save_blueprint_v2(project, path)

    # Metadata decoration is not allowed to change executable validity.  Re-run
    # the normal validator and authoring compiler before canonical execution.
    reloaded = load_blueprint_v2(path)
    validation = validate_blueprint_v2(reloaded, registry, source_path=path)
    if not validation.ok:
        raise ValueError("PHASE16D_POST_ANNOTATION_STANDARD_VALIDATION_FAILED")
    compile_blueprint_authoring_preview(reloaded, registry, source_path=path)


def _continuation_decomposition_from_replanning(
    decomposition: ConstrainedMultiStageDecompositionResult,
    replanning: BoundedCapabilityGapReplanningResult,
) -> ConstrainedMultiStageDecompositionResult:
    if replanning.final_plan is None:
        raise ValueError("PHASE18A_REPLANNING_CONTINUATION_PLAN_REQUIRED")
    return ConstrainedMultiStageDecompositionResult(
        ok=True,
        goal_id=decomposition.goal_id,
        request_id=decomposition.request_id,
        request_sha256=decomposition.request_sha256,
        response_sha256=decomposition.response_sha256,
        provider_id=decomposition.provider_id,
        model_id=decomposition.model_id,
        provider_elapsed_ms=decomposition.provider_elapsed_ms,
        provider_timeout_ms=decomposition.provider_timeout_ms,
        provider_finish_reason=decomposition.provider_finish_reason,
        catalog_revision=replanning.final_plan.catalog.catalog_revision,
        candidate=deepcopy(replanning.final_candidate),
        plan=replanning.final_plan,
    )


def prepare_generalized_multi_stage_self_authoring_blueprint(
    request: GeneralizedMultiStageSelfAuthoringProductRequest,
    registry: NodeRegistry,
    *,
    decomposition_provider: ConstrainedGoalModelProvider | None,
    replanning_provider: ConstrainedGoalModelProvider | None = None,
    advisor_provider: ConstrainedGoalModelProvider | None = None,
    consultation_budget: AdvisorConsultationBudget | None = None,
) -> GeneralizedMultiStageSelfAuthoringPreparationResult:
    """Prepare one normal Saved Blueprint for an external canonical host.

    This is the authoring half of the sealed Phase 16D product gate.  It exists
    for Resident and other application hosts that already own canonical
    lifecycle, admission, execution, cleanup, and cruise/active transitions.
    It never reserves or executes a canonical run itself.
    """

    target = request.target_path()
    if target.exists() and not request.overwrite_target:
        return _preparation_fail(
            request,
            phase=PHASE_MATERIALIZATION,
            terminal_reason=TERMINAL_MATERIALIZATION_FAILED,
            error_code="PHASE16D_TARGET_ALREADY_EXISTS",
            detail=target.as_posix(),
        )

    capability_paths = tuple(request.capability_blueprint_paths)
    decomposition = decompose_natural_language_multi_stage_goal(
        request.raw_goal_text,
        request.locale,
        registry,
        project_name=request.project_name,
        provider=decomposition_provider,
        provider_id=request.provider_id,
        model_id=request.model_id,
        capability_blueprint_paths=capability_paths,
        provider_timeout_ms=request.provider_timeout_ms,
        max_stages=request.max_stages,
        max_connections=request.max_connections,
        required_stage_capability_ids=request.required_stage_capability_ids,
    )
    if not decomposition.ok or decomposition.plan is None:
        return _preparation_fail(
            request,
            phase=PHASE_DECOMPOSITION,
            terminal_reason=TERMINAL_DECOMPOSITION_FAILED,
            error_code=decomposition.error_code or "PHASE16D_DECOMPOSITION_FAILED",
            detail=decomposition.detail,
            decomposition=decomposition,
        )

    pre_advisor_replanning: BoundedCapabilityGapReplanningResult | None = None
    advisor_escalation: TypedAdvisorEscalationResult | None = None
    replanning: BoundedCapabilityGapReplanningResult | None = None
    final_plan = decomposition.plan
    if not final_plan.ready_for_materialization:
        replanning = replan_capability_gaps_bounded(
            decomposition,
            request.raw_goal_text,
            request.locale,
            registry,
            project_name=request.project_name,
            provider=(replanning_provider if replanning_provider is not None else decomposition_provider),
            provider_id=request.provider_id,
            model_id=request.model_id,
            capability_blueprint_paths=capability_paths,
            provider_timeout_ms=request.provider_timeout_ms,
            max_revisions=request.max_revisions,
            max_stages=request.max_stages,
            max_connections=request.max_connections,
            required_stage_capability_ids=request.required_stage_capability_ids,
        )
        if not replanning.ok:
            return _preparation_fail(
                request,
                phase=PHASE_REPLANNING,
                terminal_reason=TERMINAL_REPLANNING_FAILED,
                error_code=replanning.error_code or "PHASE16D_REPLANNING_FAILED",
                detail=replanning.detail,
                decomposition=decomposition,
                replanning=replanning,
            )

        if not replanning.ready_for_materialization or replanning.final_plan is None:
            if not request.enable_advisor_escalation:
                return _preparation_fail(
                    request,
                    phase=PHASE_REPLANNING,
                    terminal_reason=TERMINAL_REPLANNING_UNRESOLVED,
                    error_code="PHASE16D_CAPABILITY_GAPS_UNRESOLVED",
                    detail=replanning.terminal_reason,
                    decomposition=decomposition,
                    replanning=replanning,
                )

            pre_advisor_replanning = replanning
            try:
                budget = consultation_budget or AdvisorConsultationBudget(
                    max_per_root_goal=int(request.max_consultations)
                )
            except Exception as exc:
                return _preparation_fail(
                    request,
                    phase=PHASE_REPLANNING,
                    terminal_reason=TERMINAL_REPLANNING_FAILED,
                    error_code="PHASE18A_ADVISOR_BUDGET_INVALID",
                    detail=f"{type(exc).__name__}: {exc}",
                    decomposition=decomposition,
                    pre_advisor_replanning=pre_advisor_replanning,
                    replanning=replanning,
                )

            current_plan = pre_advisor_replanning.final_plan
            if current_plan is None:
                return _preparation_fail(
                    request,
                    phase=PHASE_REPLANNING,
                    terminal_reason=TERMINAL_REPLANNING_FAILED,
                    error_code="PHASE18A_ADVISOR_CURRENT_PLAN_REQUIRED",
                    decomposition=decomposition,
                    pre_advisor_replanning=pre_advisor_replanning,
                    replanning=replanning,
                )

            advisor_escalation = consult_typed_advisor(
                root_goal_id=decomposition.goal_id,
                goal_text=request.raw_goal_text,
                locale=request.locale,
                trigger=consultation_trigger_for_replanning_terminal(
                    pre_advisor_replanning.terminal_reason
                ),
                current_plan_id=current_plan.plan_id,
                current_candidate=pre_advisor_replanning.final_candidate,
                gaps=current_plan.gaps,
                catalog=current_plan.catalog,
                provider=advisor_provider,
                provider_id=request.advisor_provider_id,
                model_id=request.advisor_model_id,
                timeout_ms=request.advisor_timeout_ms,
                consultation_budget=budget,
                max_consultations=int(request.max_consultations),
                prior_replanning_summary={
                    "terminal_reason": pre_advisor_replanning.terminal_reason,
                    "revisions_used": pre_advisor_replanning.revisions_used,
                    "revision_ids": [item.revision_id for item in pre_advisor_replanning.revisions],
                    "remaining_gap_codes": [item.code for item in pre_advisor_replanning.remaining_gaps],
                },
            )
            if not advisor_escalation.ok:
                return _preparation_fail(
                    request,
                    phase=PHASE_REPLANNING,
                    terminal_reason=TERMINAL_REPLANNING_FAILED,
                    error_code=advisor_escalation.error_code or "PHASE18A_ADVISOR_FAILED",
                    detail=advisor_escalation.detail,
                    decomposition=decomposition,
                    pre_advisor_replanning=pre_advisor_replanning,
                    advisor_escalation=advisor_escalation,
                    replanning=replanning,
                )
            if advisor_escalation.needs_clarification:
                return _preparation_fail(
                    request,
                    phase=PHASE_REPLANNING,
                    terminal_reason=TERMINAL_REPLANNING_UNRESOLVED,
                    error_code="PHASE18A_ADVISOR_CLARIFICATION_REQUIRED",
                    detail="advisor requested clarification; no Blueprint materialized",
                    decomposition=decomposition,
                    pre_advisor_replanning=pre_advisor_replanning,
                    advisor_escalation=advisor_escalation,
                    replanning=replanning,
                )

            continuation = _continuation_decomposition_from_replanning(
                decomposition, pre_advisor_replanning
            )
            replanning = replan_capability_gaps_bounded(
                continuation,
                request.raw_goal_text,
                request.locale,
                registry,
                project_name=request.project_name,
                provider=(replanning_provider if replanning_provider is not None else decomposition_provider),
                provider_id=request.provider_id,
                model_id=request.model_id,
                capability_blueprint_paths=capability_paths,
                provider_timeout_ms=request.provider_timeout_ms,
                max_revisions=request.max_revisions,
                max_stages=request.max_stages,
                max_connections=request.max_connections,
                required_stage_capability_ids=request.required_stage_capability_ids,
                advisory_context=advisor_escalation.advisory_context,
            )
            if not replanning.ok:
                return _preparation_fail(
                    request,
                    phase=PHASE_REPLANNING,
                    terminal_reason=TERMINAL_REPLANNING_FAILED,
                    error_code=replanning.error_code or "PHASE18A_ADVISORY_REPLANNING_FAILED",
                    detail=replanning.detail,
                    decomposition=decomposition,
                    pre_advisor_replanning=pre_advisor_replanning,
                    advisor_escalation=advisor_escalation,
                    replanning=replanning,
                )
            if not replanning.ready_for_materialization or replanning.final_plan is None:
                return _preparation_fail(
                    request,
                    phase=PHASE_REPLANNING,
                    terminal_reason=TERMINAL_REPLANNING_UNRESOLVED,
                    error_code="PHASE18A_ADVISORY_REPLANNING_UNRESOLVED",
                    detail=replanning.terminal_reason,
                    decomposition=decomposition,
                    pre_advisor_replanning=pre_advisor_replanning,
                    advisor_escalation=advisor_escalation,
                    replanning=replanning,
                )

        final_plan = replanning.final_plan

    try:
        authoring = materialize_generalized_multi_stage_blueprint(
            final_plan,
            registry,
            target_path=target,
            seed_blueprint_path=request.seed_blueprint_path,
        )
        _annotate_product_provenance(
            target,
            registry,
            request=request,
            final_plan=final_plan,
            decomposition=decomposition,
            pre_advisor_replanning=pre_advisor_replanning,
            advisor_escalation=advisor_escalation,
            replanning=replanning,
        )
    except Exception as exc:
        return _preparation_fail(
            request,
            phase=PHASE_MATERIALIZATION,
            terminal_reason=TERMINAL_MATERIALIZATION_FAILED,
            error_code="PHASE16D_MATERIALIZATION_FAILED",
            detail=f"{type(exc).__name__}: {exc}",
            decomposition=decomposition,
            pre_advisor_replanning=pre_advisor_replanning,
            advisor_escalation=advisor_escalation,
            replanning=replanning,
        )

    return GeneralizedMultiStageSelfAuthoringPreparationResult(
        ok=True,
        phase=PHASE_MATERIALIZATION,
        terminal_reason="MATERIALIZED",
        request=request,
        decomposition=decomposition,
        pre_advisor_replanning=pre_advisor_replanning,
        advisor_escalation=advisor_escalation,
        replanning=replanning,
        authoring=authoring,
    )


def run_generalized_multi_stage_self_authoring_product(
    request: GeneralizedMultiStageSelfAuthoringProductRequest,
    registry: NodeRegistry,
    *,
    decomposition_provider: ConstrainedGoalModelProvider | None,
    replanning_provider: ConstrainedGoalModelProvider | None = None,
    advisor_provider: ConstrainedGoalModelProvider | None = None,
    consultation_budget: AdvisorConsultationBudget | None = None,
    application_service: CanonicalApplicationRunService | None = None,
    postcondition_verifier: PostconditionVerifier | None = None,
) -> GeneralizedMultiStageSelfAuthoringProductResult:
    """Compose, save, canonically execute, and verify one complex Goal.

    The providers remain candidate-only.  The only execution boundary used here
    is ``CanonicalApplicationRunService.reserve/execute``.
    """

    prepared = prepare_generalized_multi_stage_self_authoring_blueprint(
        request,
        registry,
        decomposition_provider=decomposition_provider,
        replanning_provider=replanning_provider,
        advisor_provider=advisor_provider,
        consultation_budget=consultation_budget,
    )
    decomposition = prepared.decomposition
    pre_advisor_replanning = prepared.pre_advisor_replanning
    advisor_escalation = prepared.advisor_escalation
    replanning = prepared.replanning
    authoring = prepared.authoring
    if not prepared.ok or authoring is None:
        return _fail(
            request,
            phase=prepared.phase,
            terminal_reason=prepared.terminal_reason,
            error_code=prepared.error_code or prepared.terminal_reason,
            detail=prepared.detail,
            decomposition=decomposition,
            pre_advisor_replanning=pre_advisor_replanning,
            advisor_escalation=advisor_escalation,
            replanning=replanning,
            authoring=authoring,
        )

    target = request.target_path()
    service = application_service or CanonicalApplicationRunService()
    canonical_request = CanonicalApplicationRunRequest(
        project_path=target,
        max_steps=request.max_steps,
        run_timeout_ms=request.run_timeout_ms,
        self_check=request.self_check,
        skip_wait=request.skip_wait,
        execution_mode=request.execution_mode,
        operator_confirmed_real_input=request.operator_confirmed_real_input,
        operator_confirmed_target_preparation=request.operator_confirmed_target_preparation,
        emergency_stop_armed=request.emergency_stop_armed,
        human_takeover_priority=request.human_takeover_priority,
        requested_run_id=request.requested_run_id,
        source_surface="phase16d_generalized_multi_stage_self_authoring_product",
        event_retention=request.event_retention,
    )
    try:
        ticket = service.reserve(canonical_request)
    except CanonicalApplicationAdmissionError as exc:
        return _fail(
            request,
            phase=PHASE_CANONICAL_EXECUTION,
            terminal_reason=TERMINAL_CANONICAL_ADMISSION_FAILED,
            error_code=exc.code,
            detail=exc.detail,
            decomposition=decomposition,
            pre_advisor_replanning=pre_advisor_replanning,
            advisor_escalation=advisor_escalation,
            replanning=replanning,
            authoring=authoring,
        )
    except Exception as exc:
        return _fail(
            request,
            phase=PHASE_CANONICAL_EXECUTION,
            terminal_reason=TERMINAL_CANONICAL_ADMISSION_FAILED,
            error_code="PHASE16D_CANONICAL_ADMISSION_EXCEPTION",
            detail=f"{type(exc).__name__}: {exc}",
            decomposition=decomposition,
            pre_advisor_replanning=pre_advisor_replanning,
            advisor_escalation=advisor_escalation,
            replanning=replanning,
            authoring=authoring,
        )

    try:
        outcome = service.execute(ticket)
    except Exception as exc:
        # The canonical service remains responsible for reservation/run cleanup.
        # We do not fabricate input release or terminal runtime facts here.
        return _fail(
            request,
            phase=PHASE_CANONICAL_EXECUTION,
            terminal_reason=TERMINAL_CANONICAL_EXECUTION_FAILED,
            error_code="PHASE16D_CANONICAL_EXECUTION_EXCEPTION",
            detail=f"{type(exc).__name__}: {exc}",
            decomposition=decomposition,
            pre_advisor_replanning=pre_advisor_replanning,
            advisor_escalation=advisor_escalation,
            replanning=replanning,
            authoring=authoring,
        )

    verifier = postcondition_verifier or _default_verification
    try:
        verification = verifier(outcome)
    except Exception as exc:
        verification = GeneralizedMultiStageProductVerification(
            ok=False,
            code="PHASE16D_POSTCONDITION_VERIFIER_EXCEPTION",
            detail=f"{type(exc).__name__}: {exc}",
        )
    if not isinstance(verification, GeneralizedMultiStageProductVerification):
        verification = GeneralizedMultiStageProductVerification(
            ok=False,
            code="PHASE16D_POSTCONDITION_VERIFIER_RESULT_INVALID",
            detail=type(verification).__name__,
        )

    if not outcome.receipt.ok or outcome.result is None or not bool(getattr(outcome.result, "ok", False)):
        return _fail(
            request,
            phase=PHASE_CANONICAL_EXECUTION,
            terminal_reason=TERMINAL_CANONICAL_EXECUTION_FAILED,
            error_code="PHASE16D_CANONICAL_RESULT_FAILED",
            detail=outcome.receipt.error or outcome.receipt.terminal_reason,
            decomposition=decomposition,
            pre_advisor_replanning=pre_advisor_replanning,
            advisor_escalation=advisor_escalation,
            replanning=replanning,
            authoring=authoring,
            canonical_outcome=outcome,
            verification=verification,
        )
    if not verification.ok:
        return _fail(
            request,
            phase=PHASE_POSTCONDITION,
            terminal_reason=TERMINAL_POSTCONDITION_FAILED,
            error_code=verification.code or "PHASE16D_POSTCONDITION_FAILED",
            detail=verification.detail,
            decomposition=decomposition,
            pre_advisor_replanning=pre_advisor_replanning,
            advisor_escalation=advisor_escalation,
            replanning=replanning,
            authoring=authoring,
            canonical_outcome=outcome,
            verification=verification,
        )

    return GeneralizedMultiStageSelfAuthoringProductResult(
        ok=True,
        phase=PHASE_COMPLETE,
        terminal_reason=TERMINAL_COMPLETE,
        request=request,
        decomposition=decomposition,
        pre_advisor_replanning=pre_advisor_replanning,
        advisor_escalation=advisor_escalation,
        replanning=replanning,
        authoring=authoring,
        canonical_outcome=outcome,
        verification=verification,
    )


__all__ = [
    "GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PRODUCT_SCHEMA",
    "GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PRODUCT_REQUEST_SCHEMA",
    "GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PRODUCT_VERIFICATION_SCHEMA",
    "GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PREPARATION_SCHEMA",
    "GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PREPARATION_CONTRACT",
    "GENERALIZED_MULTI_STAGE_SELF_AUTHORING_PRODUCT_CONTRACT",
    "GeneralizedMultiStageSelfAuthoringProductRequest",
    "GeneralizedMultiStageSelfAuthoringPreparationResult",
    "GeneralizedMultiStageProductVerification",
    "GeneralizedMultiStageSelfAuthoringProductResult",
    "prepare_generalized_multi_stage_self_authoring_blueprint",
    "run_generalized_multi_stage_self_authoring_product",
]
