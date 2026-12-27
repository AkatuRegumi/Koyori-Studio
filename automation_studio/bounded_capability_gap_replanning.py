from __future__ import annotations

"""Phase 16C bounded, verified CapabilityGap replanning.

This module adds a *correction loop* around the Phase 16B schema-constrained
multi-stage decomposition boundary.  It does not add a planner runtime, Runner,
RuntimePlan, Blueprint mutation, input, shell, or execution authority.

A provider receives only the current typed candidate, the exact CapabilityGap
facts produced by Phase 16A, a read-only capability-catalog projection, and an
immutable summary of prior revisions.  Every proposed revision is parsed by the
same Phase 16B candidate contract and rebuilt through the Phase 16A capability
discovery/composition boundary.  Replanning is bounded by a hard revision
budget and terminates early on no-progress or proposal cycles.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from automation_studio.capability_discovery import (
    CapabilityGap,
    build_capability_catalog_snapshot,
)
from automation_studio.constrained_multi_stage_goal_decomposition import (
    CONSTRAINED_MULTI_STAGE_DECOMPOSITION_CANDIDATE_SCHEMA,
    DEFAULT_MAX_CONNECTIONS,
    DEFAULT_MAX_STAGES,
    ConstrainedMultiStageDecompositionError,
    ConstrainedMultiStageDecompositionResult,
    _bounded_stage_id_allowlist,
    _catalog_projection,
    _invoke_provider_bounded,
    _strict_candidate,
)
from automation_studio.generalized_multi_stage_authoring import (
    GeneralizedMultiStageCompositionPlan,
    plan_generalized_multi_stage_composition,
)
from automation_studio.natural_language_goal_adapter import (
    ConstrainedGoalModelProvider,
    ConstrainedGoalModelProviderResult,
)
from automation_studio.nodes import NodeRegistry


BOUNDED_CAPABILITY_GAP_REPLAN_REQUEST_SCHEMA = "bounded_capability_gap_replan_request_v0_1"
BOUNDED_CAPABILITY_GAP_REPLAN_RESULT_SCHEMA = "bounded_capability_gap_replan_result_v0_1"
BOUNDED_CAPABILITY_GAP_REPLAN_REVISION_SCHEMA = "bounded_capability_gap_replan_revision_v0_1"
BOUNDED_CAPABILITY_GAP_REPLAN_CONTRACT = (
    "phase16b_candidate_plus_phase16a_capability_gap_feedback_catalog_revision_bound_"
    "immutable_revision_history_hard_revision_budget_every_revision_revalidated_through_"
    "typed_capability_discovery_and_composition_no_progress_and_cycle_stop_candidate_only_"
    "no_blueprint_mutation_no_runtimeplan_no_runner_no_dispatch_no_input_no_shell_"
    "no_memory_write_no_direct_execution_optional_untrusted_typed_advisory_context_v0_2"
)

DEFAULT_MAX_REVISIONS = 3
MAX_REVISIONS = 8
MAX_TOTAL_PROVIDER_TIMEOUT_MS = 120_000


class BoundedCapabilityGapReplanningError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "BOUNDED_CAPABILITY_GAP_REPLANNING_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _sha256_payload(value: Any) -> str:
    return sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _stable_id(prefix: str, value: Any, *, length: int = 32) -> str:
    return f"{prefix}." + _sha256_payload(value)[:length]


def _gap_signature(gaps: Iterable[CapabilityGap]) -> tuple[tuple[str, str, str], ...]:
    return tuple((item.requirement_id, item.code, item.detail) for item in gaps)




def _validated_advisory_context(value: Mapping[str, Any] | None) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise BoundedCapabilityGapReplanningError("CAPABILITY_REPLAN_ADVISORY_CONTEXT_INVALID")
    data = deepcopy(dict(value))
    if str(data.get("schema", "") or "") != "typed_advisor_context_v0_1":
        raise BoundedCapabilityGapReplanningError("CAPABILITY_REPLAN_ADVISORY_CONTEXT_SCHEMA_INVALID")
    authority = data.get("authority")
    if not isinstance(authority, Mapping):
        raise BoundedCapabilityGapReplanningError("CAPABILITY_REPLAN_ADVISORY_AUTHORITY_INVALID")
    expected_false = {
        "blueprint_mutation", "runtime_plan", "runner", "dispatch", "real_input",
        "shell", "memory_write", "direct_execution", "tool_calls",
    }
    if authority.get("advisory_only") is not True or any(bool(authority.get(key, False)) for key in expected_false):
        raise BoundedCapabilityGapReplanningError("CAPABILITY_REPLAN_ADVISORY_AUTHORITY_VIOLATION")
    allowed = {
        "schema", "contract", "root_goal_id", "trigger", "consultation_index",
        "request_id", "request_sha256", "response_sha256", "provider_id", "model_id",
        "summary", "recommendations", "suggested_capability_ids", "risks", "confidence",
        "needs_clarification", "authority",
    }
    additional = sorted(set(data) - allowed)
    if additional:
        raise BoundedCapabilityGapReplanningError(
            "CAPABILITY_REPLAN_ADVISORY_CONTEXT_ADDITIONAL_FIELD", ",".join(additional)
        )
    return data

def _safe_selection_projection(plan: GeneralizedMultiStageCompositionPlan) -> list[dict[str, Any]]:
    return [
        {
            "stage_id": item.stage_id,
            "descriptor_id": item.descriptor_id,
            "capability_id": item.capability_id,
            "source_kind": item.source_kind,
            "selection_role": item.selection_role,
            "revision_or_hash": item.revision_or_hash,
        }
        for item in plan.selections
    ]


def _candidate_plan_shape(candidate: dict[str, Any]) -> dict[str, Any]:
    return {
        "entry_stage_id": _stable_text(candidate.get("entry_stage_id")),
        "stages": [
            {
                "stage_id": _stable_text(item.get("stage_id")),
                "object_id": _stable_text(item.get("object_id")),
                "capability_id": _stable_text(item.get("capability_id")),
            }
            for item in list(candidate.get("stages", []) or [])
            if isinstance(item, dict)
        ],
        "connections": [
            {
                "connection_id": _stable_text(item.get("connection_id")),
                "kind": _stable_text(item.get("kind")),
                "src_stage_id": _stable_text(item.get("src_stage_id")),
                "src_port": _stable_text(item.get("src_port")),
                "dst_stage_id": _stable_text(item.get("dst_stage_id")),
                "dst_port": _stable_text(item.get("dst_port")),
            }
            for item in list(candidate.get("connections", []) or [])
            if isinstance(item, dict)
        ],
    }


def _plan_shape(plan: GeneralizedMultiStageCompositionPlan) -> dict[str, Any]:
    return {
        "entry_stage_id": plan.entry_stage_id,
        "stages": [
            {
                "stage_id": item.stage_id,
                "object_id": item.object_id,
                "capability_id": item.requirement.capability_id,
            }
            for item in plan.stages
        ],
        "connections": [
            {
                "connection_id": item.connection_id,
                "kind": item.kind,
                "src_stage_id": item.src_stage_id,
                "src_port": item.src_port,
                "dst_stage_id": item.dst_stage_id,
                "dst_port": item.dst_port,
            }
            for item in plan.connections
        ],
    }


def _response_schema(
    max_stages: int,
    max_connections: int,
    *,
    catalog_revision: str,
    required_stage_capability_ids: tuple[str, ...] = (),
) -> dict[str, Any]:
    required_sequence = tuple(_stable_text(item) for item in required_stage_capability_ids if _stable_text(item))
    effective_stage_count = len(required_sequence) if required_sequence else int(max_stages)
    stage_ids = _bounded_stage_id_allowlist(effective_stage_count)
    stage_min = len(required_sequence) if required_sequence else 2
    stage_max = len(required_sequence) if required_sequence else int(max_stages)
    return {
        "schema_id": CONSTRAINED_MULTI_STAGE_DECOMPOSITION_CANDIDATE_SCHEMA,
        "additional_properties": False,
        "required": ["schema", "catalog_revision", "entry_stage_id", "stages", "connections"],
        "stage_count": {"min": stage_min, "max": stage_max},
        "connection_count": {"min": 0, "max": int(max_connections)},
        "stage_id_allowlist": stage_ids,
        "entry_stage_id_exact": stage_ids[0] if stage_ids else "",
        "stage_fields": ["stage_id", "object_id", "capability_id"],
        "connection_fields": [
            "connection_id",
            "kind",
            "src_stage_id",
            "src_port",
            "dst_stage_id",
            "dst_port",
        ],
        "connection_kind_enum": ["exec", "data", "resource"],
        "catalog_revision_exact": _stable_text(catalog_revision),
        "required_stage_capability_ids": list(required_sequence),
        "capability_id_allowlist": list(dict.fromkeys(required_sequence)),
        "provider_may_create_capabilities": False,
        "provider_may_supply_params": False,
        "provider_may_execute": False,
    }


@dataclass(frozen=True, slots=True)
class CapabilityGapReplanRevision:
    revision_index: int
    revision_id: str
    parent_revision_id: str
    request_id: str
    request_sha256: str
    response_sha256: str
    catalog_revision: str
    input_plan_id: str
    output_plan_id: str
    input_candidate_json: str
    output_candidate_json: str
    input_gaps: tuple[CapabilityGap, ...]
    output_gaps: tuple[CapabilityGap, ...]
    provider_id: str
    model_id: str
    provider_elapsed_ms: int
    provider_timeout_ms: int
    provider_finish_reason: str
    ready_for_materialization: bool
    advisory_context_sha256: str = ""
    schema: str = BOUNDED_CAPABILITY_GAP_REPLAN_REVISION_SCHEMA

    @property
    def input_candidate(self) -> dict[str, Any]:
        return json.loads(self.input_candidate_json)

    @property
    def output_candidate(self) -> dict[str, Any]:
        return json.loads(self.output_candidate_json)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "revision_index": int(self.revision_index),
            "revision_id": self.revision_id,
            "parent_revision_id": self.parent_revision_id,
            "request_id": self.request_id,
            "request_sha256": self.request_sha256,
            "response_sha256": self.response_sha256,
            "catalog_revision": self.catalog_revision,
            "input_plan_id": self.input_plan_id,
            "output_plan_id": self.output_plan_id,
            "input_candidate": self.input_candidate,
            "output_candidate": self.output_candidate,
            "input_gaps": [item.to_dict() for item in self.input_gaps],
            "output_gaps": [item.to_dict() for item in self.output_gaps],
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "provider_elapsed_ms": int(self.provider_elapsed_ms),
            "provider_timeout_ms": int(self.provider_timeout_ms),
            "provider_finish_reason": self.provider_finish_reason,
            "ready_for_materialization": bool(self.ready_for_materialization),
            "advisory_context_sha256": self.advisory_context_sha256,
            "advisory_context_used": bool(self.advisory_context_sha256),
            "immutable": True,
        }


@dataclass(frozen=True, slots=True)
class BoundedCapabilityGapReplanningResult:
    ok: bool
    resolved: bool = False
    goal_id: str = ""
    catalog_revision: str = ""
    initial_plan_id: str = ""
    final_plan: GeneralizedMultiStageCompositionPlan | None = None
    final_candidate_json: str = "{}"
    revisions: tuple[CapabilityGapReplanRevision, ...] = ()
    max_revisions: int = DEFAULT_MAX_REVISIONS
    terminal_reason: str = ""
    error_code: str = ""
    detail: str = ""
    schema: str = BOUNDED_CAPABILITY_GAP_REPLAN_RESULT_SCHEMA
    contract: str = BOUNDED_CAPABILITY_GAP_REPLAN_CONTRACT

    @property
    def revisions_used(self) -> int:
        return len(self.revisions)

    @property
    def ready_for_materialization(self) -> bool:
        return bool(self.ok and self.resolved and self.final_plan is not None and self.final_plan.ready_for_materialization)

    @property
    def final_candidate(self) -> dict[str, Any]:
        return json.loads(self.final_candidate_json)

    @property
    def remaining_gaps(self) -> tuple[CapabilityGap, ...]:
        if self.final_plan is None:
            return ()
        return tuple(self.final_plan.gaps)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "resolved": bool(self.resolved),
            "goal_id": self.goal_id,
            "catalog_revision": self.catalog_revision,
            "initial_plan_id": self.initial_plan_id,
            "final_plan": self.final_plan.to_dict() if self.final_plan is not None else None,
            "final_candidate": self.final_candidate,
            "revisions": [item.to_dict() for item in self.revisions],
            "revisions_used": self.revisions_used,
            "max_revisions": int(self.max_revisions),
            "terminal_reason": self.terminal_reason,
            "error_code": self.error_code,
            "detail": self.detail,
            "ready_for_materialization": self.ready_for_materialization,
            "remaining_gaps": [item.to_dict() for item in self.remaining_gaps],
            "bounded_replanning_performed": bool(self.revisions),
            "revision_history_immutable": True,
            "candidate_only": True,
            "blueprint_mutated": False,
            "runtime_plan_generated": False,
            "runner_created": False,
            "dispatch_authority": False,
            "input_authority": False,
            "shell_enabled": False,
            "memory_write": False,
            "provider_direct_execution": False,
        }


def _result(
    ok: bool,
    *,
    initial: ConstrainedMultiStageDecompositionResult,
    max_revisions: int,
    final_plan: GeneralizedMultiStageCompositionPlan | None = None,
    final_candidate: dict[str, Any] | None = None,
    revisions: Iterable[CapabilityGapReplanRevision] = (),
    resolved: bool = False,
    terminal_reason: str = "",
    error_code: str = "",
    detail: str = "",
) -> BoundedCapabilityGapReplanningResult:
    plan = final_plan if final_plan is not None else initial.plan
    candidate = deepcopy(final_candidate if final_candidate is not None else initial.candidate)
    catalog_revision = ""
    initial_plan_id = ""
    if initial.plan is not None:
        catalog_revision = initial.plan.catalog.catalog_revision
        initial_plan_id = initial.plan.plan_id
    elif initial.catalog_revision:
        catalog_revision = initial.catalog_revision
    return BoundedCapabilityGapReplanningResult(
        ok=bool(ok),
        resolved=bool(resolved),
        goal_id=initial.goal_id,
        catalog_revision=catalog_revision,
        initial_plan_id=initial_plan_id,
        final_plan=plan,
        final_candidate_json=_canonical_json(candidate),
        revisions=tuple(revisions),
        max_revisions=int(max_revisions),
        terminal_reason=terminal_reason,
        error_code=error_code,
        detail=detail,
    )


def replan_capability_gaps_bounded(
    initial: ConstrainedMultiStageDecompositionResult,
    goal_text: str,
    locale: str,
    registry: NodeRegistry,
    *,
    project_name: str,
    provider: ConstrainedGoalModelProvider | None,
    provider_id: str,
    model_id: str,
    capability_blueprint_paths: Iterable[str | Path] = (),
    provider_timeout_ms: int = 5_000,
    max_revisions: int = DEFAULT_MAX_REVISIONS,
    max_stages: int = DEFAULT_MAX_STAGES,
    max_connections: int = DEFAULT_MAX_CONNECTIONS,
    required_stage_capability_ids: Iterable[str] = (),
    advisory_context: Mapping[str, Any] | None = None,
) -> BoundedCapabilityGapReplanningResult:
    """Boundedly revise a Phase16B candidate using only typed CapabilityGap feedback.

    Every accepted revision is a normal Phase16B candidate and is rebuilt through
    ``plan_generalized_multi_stage_composition``.  A successful correction loop
    still stops before Blueprint materialization or execution.
    """

    max_revisions = int(max_revisions or 0)
    timeout_ms = int(provider_timeout_ms or 0)
    max_stages = int(max_stages or 0)
    max_connections = int(max_connections or 0)
    required_sequence = tuple(
        _stable_text(item) for item in required_stage_capability_ids if _stable_text(item)
    )
    provider_id = _stable_text(provider_id)
    model_id = _stable_text(model_id)
    normalized_goal = " ".join(str(goal_text or "").strip().split())
    locale = _stable_text(locale)
    project_name = _stable_text(project_name)
    blueprint_paths = tuple(capability_blueprint_paths)
    try:
        advisory = _validated_advisory_context(advisory_context)
    except BoundedCapabilityGapReplanningError as exc:
        dummy = initial if isinstance(initial, ConstrainedMultiStageDecompositionResult) else ConstrainedMultiStageDecompositionResult(False)
        return _result(
            False,
            initial=dummy,
            max_revisions=max_revisions,
            terminal_reason="INVALID_ADVISORY_CONTEXT",
            error_code=exc.code,
            detail=exc.detail,
        )
    advisory_sha = _sha256_payload(advisory) if advisory else ""

    if not isinstance(initial, ConstrainedMultiStageDecompositionResult):
        dummy = ConstrainedMultiStageDecompositionResult(False)
        return _result(
            False,
            initial=dummy,
            max_revisions=max_revisions,
            terminal_reason="INVALID_INITIAL_RESULT",
            error_code="CAPABILITY_REPLAN_INITIAL_RESULT_TYPE_INVALID",
            detail=type(initial).__name__,
        )
    if not initial.ok or initial.plan is None:
        return _result(
            False,
            initial=initial,
            max_revisions=max_revisions,
            terminal_reason="INVALID_INITIAL_RESULT",
            error_code="CAPABILITY_REPLAN_INITIAL_DECOMPOSITION_NOT_OK",
            detail=initial.error_code or initial.detail,
        )
    if max_revisions < 1 or max_revisions > MAX_REVISIONS:
        return _result(
            False,
            initial=initial,
            max_revisions=max_revisions,
            terminal_reason="INVALID_BUDGET",
            error_code="CAPABILITY_REPLAN_REVISION_BUDGET_INVALID",
        )
    if timeout_ms < 1 or timeout_ms > MAX_TOTAL_PROVIDER_TIMEOUT_MS:
        return _result(
            False,
            initial=initial,
            max_revisions=max_revisions,
            terminal_reason="INVALID_BUDGET",
            error_code="CAPABILITY_REPLAN_PROVIDER_TIMEOUT_INVALID",
        )
    if timeout_ms * max_revisions > MAX_TOTAL_PROVIDER_TIMEOUT_MS:
        return _result(
            False,
            initial=initial,
            max_revisions=max_revisions,
            terminal_reason="INVALID_BUDGET",
            error_code="CAPABILITY_REPLAN_TOTAL_PROVIDER_BUDGET_EXCEEDED",
        )
    if max_stages < 2 or max_stages > 32 or max_connections < 0 or max_connections > 128:
        return _result(
            False,
            initial=initial,
            max_revisions=max_revisions,
            terminal_reason="INVALID_BUDGET",
            error_code="CAPABILITY_REPLAN_STRUCTURE_BUDGET_INVALID",
        )
    if not normalized_goal or not locale or not project_name:
        return _result(
            False,
            initial=initial,
            max_revisions=max_revisions,
            terminal_reason="INVALID_REQUEST",
            error_code="CAPABILITY_REPLAN_GOAL_CONTEXT_INVALID",
        )

    current_plan = initial.plan
    current_candidate = deepcopy(initial.candidate)
    try:
        _strict_candidate(
            current_candidate,
            catalog_revision=current_plan.catalog.catalog_revision,
            max_stages=max_stages,
            max_connections=max_connections,
        )
    except ConstrainedMultiStageDecompositionError as exc:
        return _result(
            False,
            initial=initial,
            max_revisions=max_revisions,
            terminal_reason="INVALID_INITIAL_RESULT",
            error_code="CAPABILITY_REPLAN_INITIAL_CANDIDATE_INVALID",
            detail=f"{exc.code}:{exc.detail}",
        )
    if _candidate_plan_shape(current_candidate) != _plan_shape(current_plan):
        return _result(
            False,
            initial=initial,
            max_revisions=max_revisions,
            terminal_reason="INVALID_INITIAL_RESULT",
            error_code="CAPABILITY_REPLAN_INITIAL_CANDIDATE_PLAN_MISMATCH",
        )

    fresh_catalog = build_capability_catalog_snapshot(registry, blueprint_paths=blueprint_paths)
    if fresh_catalog.catalog_revision != current_plan.catalog.catalog_revision:
        return _result(
            False,
            initial=initial,
            max_revisions=max_revisions,
            terminal_reason="CATALOG_CHANGED",
            error_code="CAPABILITY_REPLAN_CATALOG_CHANGED_BEFORE_START",
        )

    if current_plan.ready_for_materialization:
        return _result(
            True,
            initial=initial,
            max_revisions=max_revisions,
            final_plan=current_plan,
            final_candidate=current_candidate,
            resolved=True,
            terminal_reason="NO_REPLANNING_REQUIRED",
        )
    if provider is None or not provider_id or not model_id:
        return _result(
            False,
            initial=initial,
            max_revisions=max_revisions,
            terminal_reason="PROVIDER_UNAVAILABLE",
            error_code="CAPABILITY_REPLAN_PROVIDER_UNAVAILABLE",
        )

    history: list[CapabilityGapReplanRevision] = []
    seen_candidate_hashes: set[str] = {_sha256_payload(current_candidate)}
    parent_revision_id = _stable_id(
        "capability_replan_root",
        {
            "goal_id": initial.goal_id,
            "initial_plan_id": current_plan.plan_id,
            "catalog_revision": current_plan.catalog.catalog_revision,
            "candidate_sha256": _sha256_payload(current_candidate),
        },
    )

    for revision_index in range(1, max_revisions + 1):
        fresh_catalog = build_capability_catalog_snapshot(registry, blueprint_paths=blueprint_paths)
        if fresh_catalog.catalog_revision != current_plan.catalog.catalog_revision:
            return _result(
                False,
                initial=initial,
                max_revisions=max_revisions,
                final_plan=current_plan,
                final_candidate=current_candidate,
                revisions=history,
                terminal_reason="CATALOG_CHANGED",
                error_code="CAPABILITY_REPLAN_CATALOG_CHANGED_BETWEEN_REVISIONS",
            )

        request_id = _stable_id(
            "capability_gap_replan_request",
            {
                "goal_id": initial.goal_id,
                "revision_index": revision_index,
                "parent_revision_id": parent_revision_id,
                "plan_id": current_plan.plan_id,
                "candidate_sha256": _sha256_payload(current_candidate),
                "gap_signature": _gap_signature(current_plan.gaps),
                "catalog_revision": fresh_catalog.catalog_revision,
                "provider_id": provider_id,
                "model_id": model_id,
                "advisory_context_sha256": advisory_sha,
            },
        )
        request = {
            "schema": BOUNDED_CAPABILITY_GAP_REPLAN_REQUEST_SCHEMA,
            "request_id": request_id,
            "provider_id": provider_id,
            "model_id": model_id,
            "timeout_ms": timeout_ms,
            "goal": {"text": normalized_goal, "locale": locale, "goal_id": initial.goal_id},
            "catalog": _catalog_projection(fresh_catalog),
            "current": {
                "plan_id": current_plan.plan_id,
                "candidate": deepcopy(current_candidate),
                "gaps": [item.to_dict() for item in current_plan.gaps],
                "selections": _safe_selection_projection(current_plan),
            },
            "revision": {
                "revision_index": revision_index,
                "max_revisions": max_revisions,
                "parent_revision_id": parent_revision_id,
                "prior_revisions": [
                    {
                        "revision_index": item.revision_index,
                        "revision_id": item.revision_id,
                        "response_sha256": item.response_sha256,
                        "output_gap_codes": [gap.code for gap in item.output_gaps],
                        "ready_for_materialization": item.ready_for_materialization,
                    }
                    for item in history
                ],
            },
            "response_schema": _response_schema(
                max_stages,
                max_connections,
                catalog_revision=fresh_catalog.catalog_revision,
                required_stage_capability_ids=required_sequence,
            ),
            "authoring_constraints": {
                "required_stage_capability_ids": list(required_sequence),
                "caller_owned": bool(required_sequence),
                "provider_may_override": False,
            },
            "advisory": deepcopy(advisory) if advisory else None,
            "authority": {
                "candidate_only": True,
                "blueprint_mutation": False,
                "runtime_plan": False,
                "runner": False,
                "dispatch": False,
                "real_input": False,
                "shell": False,
                "memory_write": False,
                "direct_execution": False,
            },
        }
        request_sha = _sha256_payload(request)
        provider_result, elapsed_ms, timed_out, exception = _invoke_provider_bounded(
            provider, request, timeout_ms
        )
        if timed_out:
            return _result(
                False,
                initial=initial,
                max_revisions=max_revisions,
                final_plan=current_plan,
                final_candidate=current_candidate,
                revisions=history,
                terminal_reason="PROVIDER_FAILED",
                error_code="CAPABILITY_REPLAN_PROVIDER_TIMEOUT",
            )
        if exception is not None:
            return _result(
                False,
                initial=initial,
                max_revisions=max_revisions,
                final_plan=current_plan,
                final_candidate=current_candidate,
                revisions=history,
                terminal_reason="PROVIDER_FAILED",
                error_code="CAPABILITY_REPLAN_PROVIDER_EXCEPTION",
                detail=f"{type(exception).__name__}: {exception}",
            )
        if not isinstance(provider_result, ConstrainedGoalModelProviderResult):
            return _result(
                False,
                initial=initial,
                max_revisions=max_revisions,
                final_plan=current_plan,
                final_candidate=current_candidate,
                revisions=history,
                terminal_reason="PROVIDER_FAILED",
                error_code="CAPABILITY_REPLAN_PROVIDER_RESULT_TYPE_INVALID",
                detail=type(provider_result).__name__,
            )
        if (
            provider_result.provider_id != provider_id
            or provider_result.model_id != model_id
            or provider_result.request_id != request_id
        ):
            return _result(
                False,
                initial=initial,
                max_revisions=max_revisions,
                final_plan=current_plan,
                final_candidate=current_candidate,
                revisions=history,
                terminal_reason="PROVIDER_FAILED",
                error_code="CAPABILITY_REPLAN_PROVIDER_IDENTITY_MISMATCH",
            )
        if not provider_result.ok:
            return _result(
                False,
                initial=initial,
                max_revisions=max_revisions,
                final_plan=current_plan,
                final_candidate=current_candidate,
                revisions=history,
                terminal_reason="PROVIDER_FAILED",
                error_code=provider_result.error_code or "CAPABILITY_REPLAN_PROVIDER_REJECTED",
                detail=provider_result.detail,
            )
        if not provider_result.schema_constrained:
            return _result(
                False,
                initial=initial,
                max_revisions=max_revisions,
                final_plan=current_plan,
                final_candidate=current_candidate,
                revisions=history,
                terminal_reason="PROVIDER_FAILED",
                error_code="CAPABILITY_REPLAN_PROVIDER_SCHEMA_ATTESTATION_MISSING",
            )
        if provider_result.candidate_count != 1:
            return _result(
                False,
                initial=initial,
                max_revisions=max_revisions,
                final_plan=current_plan,
                final_candidate=current_candidate,
                revisions=history,
                terminal_reason="PROVIDER_FAILED",
                error_code="CAPABILITY_REPLAN_PROVIDER_CANDIDATE_COUNT_INVALID",
            )
        if provider_result.finish_reason != "schema_complete":
            return _result(
                False,
                initial=initial,
                max_revisions=max_revisions,
                final_plan=current_plan,
                final_candidate=current_candidate,
                revisions=history,
                terminal_reason="PROVIDER_FAILED",
                error_code="CAPABILITY_REPLAN_PROVIDER_FINISH_REASON_INVALID",
            )
        if (
            provider_result.tool_call_count != 0
            or provider_result.direct_execution
            or provider_result.side_effect_performed
        ):
            return _result(
                False,
                initial=initial,
                max_revisions=max_revisions,
                final_plan=current_plan,
                final_candidate=current_candidate,
                revisions=history,
                terminal_reason="PROVIDER_FAILED",
                error_code="CAPABILITY_REPLAN_PROVIDER_AUTHORITY_VIOLATION",
            )

        output_candidate = deepcopy(provider_result.candidate)
        output_sha = _sha256_payload(output_candidate)
        if output_sha in seen_candidate_hashes:
            reason = "NO_PROGRESS" if output_sha == _sha256_payload(current_candidate) else "CYCLE_DETECTED"
            return _result(
                True,
                initial=initial,
                max_revisions=max_revisions,
                final_plan=current_plan,
                final_candidate=current_candidate,
                revisions=history,
                terminal_reason=reason,
                resolved=False,
            )

        try:
            entry_stage_id, stages, connections = _strict_candidate(
                output_candidate,
                catalog_revision=fresh_catalog.catalog_revision,
                max_stages=max_stages,
                max_connections=max_connections,
                required_stage_capability_ids=required_sequence,
            )
            next_plan = plan_generalized_multi_stage_composition(
                initial.goal_id,
                registry,
                project_name=project_name,
                entry_stage_id=entry_stage_id,
                stages=stages,
                connections=connections,
                capability_blueprint_paths=blueprint_paths,
            )
        except ConstrainedMultiStageDecompositionError as exc:
            return _result(
                False,
                initial=initial,
                max_revisions=max_revisions,
                final_plan=current_plan,
                final_candidate=current_candidate,
                revisions=history,
                terminal_reason="REVISION_REJECTED",
                error_code=exc.code,
                detail=exc.detail,
            )
        except Exception as exc:
            return _result(
                False,
                initial=initial,
                max_revisions=max_revisions,
                final_plan=current_plan,
                final_candidate=current_candidate,
                revisions=history,
                terminal_reason="REVISION_REJECTED",
                error_code="CAPABILITY_REPLAN_TYPED_PLAN_REJECTED",
                detail=f"{type(exc).__name__}: {exc}",
            )
        if next_plan.catalog.catalog_revision != fresh_catalog.catalog_revision:
            return _result(
                False,
                initial=initial,
                max_revisions=max_revisions,
                final_plan=current_plan,
                final_candidate=current_candidate,
                revisions=history,
                terminal_reason="CATALOG_CHANGED",
                error_code="CAPABILITY_REPLAN_CATALOG_CHANGED_DURING_PROVIDER",
            )

        revision_id = _stable_id(
            "capability_gap_replan_revision",
            {
                "revision_index": revision_index,
                "parent_revision_id": parent_revision_id,
                "request_sha256": request_sha,
                "response_sha256": output_sha,
                "output_plan_id": next_plan.plan_id,
                "output_gap_signature": _gap_signature(next_plan.gaps),
            },
        )
        revision = CapabilityGapReplanRevision(
            revision_index=revision_index,
            revision_id=revision_id,
            parent_revision_id=parent_revision_id,
            request_id=request_id,
            request_sha256=request_sha,
            response_sha256=output_sha,
            catalog_revision=fresh_catalog.catalog_revision,
            input_plan_id=current_plan.plan_id,
            output_plan_id=next_plan.plan_id,
            input_candidate_json=_canonical_json(current_candidate),
            output_candidate_json=_canonical_json(output_candidate),
            input_gaps=tuple(current_plan.gaps),
            output_gaps=tuple(next_plan.gaps),
            provider_id=provider_id,
            model_id=model_id,
            provider_elapsed_ms=int(elapsed_ms or 0),
            provider_timeout_ms=timeout_ms,
            provider_finish_reason=provider_result.finish_reason,
            ready_for_materialization=bool(next_plan.ready_for_materialization),
            advisory_context_sha256=advisory_sha,
        )
        history.append(revision)
        seen_candidate_hashes.add(output_sha)
        current_candidate = output_candidate
        current_plan = next_plan
        parent_revision_id = revision_id

        if current_plan.ready_for_materialization:
            return _result(
                True,
                initial=initial,
                max_revisions=max_revisions,
                final_plan=current_plan,
                final_candidate=current_candidate,
                revisions=history,
                resolved=True,
                terminal_reason="READY",
            )

    return _result(
        True,
        initial=initial,
        max_revisions=max_revisions,
        final_plan=current_plan,
        final_candidate=current_candidate,
        revisions=history,
        resolved=False,
        terminal_reason="BUDGET_EXHAUSTED",
    )


__all__ = [
    "BOUNDED_CAPABILITY_GAP_REPLAN_REQUEST_SCHEMA",
    "BOUNDED_CAPABILITY_GAP_REPLAN_RESULT_SCHEMA",
    "BOUNDED_CAPABILITY_GAP_REPLAN_REVISION_SCHEMA",
    "BOUNDED_CAPABILITY_GAP_REPLAN_CONTRACT",
    "DEFAULT_MAX_REVISIONS",
    "MAX_REVISIONS",
    "BoundedCapabilityGapReplanningError",
    "CapabilityGapReplanRevision",
    "BoundedCapabilityGapReplanningResult",
    "replan_capability_gaps_bounded",
]
