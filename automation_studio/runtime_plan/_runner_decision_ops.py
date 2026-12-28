"""Scene reduction, goals, strategy selection and intent arbitration."""
from __future__ import annotations

import time
from copy import deepcopy
from typing import Any, Mapping

from automation_studio.action_effect_verification import normalize_observation_anchor
from automation_studio.active_goal_lifecycle import resolve_active_goal_lifecycle
from automation_studio.bounded_cycle_gate import advance_bounded_cycle_gate
from automation_studio.decision_profile_stack import (
    build_decision_profile_stack_revalidation_context,
    evaluate_contextual_decision_profile_stack,
)
from automation_studio.declarative_candidate_evaluator import (
    DECLARATIVE_CANDIDATE_EVALUATOR_OP,
    evaluate_declarative_candidate_rules,
)
from automation_studio.encounter_state import (
    EncounterReductionResult,
    EncounterState,
    EncounterTransition,
    reduce_encounter_state,
)
from automation_studio.goal_candidate_context import bind_admitted_goal_to_candidate_rules
from automation_studio.intent_arbiter import arbitrate_intent_candidates
from automation_studio.intent_dispatch_admission import admit_intent_dispatch
from automation_studio.natural_language_goal_adapter import (
    AdaptedGoalAdmissionResult,
    NaturalLanguageGoalAdapterResult,
    USER_GOAL_TEXT_SCHEMA,
    admit_adapted_goal,
)
from automation_studio.route_profile import ROUTE_PROFILE_EVALUATOR_OP, evaluate_route_profile
from automation_studio.scene_condition_evaluator import (
    evaluate_scene_state_conditions,
    project_scene_entity_count,
)
from automation_studio.scene_state_source import (
    RuntimeSceneStateSourceResult,
    SCENE_STATE_REENTRY_FRESHNESS_CONTRACT,
    compare_scene_state_recency,
    normalize_scene_state_source_result,
)
from automation_studio.strategy_memory import (
    StrategyEpisodeCommitResult,
    StrategyMemoryConfirmationResult,
    StrategySelectionResult,
    confirm_strategy_memory_commit,
)

from ._runner_orchestrator import (
    _build_orchestrator_stage_scene_state,
    _clear_or_settle_intent_cycle,
    _settle_active_intent_cycle,
)
from ._runner_state import _NodeOutcome, _RunnerContext, _StepResult
from ._runner_values import (
    _evidence_mock_or_stale_kind,
    _resolve_bound_value,
    _resource_value_for_binding,
)
from .models import RuntimeNode, explicit_float_value, explicit_int_value


def goal_adapt_natural_language(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    user_goal_text = _resolve_bound_value(
        node, "user_goal_text", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if not isinstance(user_goal_text, dict):
        user_goal_text = {
            "schema": USER_GOAL_TEXT_SCHEMA,
            "text": str(node.params.get("text", "") or ""),
            "locale": str(node.params.get("locale", "zh-CN") or "zh-CN"),
        }
    adapter_profile, adapter_profile_resource_id = _resource_value_for_binding(
        ctx.plan, node, "goal_adapter_profile"
    )
    invocation_id = ctx.capability_invocation_lifecycle.active_invocation_id_for(node)
    if ctx.natural_language_goal_adapter is None:
        adapted = NaturalLanguageGoalAdapterResult(
            False,
            error_code="NATURAL_LANGUAGE_GOAL_ADAPTER_UNAVAILABLE",
            detail="host-owned natural-language goal adapter is unavailable",
        )
    else:
        try:
            adapted = ctx.natural_language_goal_adapter(
                deepcopy(user_goal_text) if isinstance(user_goal_text, dict) else {},
                deepcopy(adapter_profile) if isinstance(adapter_profile, dict) else {},
                str(ctx.control.run_id or ""),
                str(invocation_id or ""),
                ctx.current,
            )
        except Exception as exc:
            adapted = NaturalLanguageGoalAdapterResult(
                False,
                error_code="NATURAL_LANGUAGE_GOAL_ADAPTER_EXCEPTION",
                detail=f"{type(exc).__name__}: {exc}",
            )
    if not isinstance(adapted, NaturalLanguageGoalAdapterResult):
        adapted = NaturalLanguageGoalAdapterResult(
            False,
            error_code="NATURAL_LANGUAGE_GOAL_ADAPTER_RESULT_INVALID",
            detail=(
                "adapter must return NaturalLanguageGoalAdapterResult, got "
                f"{type(adapted).__name__}"
            ),
        )
    payload = adapted.to_dict()
    goal_payload = dict(payload.get("environment_goal_request", {}) or {})
    target_payload = dict(payload.get("target_descriptor", {}) or {})
    receipt_payload = dict(payload.get("adapter_receipt", {}) or {})
    outcome = "success" if adapted.ok else "failure"
    detail = adapted.detail or adapted.error_code or outcome
    ctx.data_outputs[ctx.current] = {
        "result": deepcopy(payload),
        "environment_goal_request": goal_payload,
        "target_descriptor": target_payload,
        "adapter_receipt": receipt_payload,
        "ok": adapted.ok,
        "error_code": adapted.error_code,
        "goal_adapter_profile_resource_id": adapter_profile_resource_id,
        "llm_used": bool(payload.get("llm_used", False)),
        "provider_id": str(payload.get("provider_id", "") or ""),
        "model_id": str(payload.get("model_id", "") or ""),
        "provider_request_id": str(payload.get("provider_request_id", "") or ""),
        "provider_response_sha256": str(payload.get("provider_response_sha256", "") or ""),
        "schema_constrained": bool(payload.get("schema_constrained", False)),
        "adaptation_disposition": str(payload.get("disposition", "REJECT") or "REJECT"),
        "clarification_request": {
            "code": str(payload.get("clarification_code", "") or ""),
            "prompt": str(payload.get("clarification_prompt", "") or ""),
        } if str(payload.get("clarification_code", "") or "") else {},
        "provider_direct_execution": bool(payload.get("provider_direct_execution", False)),
        "real_input": bool(payload.get("real_input", False)),
        "shell_enabled": bool(payload.get("shell_enabled", False)),
        "memory_write": bool(payload.get("memory_write", False)),
        "blueprint_mutated": bool(payload.get("blueprint_mutated", False)),
    }
    ctx.natural_language_goal_adapter_results.append(deepcopy(payload))
    if goal_payload:
        ctx.adapted_goal_requests.append(deepcopy(goal_payload))
    if target_payload:
        ctx.adapted_target_descriptors.append(deepcopy(target_payload))
    if receipt_payload:
        ctx.goal_adapter_receipts.append(deepcopy(receipt_payload))
    ctx.logs.append(f"[GOAL_ADAPTER] {ctx.current} outcome={outcome} {detail}")
    ctx.emit_runtime_event(
        "natural_language_goal_adapted" if adapted.ok else "natural_language_goal_adapter_failed",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=outcome,
        invocation_id=str(invocation_id or ""),
        goal_id=str(goal_payload.get("goal_id", "") or ""),
        receipt_id=str(receipt_payload.get("receipt_id", "") or ""),
        target_kind=str(target_payload.get("kind", "") or ""),
        llm_used=bool(payload.get("llm_used", False)),
        provider_id=str(payload.get("provider_id", "") or ""),
        model_id=str(payload.get("model_id", "") or ""),
        provider_request_id=str(payload.get("provider_request_id", "") or ""),
        schema_constrained=bool(payload.get("schema_constrained", False)),
        adaptation_disposition=str(payload.get("disposition", "REJECT") or "REJECT"),
        clarification_code=str(payload.get("clarification_code", "") or ""),
        provider_direct_execution=bool(payload.get("provider_direct_execution", False)),
        real_input=bool(payload.get("real_input", False)),
        shell_enabled=bool(payload.get("shell_enabled", False)),
        memory_write=bool(payload.get("memory_write", False)),
        blueprint_mutated=bool(payload.get("blueprint_mutated", False)),
        runner_owned=True,
    )
    return _StepResult(outcome=outcome, detail=detail)


def goal_admit_adapted(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    goal_payload = _resolve_bound_value(
        node, "environment_goal_request", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    target_payload = _resolve_bound_value(
        node, "target_descriptor", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    receipt_payload = _resolve_bound_value(
        node, "adapter_receipt", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    admission_profile, admission_profile_resource_id = _resource_value_for_binding(
        ctx.plan, node, "goal_adapter_profile"
    )
    try:
        admission = admit_adapted_goal(
            goal_payload,
            target_payload,
            receipt_payload,
            deepcopy(admission_profile) if isinstance(admission_profile, dict) else {},
        )
    except Exception as exc:
        admission = AdaptedGoalAdmissionResult(
            False,
            error_code="ADAPTED_GOAL_ADMISSION_EXCEPTION",
            detail=f"{type(exc).__name__}: {exc}",
        )
    if not isinstance(admission, AdaptedGoalAdmissionResult):
        admission = AdaptedGoalAdmissionResult(
            False,
            error_code="ADAPTED_GOAL_ADMISSION_RESULT_INVALID",
            detail=f"admission must return AdaptedGoalAdmissionResult, got {type(admission).__name__}",
        )
    payload = admission.to_dict()
    outcome = "success" if admission.ok else "failure"
    detail = admission.detail or admission.error_code or outcome
    ctx.data_outputs[ctx.current] = {
        "result": deepcopy(payload),
        "admitted_goal_request": deepcopy(admission.admitted_goal_request),
        "ok": admission.ok,
        "goal_id": admission.goal_id,
        "target_kind": admission.target_kind,
        "receipt_id": admission.receipt_id,
        "error_code": admission.error_code,
        "goal_adapter_profile_resource_id": admission_profile_resource_id,
        "real_input": False,
        "shell_enabled": False,
        "memory_write": False,
        "blueprint_mutated": False,
    }
    ctx.logs.append(f"[GOAL_ADMISSION] {ctx.current} outcome={outcome} {detail}")
    ctx.emit_runtime_event(
        "adapted_goal_admitted" if admission.ok else "adapted_goal_admission_failed",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=outcome,
        goal_id=admission.goal_id,
        receipt_id=admission.receipt_id,
        target_kind=admission.target_kind,
        real_input=False,
        shell_enabled=False,
        memory_write=False,
        blueprint_mutated=False,
        runner_owned=True,
    )
    return _StepResult(outcome=outcome, detail=detail)


def goal_bind_candidate_context(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    admitted_goal_request = _resolve_bound_value(
        node, "admitted_goal_request", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    raw_rules = _resolve_bound_value(
        node, "rules", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    binding = bind_admitted_goal_to_candidate_rules(admitted_goal_request, raw_rules)
    payload = binding.to_dict()
    outcome = "success" if binding.ok else "failure"
    detail = binding.detail or binding.error_code or outcome
    ctx.data_outputs[ctx.current] = {
        "result": deepcopy(payload),
        "bound_rules": deepcopy(binding.bound_rules),
        "root_goal_context": deepcopy(binding.root_goal_context),
        "ok": bool(binding.ok),
        "error_code": str(binding.error_code or ""),
        "real_input": False,
        "memory_write": False,
        "blueprint_mutated": False,
        "hard_candidate_fields_mutated": False,
    }
    ctx.logs.append(
        f"[GOAL_CANDIDATE_CONTEXT] {ctx.current} outcome={outcome} "
        f"goal_id={binding.root_goal_context.get('goal_id', '') if binding.root_goal_context else ''} "
        f"rules={len(binding.bound_rules)} {detail}".rstrip()
    )
    ctx.emit_runtime_event(
        "admitted_goal_candidate_context_bound" if binding.ok else "admitted_goal_candidate_context_failed",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=outcome,
        root_goal_id=str(binding.root_goal_context.get("goal_id", "") or "") if binding.root_goal_context else "",
        rule_count=len(binding.bound_rules),
        hard_candidate_fields_mutated=False,
        real_input=False,
        memory_write=False,
        blueprint_mutated=False,
        runner_owned=True,
    )
    return _StepResult(outcome=outcome, detail=detail)


def strategy_select_approved(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    goal_request = _resolve_bound_value(
        node, "goal_request", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    operator_profile, operator_profile_resource_id = _resource_value_for_binding(
        ctx.plan, node, "operator_profile"
    )
    optimization_policy, optimization_policy_resource_id = _resource_value_for_binding(
        ctx.plan, node, "optimization_policy"
    )
    invocation_id = ctx.capability_invocation_lifecycle.active_invocation_id_for(node)
    if ctx.strategy_selector is None:
        selection = StrategySelectionResult(
            False,
            error_code="STRATEGY_SELECTOR_UNAVAILABLE",
            detail="host-owned strategy selector is unavailable",
        )
    else:
        try:
            selection = ctx.strategy_selector(
                deepcopy(goal_request) if isinstance(goal_request, dict) else {},
                deepcopy(operator_profile) if isinstance(operator_profile, dict) else {},
                deepcopy(optimization_policy) if isinstance(optimization_policy, dict) else {},
                str(ctx.control.run_id or ""),
                str(invocation_id or ""),
                ctx.current,
            )
        except Exception as exc:
            selection = StrategySelectionResult(
                False,
                error_code="STRATEGY_SELECTOR_EXCEPTION",
                detail=f"{type(exc).__name__}: {exc}",
            )
    if not isinstance(selection, StrategySelectionResult):
        selection = StrategySelectionResult(
            False,
            error_code="STRATEGY_SELECTOR_RESULT_INVALID",
            detail=f"selector must return StrategySelectionResult, got {type(selection).__name__}",
        )
    payload = selection.to_dict()
    optimized_goal = dict(payload.get("optimized_goal_request", {}) or {})
    receipt_payload = dict(payload.get("selection_receipt", {}) or {})
    outcome = "success" if selection.ok else "failure"
    detail = selection.detail or selection.error_code or outcome
    ctx.data_outputs[ctx.current] = {
        "result": deepcopy(payload),
        "optimized_goal_request": optimized_goal,
        "selection_receipt": receipt_payload,
        "ok": selection.ok,
        "error_code": selection.error_code,
        "operator_profile_resource_id": operator_profile_resource_id,
        "optimization_policy_resource_id": optimization_policy_resource_id,
        "memory_mutated": False,
        "blueprint_mutated": False,
        "real_input": False,
        "shell_enabled": False,
    }
    if receipt_payload:
        ctx.strategy_selections.append(deepcopy(receipt_payload))
    ctx.logs.append(f"[STRATEGY_SELECTION] {ctx.current} outcome={outcome} {detail}")
    ctx.emit_runtime_event(
        "strategy_selected" if selection.ok else "strategy_selection_failed",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=outcome,
        invocation_id=str(invocation_id or ""),
        selected_strategy=str(receipt_payload.get("selected_strategy", "") or ""),
        snapshot_revision=int(receipt_payload.get("snapshot_revision", 0) or 0),
        memory_mutated=False,
        blueprint_mutated=False,
        runner_owned=True,
    )
    return _StepResult(outcome=outcome, detail=detail)


def strategy_commit_verified_episode(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    selection_receipt = _resolve_bound_value(
        node, "selection_receipt", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    binding_payload = _resolve_bound_value(
        node, "resolved_binding", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    ready_payload = _resolve_bound_value(
        node, "ready_receipt", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    health_payload = _resolve_bound_value(
        node, "health_snapshot", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    consumption_payload = _resolve_bound_value(
        node, "consumption_receipt", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    unavailable_payload = _resolve_bound_value(
        node, "target_unavailable_signal", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    optimization_policy, optimization_policy_resource_id = _resource_value_for_binding(
        ctx.plan, node, "optimization_policy"
    )
    invocation_id = ctx.capability_invocation_lifecycle.active_invocation_id_for(node)
    if ctx.strategy_episode_committer is None:
        committed = StrategyEpisodeCommitResult(
            False,
            error_code="STRATEGY_EPISODE_COMMITTER_UNAVAILABLE",
            detail="host-owned terminal strategy episode committer is unavailable",
        )
    else:
        try:
            committed = ctx.strategy_episode_committer(
                deepcopy(selection_receipt) if isinstance(selection_receipt, dict) else {},
                deepcopy(binding_payload) if isinstance(binding_payload, dict) else {},
                deepcopy(ready_payload) if isinstance(ready_payload, dict) else {},
                deepcopy(health_payload) if isinstance(health_payload, dict) else {},
                deepcopy(consumption_payload) if isinstance(consumption_payload, dict) else {},
                deepcopy(optimization_policy) if isinstance(optimization_policy, dict) else {},
                deepcopy(unavailable_payload) if isinstance(unavailable_payload, dict) else {},
                str(ctx.control.run_id or ""),
                str(invocation_id or ""),
                ctx.current,
            )
        except Exception as exc:
            committed = StrategyEpisodeCommitResult(
                False,
                error_code="STRATEGY_EPISODE_COMMITTER_EXCEPTION",
                detail=f"{type(exc).__name__}: {exc}",
            )
    if not isinstance(committed, StrategyEpisodeCommitResult):
        committed = StrategyEpisodeCommitResult(
            False,
            error_code="STRATEGY_EPISODE_COMMIT_RESULT_INVALID",
            detail=f"committer must return StrategyEpisodeCommitResult, got {type(committed).__name__}",
        )
    payload = committed.to_dict()
    episode_receipt = dict(payload.get("episode_receipt", {}) or {})
    commit_receipt = dict(payload.get("commit_receipt", {}) or {})
    outcome = "success" if committed.ok else "failure"
    detail = committed.detail or committed.error_code or outcome
    ctx.data_outputs[ctx.current] = {
        "result": deepcopy(payload),
        "episode_receipt": episode_receipt,
        "commit_receipt": commit_receipt,
        "ok": committed.ok,
        "error_code": committed.error_code,
        "optimization_policy_resource_id": optimization_policy_resource_id,
        "runner_wrote_memory": False,
        "blueprint_mutated": False,
        "real_input": False,
        "shell_enabled": False,
    }
    if episode_receipt:
        ctx.strategy_episode_receipts.append(deepcopy(episode_receipt))
    if commit_receipt:
        ctx.strategy_memory_commit_receipts.append(deepcopy(commit_receipt))
    ctx.logs.append(f"[STRATEGY_EPISODE] {ctx.current} outcome={outcome} {detail}")
    ctx.emit_runtime_event(
        "strategy_episode_committed" if committed.ok else "strategy_episode_commit_failed",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=outcome,
        invocation_id=str(invocation_id or ""),
        episode_id=str(episode_receipt.get("episode_id", "") or ""),
        commit_id=str(commit_receipt.get("commit_id", "") or ""),
        committed_revision=int(commit_receipt.get("committed_revision", 0) or 0),
        runner_wrote_memory=False,
        blueprint_mutated=False,
        runner_owned=True,
    )
    return _StepResult(outcome=outcome, detail=detail)


def strategy_commit_candidate_dispatch_episode(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    active_intent_payload = _resolve_bound_value(
        node, "active_intent", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    dispatch_evidence_payload = _resolve_bound_value(
        node, "dispatch_evidence", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    optimization_policy, optimization_policy_resource_id = _resource_value_for_binding(
        ctx.plan, node, "optimization_policy"
    )
    invocation_id = ctx.capability_invocation_lifecycle.active_invocation_id_for(node)
    if ctx.strategy_candidate_episode_committer is None:
        committed = StrategyEpisodeCommitResult(
            False,
            error_code="STRATEGY_CANDIDATE_EPISODE_COMMITTER_UNAVAILABLE",
            detail="host-owned generic Candidate episode committer is unavailable",
        )
    else:
        try:
            committed = ctx.strategy_candidate_episode_committer(
                deepcopy(active_intent_payload) if isinstance(active_intent_payload, dict) else {},
                deepcopy(dispatch_evidence_payload) if isinstance(dispatch_evidence_payload, dict) else {},
                deepcopy(optimization_policy) if isinstance(optimization_policy, dict) else {},
                str(ctx.control.run_id or ""),
                str(invocation_id or ""),
                ctx.current,
            )
        except Exception as exc:
            committed = StrategyEpisodeCommitResult(
                False,
                error_code="STRATEGY_CANDIDATE_EPISODE_COMMITTER_EXCEPTION",
                detail=f"{type(exc).__name__}: {exc}",
            )
    if not isinstance(committed, StrategyEpisodeCommitResult):
        committed = StrategyEpisodeCommitResult(
            False,
            error_code="STRATEGY_CANDIDATE_EPISODE_COMMIT_RESULT_INVALID",
            detail=(
                "candidate committer must return StrategyEpisodeCommitResult, "
                f"got {type(committed).__name__}"
            ),
        )
    payload = committed.to_dict()
    episode_receipt = dict(payload.get("episode_receipt", {}) or {})
    commit_receipt = dict(payload.get("commit_receipt", {}) or {})
    outcome = "success" if committed.ok else "failure"
    detail = committed.detail or committed.error_code or outcome
    ctx.data_outputs[ctx.current] = {
        "result": deepcopy(payload),
        "episode_receipt": episode_receipt,
        "commit_receipt": commit_receipt,
        "ok": committed.ok,
        "error_code": committed.error_code,
        "optimization_policy_resource_id": optimization_policy_resource_id,
        "runner_wrote_memory": False,
        "blueprint_mutated": False,
        "real_input": False,
        "shell_enabled": False,
    }
    if episode_receipt:
        ctx.strategy_episode_receipts.append(deepcopy(episode_receipt))
    if commit_receipt:
        ctx.strategy_memory_commit_receipts.append(deepcopy(commit_receipt))
    ctx.logs.append(f"[STRATEGY_CANDIDATE_EPISODE] {ctx.current} outcome={outcome} {detail}")
    ctx.emit_runtime_event(
        "strategy_candidate_episode_staged" if committed.ok else "strategy_candidate_episode_rejected",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=outcome,
        invocation_id=str(invocation_id or ""),
        episode_id=str(episode_receipt.get("episode_id", "") or ""),
        memory_scope_id=str(episode_receipt.get("memory_scope_id", "") or ""),
        strategy_id=str(episode_receipt.get("strategy_id", "") or ""),
        candidate_id=str(episode_receipt.get("candidate_id", "") or ""),
        arbitration_revision=str(episode_receipt.get("arbitration_revision", "") or ""),
        dispatch_id=str(episode_receipt.get("dispatch_id", "") or ""),
        dispatch_receipt_id=str(episode_receipt.get("dispatch_receipt_id", "") or ""),
        dispatch_status=str(episode_receipt.get("dispatch_status", "") or ""),
        verified=bool(episode_receipt.get("verified", False)),
        success=bool(episode_receipt.get("success", False)),
        terminal_pending=bool(commit_receipt.get("terminal_pending", False)),
        runner_wrote_memory=False,
        blueprint_mutated=False,
        runner_owned=True,
    )
    return _StepResult(outcome=outcome, detail=detail)


def strategy_confirm_memory_commit(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    episode_receipt = _resolve_bound_value(
        node, "episode_receipt", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    commit_receipt = _resolve_bound_value(
        node, "commit_receipt", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    confirmer = ctx.strategy_commit_confirmer or confirm_strategy_memory_commit
    try:
        confirmation = confirmer(
            deepcopy(episode_receipt) if isinstance(episode_receipt, dict) else {},
            deepcopy(commit_receipt) if isinstance(commit_receipt, dict) else {},
        )
    except Exception as exc:
        confirmation = StrategyMemoryConfirmationResult(
            False,
            error_code="STRATEGY_MEMORY_CONFIRMATION_EXCEPTION",
            detail=f"{type(exc).__name__}: {exc}",
        )
    if not isinstance(confirmation, StrategyMemoryConfirmationResult):
        confirmation = StrategyMemoryConfirmationResult(
            False,
            error_code="STRATEGY_MEMORY_CONFIRMATION_RESULT_INVALID",
            detail=f"confirmer must return StrategyMemoryConfirmationResult, got {type(confirmation).__name__}",
        )
    payload = confirmation.to_dict()
    outcome = "success" if confirmation.ok else "failure"
    detail = confirmation.detail or confirmation.error_code or outcome
    ctx.data_outputs[ctx.current] = {
        "result": deepcopy(payload),
        "ok": confirmation.ok,
        "episode_id": confirmation.episode_id,
        "commit_id": confirmation.commit_id,
        "committed_revision": confirmation.committed_revision,
        "error_code": confirmation.error_code,
        "runner_wrote_memory": False,
        "blueprint_mutated": False,
        "real_input": False,
        "shell_enabled": False,
    }
    ctx.strategy_memory_confirmations.append(deepcopy(payload))
    ctx.logs.append(f"[STRATEGY_MEMORY_CONFIRM] {ctx.current} outcome={outcome} {detail}")
    ctx.emit_runtime_event(
        "strategy_memory_commit_confirmed" if confirmation.ok else "strategy_memory_commit_confirmation_failed",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=outcome,
        episode_id=confirmation.episode_id,
        commit_id=confirmation.commit_id,
        committed_revision=confirmation.committed_revision,
        runner_wrote_memory=False,
        blueprint_mutated=False,
        runner_owned=True,
    )
    return _StepResult(outcome=outcome, detail=detail)


def scene_state_source(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    source_id = str(node.params.get("source_id", node.id) or node.id)
    if ctx.self_check:
        mock_scene = node.params.get("mock_scene_state", {})
        if not isinstance(mock_scene, dict) or not mock_scene:
            mock_scene = {
                "schema_version": "scene_state_v0_1",
                "frame_id": f"self_check:{ctx.current}",
                "fresh": True,
            }
        source_result = RuntimeSceneStateSourceResult(
            ok=True,
            scene_state=dict(mock_scene),
            detail="structural self-check; host SceneState provider not invoked",
            diagnostics={"runner_owned": True, "provider_invoked": False, "source_id": source_id},
        )
    elif ctx.scene_state_provider is None:
        source_result = RuntimeSceneStateSourceResult(
            ok=False,
            scene_state={},
            detail="SCENE_STATE_PROVIDER_REQUIRED",
            diagnostics={"runner_owned": True, "provider_invoked": False, "source_id": source_id},
        )
    else:
        try:
            observation_options = {}
            if ctx.has_scene_entities:
                observation_options["scene_entity_scope"] = ctx.state_machine.admitted_monitor_scope()
            if node.input_bindings.get("target_direction") is not None:
                observation_options["target_direction"] = _resolve_bound_value(
                    node, "target_direction", ctx.data_outputs, ctx.recognition_results, ctx.input_results
                )
            raw_source_result = ctx.scene_state_provider(
                node=node,
                plan=ctx.plan,
                run_control=ctx.control,
                **observation_options,
            )
            source_result = normalize_scene_state_source_result(raw_source_result)
        except Exception as exc:
            source_result = RuntimeSceneStateSourceResult(
                ok=False,
                scene_state={},
                detail=f"SCENE_STATE_PROVIDER_ERROR: {type(exc).__name__}: {exc}",
                diagnostics={
                    "runner_owned": True,
                    "provider_invoked": True,
                    "source_id": source_id,
                    "exception_type": type(exc).__name__,
                },
            )
    scene_state = dict(source_result.scene_state or {})
    required_fresh = bool(node.params.get("required_fresh", False))
    require_strictly_newer_on_reentry = bool(
        node.params.get("require_strictly_newer_on_reentry", False)
    )
    if source_result.ok and required_fresh and scene_state.get("fresh") is not True:
        source_result = RuntimeSceneStateSourceResult(
            ok=False,
            scene_state=scene_state,
            detail="SCENE_STATE_SOURCE_FRESH_STATE_REQUIRED",
            diagnostics={**dict(source_result.diagnostics), "required_fresh": True},
        )
    previous_scene_state = dict(ctx.scene_source_last_success_by_node.get(ctx.current, {}) or {})
    recency_payload: dict[str, Any] = {}
    if (
        source_result.ok
        and require_strictly_newer_on_reentry
        and previous_scene_state
    ):
        recency = compare_scene_state_recency(previous_scene_state, scene_state)
        recency_payload = recency.to_dict()
        if not recency.is_newer:
            source_result = RuntimeSceneStateSourceResult(
                ok=False,
                scene_state=scene_state,
                detail="SCENE_STATE_SOURCE_STRICTLY_NEWER_REENTRY_REQUIRED",
                diagnostics={
                    **dict(source_result.diagnostics),
                    "required_fresh": bool(required_fresh),
                    "require_strictly_newer_on_reentry": True,
                    "reentry_freshness_contract": SCENE_STATE_REENTRY_FRESHNESS_CONTRACT,
                    "reentry_recency": dict(recency_payload),
                },
            )
    if source_result.ok:
        if require_strictly_newer_on_reentry:
            diagnostics = {
                **dict(source_result.diagnostics),
                "require_strictly_newer_on_reentry": True,
                "reentry_freshness_contract": SCENE_STATE_REENTRY_FRESHNESS_CONTRACT,
                "reentry_reference_present": bool(previous_scene_state),
                "reentry_recency": dict(recency_payload),
            }
            source_result = RuntimeSceneStateSourceResult(
                ok=True,
                scene_state=scene_state,
                detail=str(source_result.detail or "scene_state_observed"),
                diagnostics=diagnostics,
                schema_version=source_result.schema_version,
                contract=source_result.contract,
            )
        ctx.scene_source_last_success_by_node[ctx.current] = dict(scene_state)
    source_payload = source_result.to_dict()
    ctx.data_outputs[ctx.current] = {
        "result": dict(source_payload),
        "source_result": dict(source_payload),
        "scene_state": scene_state,
        "value": scene_state,
        "fresh": bool(scene_state.get("fresh", False)),
    }
    outcome = "success" if source_result.ok else "failure"
    detail = str(source_result.detail or outcome)
    ctx.logs.append(
        f"[SCENE_STATE_SOURCE] {ctx.current} source={source_id} outcome={outcome} "
        f"frame={scene_state.get('frame_id', '-') or '-'} fresh={bool(scene_state.get('fresh', False))} {detail}".rstrip()
    )
    ctx.emit_runtime_event(
        "scene_state_source_observed",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=outcome,
        source_id=source_id,
        frame_id=str(scene_state.get("frame_id", "") or ""),
        fresh=bool(scene_state.get("fresh", False)),
        strict_reentry_required=bool(require_strictly_newer_on_reentry),
        reentry_reference_present=bool(previous_scene_state),
        reentry_newer=(
            bool(recency_payload.get("is_newer", False))
            if previous_scene_state
            else True
        ),
        reentry_reason=str(recency_payload.get("reason", "") or ""),
        reentry_freshness_contract=(
            SCENE_STATE_REENTRY_FRESHNESS_CONTRACT
            if require_strictly_newer_on_reentry
            else ""
        ),
        runner_owned=True,
        provider_business_orchestration=False,
    )
    if ctx.active_intent_cycle is not None and int(ctx.active_intent_cycle.get("issued_input_count", 0) or 0) > 0:
        expected_src_node = str(ctx.active_intent_cycle.get("before_source_node_id", "") or "")
        source_matches = (not expected_src_node) or (str(ctx.current) == expected_src_node)
        if source_matches:
            now_obs_mono = float(ctx.observation_monotonic())
            is_ctrl_interrupted = bool(
                ctx.control.snapshot().get("stop_requested") or ctx.control.snapshot().get("cancel_requested")
            )
            if not source_result.ok or scene_state.get("fresh") is not True:
                _settle_active_intent_cycle(ctx,
                    None,
                    now_mono=now_obs_mono,
                    interrupted=is_ctrl_interrupted,
                )
            else:
                after_anchor = normalize_observation_anchor(scene_state)
                after_fid = str(after_anchor.get("frame_id", "") or "")
                after_t = float(after_anchor.get("captured_at_monotonic", 0.0) or 0.0)
                after_obs_s = float(after_anchor.get("observed_at_ms", 0.0) or 0.0) / 1000.0
                effective_after_t = after_t if after_t > 0.0 else after_obs_s
                act_end = float(ctx.active_intent_cycle.get("last_action_completed_monotonic", 0.0) or 0.0)
                if (
                    after_fid
                    and after_fid != str(ctx.active_intent_cycle.get("before_frame_id", "") or "")
                    and effective_after_t > 0.0
                    and effective_after_t >= act_end
                ):
                    _settle_active_intent_cycle(ctx,
                        scene_state,
                        now_mono=now_obs_mono,
                        interrupted=is_ctrl_interrupted,
                    )
    return _StepResult(outcome=outcome, detail=detail)


def encounter_state(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    scene_state_value = _resolve_bound_value(
        node, "scene_state", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    verified_terminal_fact_value = _resolve_bound_value(
        node, "verified_terminal_fact", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    state_key = f"__encounter_state__:{ctx.current}"
    previous_payload = ctx.variable_store.get(state_key)
    try:
        previous_encounter_state = EncounterState.from_dict(
            previous_payload if isinstance(previous_payload, dict) else {}
        )
        reduction = reduce_encounter_state(
            previous_state=previous_encounter_state,
            scene_state=(
                dict(scene_state_value)
                if isinstance(scene_state_value, dict)
                else {}
            ),
            verified_terminal_fact=(
                dict(verified_terminal_fact_value)
                if isinstance(verified_terminal_fact_value, dict)
                else {}
            ),
            policy=dict(node.params.get("encounter_policy", {}) or {}),
            run_id=str(ctx.control.run_id or "run"),
            reducer_node_id=ctx.current,
        )
    except Exception as exc:
        previous_encounter_state = EncounterState.from_dict(
            previous_payload if isinstance(previous_payload, dict) else {}
        )
        reduction = EncounterReductionResult(
            ok=False,
            state=previous_encounter_state,
            transition=EncounterTransition(
                transition_kind="rejected",
                from_lifecycle=previous_encounter_state.lifecycle,
                to_lifecycle=previous_encounter_state.lifecycle,
                encounter_id=previous_encounter_state.encounter_id,
                generation=previous_encounter_state.generation,
                revision=previous_encounter_state.revision,
                reason="ENCOUNTER_STATE_REDUCER_EXCEPTION",
            ),
            detail=f"ENCOUNTER_STATE_REDUCER_EXCEPTION: {type(exc).__name__}: {exc}",
            diagnostics={"exception_type": type(exc).__name__},
        )
    reduction_payload = reduction.to_dict()
    state_payload = reduction.state.to_dict()
    transition_payload = reduction.transition.to_dict()
    if reduction.ok:
        ctx.variable_store[state_key] = dict(state_payload)
    ctx.data_outputs[ctx.current] = {
        "result": dict(reduction_payload),
        "reduction_result": dict(reduction_payload),
        "encounter_state": dict(state_payload),
        "encounter_transition": dict(transition_payload),
        "lifecycle": str(state_payload.get("lifecycle", "")),
        "encounter_id": str(state_payload.get("encounter_id", "")),
        "generation": int(state_payload.get("generation", 0) or 0),
        "revision": int(state_payload.get("revision", 0) or 0),
    }
    outcome = "success" if reduction.ok else "failure"
    detail = str(reduction.detail or outcome)
    ctx.logs.append(
        f"[ENCOUNTER_STATE] {ctx.current} outcome={outcome} "
        f"lifecycle={state_payload.get('lifecycle', '-')} "
        f"generation={state_payload.get('generation', 0)} "
        f"revision={state_payload.get('revision', 0)} {detail}"
    )
    ctx.emit_runtime_event(
        "encounter_state_reduced" if reduction.ok else "encounter_state_rejected",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=outcome,
        encounter_id=str(state_payload.get("encounter_id", "") or ""),
        encounter_generation=int(state_payload.get("generation", 0) or 0),
        encounter_revision=int(state_payload.get("revision", 0) or 0),
        encounter_lifecycle=str(state_payload.get("lifecycle", "") or ""),
        transition_kind=str(transition_payload.get("transition_kind", "") or ""),
        member_count=len(list(state_payload.get("members", []) or [])),
        completed_target_count=len(list(state_payload.get("completed_targets", []) or [])),
        execution_authority=False,
        input_authority=False,
        capture_authority=False,
        runner_owned=True,
    )
    return _StepResult(outcome=outcome, detail=detail)


def bounded_cycle_gate(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    state_key = f"__bounded_cycle_gate__:{ctx.current}"
    previous_state = ctx.variable_store.get(state_key)
    cycle_state = advance_bounded_cycle_gate(
        gate_id=ctx.current,
        previous_state=previous_state,
        max_cycles=int(node.params.get("max_cycles", 3) or 0),
        dispatch_count=len(ctx.bounded_dispatch_receipt_ids),
        max_dispatches=int(node.params.get("max_dispatches", 1) or 0),
        max_elapsed_ms=int(node.params.get("max_elapsed_ms", 0) or 0),
        complete_on_dispatch_budget=bool(node.params.get("complete_on_dispatch_budget", False)),
        now_monotonic=time.monotonic(),
    )
    cycle_payload = cycle_state.to_dict()
    ctx.variable_store[state_key] = dict(cycle_payload)
    ctx.data_outputs[ctx.current] = {
        "result": dict(cycle_payload),
        "cycle_state": dict(cycle_payload),
        "cycle_index": int(cycle_state.current_cycle),
        "started_cycles": int(cycle_state.started_cycles),
        "dispatch_count": int(cycle_state.dispatch_count),
        "dispatch_allowed": bool(cycle_state.dispatch_allowed),
        "remaining_dispatches": int(cycle_state.remaining_dispatches),
        "remaining_cycles": max(0, int(cycle_state.max_cycles) - int(cycle_state.started_cycles)),
        "elapsed_ms": int(cycle_state.elapsed_ms),
        "max_elapsed_ms": int(cycle_state.max_elapsed_ms),
        "remaining_elapsed_ms": int(cycle_state.remaining_elapsed_ms),
        "complete_on_dispatch_budget": bool(node.params.get("complete_on_dispatch_budget", False)),
    }
    outcome = str(cycle_state.outcome)
    ctx.task_progress.record_round_gate(ctx.current, outcome)
    detail = str(cycle_state.detail)
    ctx.logs.append(
        f"[BOUNDED_CYCLE_GATE] {ctx.current} outcome={outcome} "
        f"cycle={cycle_state.current_cycle}/{cycle_state.max_cycles} "
        f"elapsed_ms={cycle_state.elapsed_ms}/{cycle_state.max_elapsed_ms or 'disabled'} "
        f"dispatches={cycle_state.dispatch_count}/{cycle_state.max_dispatches} {detail}".rstrip()
    )
    ctx.emit_runtime_event(
        "bounded_reactive_cycle_gate",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=outcome,
        cycle_index=int(cycle_state.current_cycle),
        started_cycles=int(cycle_state.started_cycles),
        max_cycles=int(cycle_state.max_cycles),
        dispatch_count=int(cycle_state.dispatch_count),
        max_dispatches=int(cycle_state.max_dispatches),
        dispatch_allowed=bool(cycle_state.dispatch_allowed),
        remaining_dispatches=int(cycle_state.remaining_dispatches),
        elapsed_ms=int(cycle_state.elapsed_ms),
        max_elapsed_ms=int(cycle_state.max_elapsed_ms),
        remaining_elapsed_ms=int(cycle_state.remaining_elapsed_ms),
        monotonic_time_budget=bool(cycle_state.max_elapsed_ms > 0),
        complete_on_dispatch_budget=bool(node.params.get("complete_on_dispatch_budget", False)),
        runner_owned=True,
    )
    return _StepResult(outcome=outcome, detail=detail)


def declarative_candidate_evaluator(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    raw_scene_state = _resolve_bound_value(
        node, "scene_state", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if ctx.real_observation:
        if raw_scene_state is None or (isinstance(raw_scene_state, dict) and _evidence_mock_or_stale_kind(raw_scene_state) == "mock"):
            raw_scene_state = {}
    elif raw_scene_state is None:
        raw_scene_state = node.params.get("scene_state", {})
    raw_rules = _resolve_bound_value(
        node, "rules", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if raw_rules is None:
        raw_rules = node.params.get("rules", [])
    if isinstance(raw_rules, dict) and "rules" in raw_rules:
        raw_rules = raw_rules.get("rules")
    decision_now_ms, decision_clock_source = ctx.runner_owned_now_ms(node)
    evaluation = evaluate_declarative_candidate_rules(
        raw_scene_state,
        raw_rules if isinstance(raw_rules, list) else [],
        now_ms=decision_now_ms,
        default_candidate_ttl_ms=int(node.params.get("default_candidate_ttl_ms", 800) or 800),
        strategy_utility_projector=ctx.strategy_utility_projector,
        require_strategy_projection=True,
    )
    evaluation_payload = evaluation.to_dict()
    behavior_profile_id = str(node.params.get("behavior_profile_id", "") or "")
    behavior_profile_contract = str(node.params.get("behavior_profile_contract", "") or "")
    if behavior_profile_id:
        evaluation_payload["behavior_profile_id"] = behavior_profile_id
        evaluation_payload["behavior_profile_contract"] = behavior_profile_contract
        evaluation_payload["behavior_profile_scope"] = dict(node.params.get("behavior_profile_scope", {}) or {})
    revalidation_context = {
        "schema_version": "declarative_candidate_revalidation_context_v0_1",
        "contract": "saved_rules_exact_pre_issue_priority_revalidation_v0_1",
        "evaluator_op": DECLARATIVE_CANDIDATE_EVALUATOR_OP,
        "rules": deepcopy(raw_rules if isinstance(raw_rules, list) else []),
        "default_candidate_ttl_ms": int(
            node.params.get("default_candidate_ttl_ms", 800) or 800
        ),
        "source_node_id": str(ctx.current),
        "business_intent_names_hardcoded": False,
        "behavior_profile_id": behavior_profile_id,
        "behavior_profile_contract": behavior_profile_contract,
    }
    evaluation_payload["revalidation_context"] = dict(revalidation_context)
    candidates_payload = list(evaluation_payload.get("candidates", []) or [])
    ctx.data_outputs[ctx.current] = {
        "result": dict(evaluation_payload),
        "evaluation_result": dict(evaluation_payload),
        "revalidation_context": dict(revalidation_context),
        "candidates": candidates_payload,
        "scene_fresh": bool(evaluation.scene_fresh),
        "outcome": str(evaluation.outcome),
        "real_input": False,
        "decision_now_ms": decision_now_ms,
        "decision_clock_source": decision_clock_source,
    }
    outcome = "success" if evaluation.ok else "failure"
    detail = str(evaluation.detail or evaluation.outcome)
    ctx.logs.append(
        f"[DECLARATIVE_CANDIDATES] {ctx.current} outcome={evaluation.outcome} "
        f"candidates={len(candidates_payload)} scene_fresh={evaluation.scene_fresh} "
        f"real_input=False {detail}".rstrip()
    )
    ctx.emit_runtime_event(
        "declarative_candidates_evaluated",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=str(evaluation.outcome),
        candidate_count=len(candidates_payload),
        candidate_kinds=[str(item.get("intent_kind", "") or "") for item in candidates_payload],
        decisions=list(evaluation_payload.get("decisions", []) or []),
        scene_fresh=bool(evaluation.scene_fresh),
        business_intent_names_hardcoded=False,
        decision_now_ms=decision_now_ms,
        decision_clock_source=decision_clock_source,
        strategy_projection_count=int(evaluation.diagnostics.get("strategy_projection_count", 0) or 0),
        strategy_projection_rejection_count=int(evaluation.diagnostics.get("strategy_projection_rejection_count", 0) or 0),
        strategy_utility_projector_available=ctx.strategy_utility_projector is not None,
        real_input=False,
    )
    return _StepResult(outcome=outcome, detail=detail)


def scene_condition_evaluator(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    raw_scene_state = _resolve_bound_value(
        node, "scene_state", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if ctx.real_observation:
        if raw_scene_state is None or (isinstance(raw_scene_state, dict) and _evidence_mock_or_stale_kind(raw_scene_state) == "mock"):
            raw_scene_state = {}
    elif raw_scene_state is None:
        raw_scene_state = node.params.get("scene_state", {})
    decision_now_ms, decision_clock_source = ctx.runner_owned_now_ms(node)
    evaluation = evaluate_scene_state_conditions(
        raw_scene_state,
        now_ms=decision_now_ms,
        hp_low_threshold=explicit_float_value(node.params.get("hp_low_threshold"), 0.30),
        move_priority=explicit_int_value(node.params.get("move_priority"), 30),
        potion_priority=explicit_int_value(node.params.get("potion_priority"), 80),
        open_menu_priority=explicit_int_value(node.params.get("open_menu_priority"), 20),
        candidate_ttl_ms=int(node.params.get("candidate_ttl_ms", 800) or 800),
    )
    evaluation_payload = evaluation.to_dict()
    candidates_payload = list(evaluation_payload.get("candidates", []) or [])
    entity_role = str(node.params.get("target_entity_role", "") or "")
    entity_id = str(node.params.get("target_entity_id", "") or "")
    entity_count = project_scene_entity_count(
        raw_scene_state, role=entity_role, entity_id=entity_id, now_ms=decision_now_ms
    )
    ctx.data_outputs[ctx.current] = {
        "result": dict(evaluation_payload),
        "evaluation_result": dict(evaluation_payload),
        "entity_count": entity_count,
        "entity_visible": entity_count > 0 if entity_count is not None else None,
        "entity_count_known": entity_count is not None,
        "candidates": candidates_payload,
        "scene_fresh": bool(evaluation.scene_fresh),
        "outcome": str(evaluation.outcome),
        "real_input": False,
        "decision_now_ms": decision_now_ms,
        "decision_clock_source": decision_clock_source,
    }
    outcome = "success" if evaluation.ok else "failure"
    detail = str(evaluation.detail or evaluation.outcome)
    ctx.logs.append(
        f"[SCENE_CONDITIONS] {ctx.current} outcome={evaluation.outcome} "
        f"candidates={len(candidates_payload)} scene_fresh={evaluation.scene_fresh} "
        f"real_input=False {detail}".rstrip()
    )
    ctx.emit_runtime_event(
        "scene_conditions_evaluated",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=str(evaluation.outcome),
        candidate_count=len(candidates_payload),
        candidate_kinds=[str(item.get("intent_kind", "") or "") for item in candidates_payload],
        decisions=list(evaluation_payload.get("decisions", []) or []),
        scene_fresh=bool(evaluation.scene_fresh),
        decision_now_ms=decision_now_ms,
        decision_clock_source=decision_clock_source,
        real_input=False,
    )
    return _StepResult(outcome=outcome, detail=detail)


def intent_arbiter(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    raw_candidates = _resolve_bound_value(
        node, "candidates", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if raw_candidates is None:
        raw_candidates = node.params.get("candidates", [])
    if isinstance(raw_candidates, dict):
        raw_candidates = raw_candidates.get("candidates", raw_candidates.get("result", []))
    if not isinstance(raw_candidates, list):
        raw_candidates = []

    raw_active = _resolve_bound_value(
        node, "current_active_intent", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if raw_active is None:
        raw_active = node.params.get("current_active_intent")
    if isinstance(raw_active, dict) and "active_intent" in raw_active:
        raw_active = raw_active.get("active_intent")

    raw_terminal_goal = _resolve_bound_value(
        node, "terminal_goal_record", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if raw_terminal_goal is None:
        raw_terminal_goal = node.params.get("terminal_goal_record")
    if isinstance(raw_terminal_goal, dict) and "closed_goal" in raw_terminal_goal:
        raw_terminal_goal = raw_terminal_goal.get("closed_goal")

    raw_scene_fresh = _resolve_bound_value(
        node, "scene_fresh", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    scene_fresh = bool(
        node.params.get("scene_fresh", True) if raw_scene_fresh is None else raw_scene_fresh
    )
    raw_scene_state = _resolve_bound_value(
        node, "scene_state", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if isinstance(raw_scene_state, dict) and "scene_state" in raw_scene_state:
        raw_scene_state = raw_scene_state.get("scene_state")
    decision_now_ms, decision_clock_source = ctx.runner_owned_now_ms(node)
    arbitration = arbitrate_intent_candidates(
        raw_candidates,
        now_ms=decision_now_ms,
        scene_fresh=scene_fresh,
        current_active_intent=raw_active,
        terminal_goal_record=raw_terminal_goal,
        current_scene_state=raw_scene_state,
        min_utility=node.params.get("min_utility"),
    )
    arbitration_payload = arbitration.to_dict()
    active_payload = arbitration_payload.get("active_intent")
    arb_outcome = str(arbitration_payload.get("outcome", "") or "")
    scene_binding_ref = node.input_bindings.get("scene_state")
    bound_scene_src = str(getattr(scene_binding_ref, "source_node", "") or "")
    if arb_outcome == "selected" and isinstance(active_payload, dict):
        sel_payload = dict(active_payload.get("payload", {}) or {})
        sel_binding_id = str(sel_payload.get("decision_profile_binding_id", "") or "").strip()
        if sel_binding_id:
            prev_ch = ctx.decision_channel_state.get(sel_binding_id, {})
            ctx.decision_channel_state[sel_binding_id] = {
                "last_selected_ms": int(decision_now_ms),
                "selection_count": int(prev_ch.get("selection_count", 0) or 0) + 1,
            }
        if ctx.active_handoff_episode is None and ctx.active_stage_cycle is None:
            now_sel_mono = float(ctx.observation_monotonic())
            if ctx.active_intent_cycle is not None and int(ctx.active_intent_cycle.get("issued_input_count", 0) or 0) > 0:
                prev_after = (
                    raw_scene_state
                    if isinstance(raw_scene_state, Mapping)
                    and str(normalize_observation_anchor(raw_scene_state).get("frame_id", "") or "")
                    != str(ctx.active_intent_cycle.get("before_frame_id", "") or "")
                    else None
                )
                _settle_active_intent_cycle(ctx,
                    prev_after,
                    now_mono=now_sel_mono,
                    interrupted=bool(ctx.control.snapshot().get("stop_requested") or ctx.control.snapshot().get("cancel_requested")),
                )
            ctx.intent_cycle_seq += 1
            before_scene = deepcopy(dict(raw_scene_state)) if isinstance(raw_scene_state, Mapping) else None
            before_anchor = normalize_observation_anchor(before_scene)
            raw_assertion = sel_payload.get("effect_assertion")
            ctx.active_intent_cycle = {
                "episode_id": f"intent_cycle:{ctx.control.run_id}:{ctx.intent_cycle_seq}",
                "action_id": f"intent_cycle:{ctx.current}:{ctx.intent_cycle_seq}:{active_payload.get('intent_kind', '')}",
                "node_id": str(ctx.current),
                "intent_id": str(active_payload.get("intent_id", "") or ""),
                "intent_kind": str(active_payload.get("intent_kind", "") or ""),
                "strategy_id": str(active_payload.get("strategy_id", "") or ""),
                "binding_id": sel_binding_id,
                "postcondition": deepcopy(dict(raw_assertion)) if isinstance(raw_assertion, Mapping) and raw_assertion else None,
                "before_observation": before_scene,
                "before_frame_id": str(before_anchor.get("frame_id", "") or ""),
                "before_source_node_id": bound_scene_src,
                "started_monotonic": now_sel_mono,
                "started_at_ms": int(now_sel_mono * 1000.0),
                "first_action_monotonic": 0.0,
                "last_action_completed_monotonic": 0.0,
                "issued_input_count": 0,
                "real_input": False,
                "input_clean": True,
            }
    elif arb_outcome == "kept_active" and isinstance(active_payload, dict):
        if ctx.active_handoff_episode is None and ctx.active_stage_cycle is None:
            now_sel_mono = float(ctx.observation_monotonic())
            if ctx.active_intent_cycle is not None and int(ctx.active_intent_cycle.get("issued_input_count", 0) or 0) > 0:
                prev_after = (
                    raw_scene_state
                    if isinstance(raw_scene_state, Mapping)
                    and str(normalize_observation_anchor(raw_scene_state).get("frame_id", "") or "")
                    != str(ctx.active_intent_cycle.get("before_frame_id", "") or "")
                    else None
                )
                _settle_active_intent_cycle(ctx,
                    prev_after,
                    now_mono=now_sel_mono,
                    interrupted=bool(ctx.control.snapshot().get("stop_requested") or ctx.control.snapshot().get("cancel_requested")),
                )
            if ctx.active_intent_cycle is None:
                kept_payload = dict(active_payload.get("payload", {}) or {})
                kept_binding_id = str(kept_payload.get("decision_profile_binding_id", "") or "").strip()
                ctx.intent_cycle_seq += 1
                before_scene = deepcopy(dict(raw_scene_state)) if isinstance(raw_scene_state, Mapping) else None
                before_anchor = normalize_observation_anchor(before_scene)
                raw_assertion = kept_payload.get("effect_assertion")
                ctx.active_intent_cycle = {
                    "episode_id": f"intent_cycle:{ctx.control.run_id}:{ctx.intent_cycle_seq}",
                    "action_id": f"intent_cycle:{ctx.current}:{ctx.intent_cycle_seq}:{active_payload.get('intent_kind', '')}",
                    "node_id": str(ctx.current),
                    "intent_id": str(active_payload.get("intent_id", "") or ""),
                    "intent_kind": str(active_payload.get("intent_kind", "") or ""),
                    "strategy_id": str(active_payload.get("strategy_id", "") or ""),
                    "binding_id": kept_binding_id,
                    "postcondition": deepcopy(dict(raw_assertion)) if isinstance(raw_assertion, Mapping) and raw_assertion else None,
                    "before_observation": before_scene,
                    "before_frame_id": str(before_anchor.get("frame_id", "") or ""),
                    "before_source_node_id": bound_scene_src,
                    "started_monotonic": now_sel_mono,
                    "started_at_ms": int(now_sel_mono * 1000.0),
                    "first_action_monotonic": 0.0,
                    "last_action_completed_monotonic": 0.0,
                    "issued_input_count": 0,
                    "real_input": False,
                    "input_clean": True,
                }
    elif arb_outcome == "no_candidate":
        if ctx.active_handoff_episode is None and ctx.active_stage_cycle is None:
            _clear_or_settle_intent_cycle(ctx, float(ctx.observation_monotonic()))
    ctx.data_outputs[ctx.current] = {
        "result": dict(arbitration_payload),
        "arbitration_result": dict(arbitration_payload),
        "active_intent": dict(active_payload) if isinstance(active_payload, dict) else None,
        "selected_candidate_id": str(arbitration_payload.get("selected_candidate_id", "") or ""),
        "preempted_intent_id": str(arbitration_payload.get("preempted_intent_id", "") or ""),
        "invalidated_intent_id": str(arbitration_payload.get("invalidated_intent_id", "") or ""),
        "arbitration_revision": str(arbitration_payload.get("arbitration_revision", "") or ""),
        "outcome": str(arbitration_payload.get("outcome", "failure") or "failure"),
        "real_input": False,
        "decision_now_ms": decision_now_ms,
        "decision_clock_source": decision_clock_source,
    }
    outcome = str(arbitration_payload.get("outcome", "failure") or "failure")
    if not arbitration.ok:
        outcome = "failure"
    detail = str(arbitration_payload.get("detail", "") or outcome)
    ctx.logs.append(
        f"[INTENT_ARBITER] {ctx.current} outcome={outcome} "
        f"selected={arbitration_payload.get('selected_candidate_id', '') or '-'} "
        f"candidates={len(raw_candidates)} real_input=False {detail}".rstrip()
    )
    ctx.emit_runtime_event(
        "intent_arbitrated",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=outcome,
        active_intent=dict(active_payload) if isinstance(active_payload, dict) else None,
        selected_candidate_id=str(arbitration_payload.get("selected_candidate_id", "") or ""),
        preempted_intent_id=str(arbitration_payload.get("preempted_intent_id", "") or ""),
        invalidated_intent_id=str(arbitration_payload.get("invalidated_intent_id", "") or ""),
        arbitration_diagnostics=dict(arbitration_payload.get("diagnostics", {}) or {}),
        candidate_decisions=list(arbitration_payload.get("candidate_decisions", []) or []),
        decision_now_ms=decision_now_ms,
        decision_clock_source=decision_clock_source,
        real_input=False,
    )
    return _StepResult(outcome=outcome, detail=detail)


def intent_dispatch_admission(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    raw_active_intent = _resolve_bound_value(
        node, "active_intent", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if raw_active_intent is None:
        raw_active_intent = node.params.get("active_intent")
    if isinstance(raw_active_intent, dict) and "active_intent" in raw_active_intent:
        raw_active_intent = raw_active_intent.get("active_intent")
    raw_scene_state = _resolve_bound_value(
        node, "scene_state", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if raw_scene_state is None:
        raw_scene_state = node.params.get("scene_state")
    if isinstance(raw_scene_state, dict) and "scene_state" in raw_scene_state:
        raw_scene_state = raw_scene_state.get("scene_state")
    raw_revision = _resolve_bound_value(
        node, "arbitration_revision", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    expected_revision = str(
        node.params.get("arbitration_revision", "")
        if raw_revision is None else raw_revision
    )
    raw_candidate_revalidation_context = _resolve_bound_value(
        node,
        "candidate_revalidation_context",
        ctx.data_outputs,
        ctx.recognition_results,
        ctx.input_results,
    )
    if raw_candidate_revalidation_context is None:
        raw_candidate_revalidation_context = node.params.get(
            "candidate_revalidation_context"
        )
    raw_decision_profile_revalidation_context = _resolve_bound_value(
        node,
        "decision_profile_revalidation_context",
        ctx.data_outputs,
        ctx.recognition_results,
        ctx.input_results,
    )
    if raw_decision_profile_revalidation_context is None:
        raw_decision_profile_revalidation_context = node.params.get(
            "decision_profile_revalidation_context"
        )
    decision_now_ms, decision_clock_source = ctx.runner_owned_now_ms(node)
    admission = admit_intent_dispatch(
        raw_active_intent,
        raw_scene_state,
        now_ms=decision_now_ms,
        expected_arbitration_revision=expected_revision,
        candidate_revalidation_context=raw_candidate_revalidation_context,
        decision_profile_revalidation_context=raw_decision_profile_revalidation_context,
        require_latest_priority_revalidation=bool(
            node.params.get("require_latest_priority_revalidation", False)
        ),
        max_source_frame_age_ms=max(0.0, float(node.params.get("max_source_frame_age_ms", 0.0) or 0.0)),
        max_issue_source_frame_age_ms=max(0.0, float(node.params.get("max_issue_source_frame_age_ms", 0.0) or 0.0)),
        max_revalidated_source_frame_age_ms=max(0.0, float(node.params.get("max_revalidated_source_frame_age_ms", 0.0) or 0.0)),
        max_scene_observation_age_ms=max(0.0, float(node.params.get("max_scene_observation_age_ms", 0.0) or 0.0)),
        max_target_revalidation_delta_px=max(0.0, float(node.params.get("max_target_revalidation_delta_px", 0.0) or 0.0)),
    )
    admission_payload = admission.to_dict()
    action_target = admission_payload.get("action_target")
    if isinstance(action_target, dict):
        action_target = dict(action_target)
        action_target["created_by"] = ctx.current
        action_target["source_node"] = ctx.current
        ctx.action_targets[ctx.current] = dict(action_target)
    else:
        ctx.action_targets.pop(ctx.current, None)
    semantic_action_request = admission_payload.get("semantic_action_request")
    if isinstance(semantic_action_request, dict):
        semantic_action_request = dict(semantic_action_request)
        semantic_action_request["created_by"] = ctx.current
        semantic_action_request["source_node"] = ctx.current
    else:
        semantic_action_request = None
    ctx.data_outputs[ctx.current] = {
        "result": dict(admission_payload),
        "admission_result": dict(admission_payload),
        "action_target": dict(action_target) if isinstance(action_target, dict) else None,
        "target": dict(action_target) if isinstance(action_target, dict) else None,
        "semantic_action_request": (
            dict(semantic_action_request)
            if isinstance(semantic_action_request, dict)
            else None
        ),
        "admitted": bool(admission.admitted),
        "reason": str(admission.reason),
        "arbitration_revision": str(admission.arbitration_revision),
        "decision_now_ms": decision_now_ms,
        "decision_clock_source": decision_clock_source,
        "real_input": False,
    }
    outcome = (
        "semantic_admitted"
        if admission.admitted and isinstance(semantic_action_request, dict)
        else "admitted"
        if admission.admitted
        else "rejected"
        if admission.ok
        else "failure"
    )
    detail = str(admission.reason or outcome)
    ctx.logs.append(
        f"[INTENT_DISPATCH_ADMISSION] {ctx.current} outcome={outcome} "
        f"target={admission.target_identity or '-'} real_input=False {detail}"
    )
    ctx.emit_runtime_event(
        "intent_dispatch_admitted" if admission.admitted else "intent_dispatch_rejected",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=outcome,
        target_identity=str(admission.target_identity),
        arbitration_revision=str(admission.arbitration_revision),
        admission_diagnostics=dict(admission.diagnostics),
        semantic_action_request=(
            dict(semantic_action_request)
            if isinstance(semantic_action_request, dict)
            else None
        ),
        decision_now_ms=decision_now_ms,
        decision_clock_source=decision_clock_source,
        real_input=False,
    )
    return _StepResult(outcome=outcome, detail=detail)


def decision_profile_stack(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    decision_now_ms, decision_clock_source = ctx.runner_owned_now_ms(node)
    stack_payload = node.params.get("decision_profile_stack_payload", {})
    stack_payload_dict = stack_payload if isinstance(stack_payload, dict) else {}
    require_real_obs = bool(
        stack_payload_dict.get(
            "require_real_observation",
            stack_payload_dict.get("selection_mode") == "all_matching_star",
        )
    )
    raw_scene_state = _resolve_bound_value(
        node, "scene_state", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if raw_scene_state is None:
        raw_scene_state = node.params.get("scene_state")
    if node.input_bindings.get("scene_state") is None and not raw_scene_state:
        raw_scene_state = {} if require_real_obs else _build_orchestrator_stage_scene_state(ctx, decision_now_ms)
    elif raw_scene_state is None:
        raw_scene_state = {}
    raw_encounter_state = _resolve_bound_value(
        node, "encounter_state", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    encounter_context = (
        dict(raw_encounter_state) if isinstance(raw_encounter_state, dict) else {}
    )
    encounter_context_summary = {
        "present": bool(encounter_context),
        "encounter_id": str(encounter_context.get("encounter_id", "") or ""),
        "generation": int(encounter_context.get("generation", 0) or 0),
        "revision": int(encounter_context.get("revision", 0) or 0),
        "lifecycle": str(encounter_context.get("lifecycle", "") or ""),
        "member_count": len(list(encounter_context.get("members", []) or [])),
        "completed_target_count": len(list(encounter_context.get("completed_targets", []) or [])),
        "decision_authority": False,
    }
    evaluation_payload = evaluate_contextual_decision_profile_stack(
        raw_scene_state,
        stack_payload_dict,
        now_ms=decision_now_ms,
        strategy_utility_projector=ctx.strategy_utility_projector,
        require_strategy_projection=True,
        channel_state=ctx.decision_channel_state,
        require_real_observation=require_real_obs,
    )
    stack_id = str(node.params.get("decision_profile_stack_id", "") or "")
    evaluation_payload["decision_profile_stack_id"] = stack_id
    evaluation_payload["decision_profile_stack_contract"] = str(
        node.params.get("decision_profile_stack_contract", "") or ""
    )
    evaluation_payload["encounter_state_context"] = dict(encounter_context_summary)
    candidates_payload = list(evaluation_payload.get("candidates", []) or [])
    revalidation_context = build_decision_profile_stack_revalidation_context(
        stack_payload if isinstance(stack_payload, dict) else {},
        stack_id=stack_id,
        source_node_id=str(ctx.current),
        channel_state=ctx.decision_channel_state,
    )
    evaluation_payload["revalidation_context"] = dict(revalidation_context)
    ctx.data_outputs[ctx.current] = {
        "result": dict(evaluation_payload),
        "evaluation_result": dict(evaluation_payload),
        "revalidation_context": dict(revalidation_context),
        "candidates": candidates_payload,
        "scene_fresh": bool(evaluation_payload.get("scene_fresh", False)),
        "outcome": str(evaluation_payload.get("outcome", "failure")),
        "real_input": False,
        "decision_now_ms": decision_now_ms,
        "decision_clock_source": decision_clock_source,
        "encounter_state_context": dict(encounter_context_summary),
    }
    outcome = "success" if bool(evaluation_payload.get("ok", False)) else "failure"
    detail = str(evaluation_payload.get("detail", evaluation_payload.get("outcome", "")) or "")
    ctx.logs.append(
        f"[DECISION_PROFILE_STACK] {ctx.current} outcome={evaluation_payload.get('outcome')} "
        f"selected={len(evaluation_payload.get('selected_bindings', []) or [])} "
        f"candidates={len(candidates_payload)} real_input=False {detail}".rstrip()
    )
    ctx.emit_runtime_event(
        "contextual_decision_profiles_evaluated",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=str(evaluation_payload.get("outcome", "")),
        decision_profile_stack_id=stack_id,
        candidate_count=len(candidates_payload),
        encounter_state_present=bool(encounter_context_summary.get("present", False)),
        encounter_id=str(encounter_context_summary.get("encounter_id", "") or ""),
        encounter_generation=int(encounter_context_summary.get("generation", 0) or 0),
        encounter_revision=int(encounter_context_summary.get("revision", 0) or 0),
        encounter_lifecycle=str(encounter_context_summary.get("lifecycle", "") or ""),
        encounter_context_decision_authority=False,
        real_input=False,
        runner_owned=True,
    )
    return _StepResult(outcome=outcome, detail=detail)


def route_profile_evaluator(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    raw_scene_state = _resolve_bound_value(
        node, "scene_state", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if raw_scene_state is None:
        raw_scene_state = node.params.get("scene_state", {})
    raw_profile = node.params.get("route_profile_payload", {})
    decision_now_ms, decision_clock_source = ctx.runner_owned_now_ms(node)
    evaluation_payload = evaluate_route_profile(
        raw_scene_state,
        raw_profile if isinstance(raw_profile, dict) else {},
        now_ms=decision_now_ms,
        strategy_utility_projector=ctx.strategy_utility_projector,
        require_strategy_projection=True,
    )
    route_profile_id = str(node.params.get("route_profile_id", "") or "")
    route_profile_contract = str(node.params.get("route_profile_contract", "") or "")
    if route_profile_id:
        evaluation_payload["route_profile_id"] = route_profile_id
        evaluation_payload["route_profile_contract"] = route_profile_contract
        evaluation_payload["route_profile_scope"] = dict(node.params.get("route_profile_scope", {}) or {})
    revalidation_context = {
        "schema_version": "route_profile_revalidation_context_v0_1",
        "contract": "saved_route_profile_exact_pre_issue_route_candidate_revalidation_v0_1",
        "evaluator_op": ROUTE_PROFILE_EVALUATOR_OP,
        "route_profile_id": route_profile_id,
        "route_profile_contract": route_profile_contract,
        "route_profile_payload": deepcopy(raw_profile if isinstance(raw_profile, dict) else {}),
        "source_node_id": str(ctx.current),
        "business_route_names_hardcoded": False,
        "real_input": False,
    }
    evaluation_payload["revalidation_context"] = dict(revalidation_context)
    candidates_payload = list(evaluation_payload.get("candidates", []) or [])
    ctx.data_outputs[ctx.current] = {
        "result": dict(evaluation_payload),
        "evaluation_result": dict(evaluation_payload),
        "revalidation_context": dict(revalidation_context),
        "candidates": candidates_payload,
        "scene_fresh": bool(evaluation_payload.get("scene_fresh", False)),
        "outcome": str(evaluation_payload.get("outcome", "failure")),
        "real_input": False,
        "decision_now_ms": decision_now_ms,
        "decision_clock_source": decision_clock_source,
    }
    outcome = "success" if bool(evaluation_payload.get("ok", False)) else "failure"
    detail = str(evaluation_payload.get("detail", evaluation_payload.get("outcome", "")) or "")
    ctx.logs.append(
        f"[ROUTE_PROFILE] {ctx.current} outcome={evaluation_payload.get('outcome')} "
        f"route={evaluation_payload.get('selected_route_id', '')} "
        f"waypoint={evaluation_payload.get('selected_waypoint_id', '')} "
        f"candidates={len(candidates_payload)} real_input=False {detail}".rstrip()
    )
    ctx.emit_runtime_event(
        "route_profile_candidates_evaluated",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=str(evaluation_payload.get("outcome", "")),
        route_profile_id=route_profile_id,
        selected_route_id=str(evaluation_payload.get("selected_route_id", "") or ""),
        selected_waypoint_id=str(evaluation_payload.get("selected_waypoint_id", "") or ""),
        candidate_count=len(candidates_payload),
        real_input=False,
        runner_owned=True,
    )
    return _StepResult(outcome=outcome, detail=detail)


def active_goal_lifecycle(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    raw_active_intent = _resolve_bound_value(
        node, "active_intent", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if raw_active_intent is None:
        raw_active_intent = node.params.get("active_intent")
    if isinstance(raw_active_intent, dict) and "active_intent" in raw_active_intent:
        raw_active_intent = raw_active_intent.get("active_intent")

    raw_current_goal = _resolve_bound_value(
        node, "current_active_goal", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if raw_current_goal is None:
        raw_current_goal = node.params.get("current_active_goal")
    if isinstance(raw_current_goal, dict) and "current_active_goal" in raw_current_goal:
        raw_current_goal = raw_current_goal.get("current_active_goal")

    raw_feedback = _resolve_bound_value(
        node, "result_feedback", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if raw_feedback is None:
        raw_feedback = node.params.get("result_feedback")
    if isinstance(raw_feedback, dict) and "result_feedback" in raw_feedback:
        raw_feedback = raw_feedback.get("result_feedback")

    decision_now_ms, decision_clock_source = ctx.runner_owned_now_ms(node)
    lifecycle = resolve_active_goal_lifecycle(
        raw_active_intent,
        current_active_goal=raw_current_goal,
        result_feedback=raw_feedback,
        now_ms=decision_now_ms,
    )
    lifecycle_payload = lifecycle.to_dict()
    goal_record = lifecycle_payload.get("goal_record")
    active_goal = lifecycle_payload.get("current_active_goal")
    closed_goal = lifecycle_payload.get("closed_goal")
    route_outcome = str(lifecycle.outcome or "failure")
    if not lifecycle.ok:
        route_outcome = "failure"
    elif route_outcome == "failed":
        route_outcome = "goal_failed"
    ctx.data_outputs[ctx.current] = {
        "result": dict(lifecycle_payload),
        "lifecycle_result": dict(lifecycle_payload),
        "goal_record": dict(goal_record) if isinstance(goal_record, dict) else None,
        "current_active_goal": dict(active_goal) if isinstance(active_goal, dict) else None,
        "closed_goal": dict(closed_goal) if isinstance(closed_goal, dict) else None,
        "outcome": str(lifecycle.outcome),
        "route_outcome": route_outcome,
        "real_input": False,
        "decision_now_ms": decision_now_ms,
        "decision_clock_source": decision_clock_source,
    }
    outcome = route_outcome
    detail = str(lifecycle.detail or lifecycle.outcome)
    ctx.logs.append(
        f"[ACTIVE_GOAL] {ctx.current} outcome={lifecycle.outcome} route={route_outcome} "
        f"goal={(goal_record or {}).get('goal_id', '-') if isinstance(goal_record, dict) else '-'} "
        f"real_input=False {detail}".rstrip()
    )
    ctx.emit_runtime_event(
        "active_goal_transitioned",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=str(lifecycle.outcome),
        route_outcome=route_outcome,
        goal_record=dict(goal_record) if isinstance(goal_record, dict) else None,
        current_active_goal=dict(active_goal) if isinstance(active_goal, dict) else None,
        closed_goal=dict(closed_goal) if isinstance(closed_goal, dict) else None,
        decision_now_ms=decision_now_ms,
        decision_clock_source=decision_clock_source,
        real_input=False,
    )
    return _StepResult(outcome=outcome, detail=detail)
