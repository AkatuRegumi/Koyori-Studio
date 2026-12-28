"""Stage and intent accounting, default behavior handoff and return."""
from __future__ import annotations

import time
from copy import deepcopy
from typing import Any, Mapping

from automation_studio.action_effect_verification import (
    ORCHESTRATOR_EPISODE_SUMMARY_SCHEMA,
    advance_orchestrator_proof_chain_hash,
    compute_orchestrator_summary_integrity_hash,
    evaluate_orchestrator_episode_verdict,
)
from automation_studio.active_goal_dispatch import (
    GoalDispatchReceipt,
    goal_result_feedback_from_dispatch_receipt,
)
from automation_studio.active_goal_lifecycle import resolve_active_goal_lifecycle
from automation_studio.global_watcher_scheduler import GLOBAL_WATCHER_HANDOFF_ACTION
from automation_studio.minimap_grid_navigation import measure_corridor_displacement
from automation_studio.nodes.task_flow import WEIGHTED_ACTION_POOL_BINDING_PARAM
from automation_studio.strategy_candidate_episode import (
    build_strategy_dispatch_evidence_for_orchestrator_episode,
)
from automation_studio.strategy_memory import StrategyEpisodeCommitResult

from ._runner_state import _NodeOutcome, _RunnerContext, _StepResult, _Stop
from ._runner_values import _resolve_bound_value, _resource_value_for_binding
from ._runner_vision_ops import _run_global_watcher_scheduler_tick
from .models import RuntimeNode


def _build_orchestrator_stage_scene_state(ctx: _RunnerContext, decision_now_ms: int) -> dict[str, Any]:
    stage_id = str(ctx.state_machine.current_state or "")
    scope_id = str(ctx.state_machine.active_scope or "")
    phase_epoch = int(ctx.state_machine.transition_count)
    cycle_idx = int(ctx.stage_cycle_seq) + 1
    obs = ctx.latest_fresh_observation if isinstance(ctx.latest_fresh_observation, Mapping) else {}
    obs_meta = obs.get("metadata") if isinstance(obs.get("metadata"), Mapping) else {}
    obs_perc = obs.get("perception") if isinstance(obs.get("perception"), Mapping) else {}
    raw_manifest = (
        dict(obs_perc.get("frame_manifest"))
        if isinstance(obs_perc.get("frame_manifest"), Mapping)
        else dict(obs_meta.get("frame_manifest"))
        if isinstance(obs_meta.get("frame_manifest"), Mapping)
        else {}
    )
    frame_id = str(
        obs.get("frame_id")
        or raw_manifest.get("frame_id")
        or f"orchestrator_stage:{ctx.control.run_id}:{stage_id or 'default'}:{phase_epoch}:{cycle_idx}"
    )
    coordinate_space = str(
        obs.get("coordinate_space")
        or raw_manifest.get("coordinate_space")
        or "client_pixels"
    )
    frame_manifest = {
        **raw_manifest,
        "frame_id": frame_id,
        "materialization_id": str(
            raw_manifest.get("materialization_id")
            or f"stage_mat:{ctx.control.run_id}:{stage_id or 'default'}:{phase_epoch}:{cycle_idx}"
        ),
        "provider_id": str(raw_manifest.get("provider_id") or "orchestrator_stage_context"),
        "backend_id": str(raw_manifest.get("backend_id") or "runner_state_machine"),
        "coordinate_space": coordinate_space,
        "source_generation": max(1, int(raw_manifest.get("source_generation") or 1)),
        "backend_generation": max(1, int(raw_manifest.get("backend_generation") or 1)),
        "device_generation": max(1, int(raw_manifest.get("device_generation") or 1)),
        "window_generation": max(0, int(raw_manifest.get("window_generation", phase_epoch + 1) or 0)),
    }
    plan_scene_ctx = ctx.plan.settings.get("scene_context")
    scene_context: dict[str, Any] = (
        dict(plan_scene_ctx) if isinstance(plan_scene_ctx, Mapping) else {}
    )
    scene_context_vars = ctx.plan.settings.get("scene_context_vars")
    if isinstance(scene_context_vars, (list, tuple)):
        for raw_var_name in scene_context_vars:
            var_name = str(raw_var_name or "").strip()
            if not var_name or var_name not in ctx.variable_store:
                continue
            var_val = ctx.variable_store.get(var_name)
            if var_val is None or isinstance(var_val, bool):
                continue
            if isinstance(var_val, (str, int)):
                val_text = str(var_val).strip()
                if val_text:
                    scene_context[var_name] = val_text
    scene_context.setdefault("project_id", str(ctx.plan.project_name or ""))
    if stage_id:
        scene_context["phase_id"] = stage_id
        scene_context.setdefault("scene_id", stage_id)
        scene_context["stage_id"] = stage_id
    if scope_id:
        scene_context["monitor_scope"] = scope_id
    return {
        "schema_version": "scene_state_v0_1",
        "synthetic_orchestrator_context": True,
        "scene_id": str(scene_context.get("scene_id") or "orchestrator_stage"),
        "phase_id": stage_id,
        "scene_context": scene_context,
        "frame_id": frame_id,
        "coordinate_space": coordinate_space,
        "fresh": True,
        "observed_at_ms": int(decision_now_ms),
        "max_age_ms": 5000,
        "expires_at_ms": int(decision_now_ms) + 5000,
        "facts": {
            "orchestrator_stage_ready": True,
            "stage_id": stage_id,
            "phase_id": stage_id,
            "monitor_scope": scope_id,
            "stage_transition_count": phase_epoch,
        },
        "entities": [],
        "perception": {"frame_manifest": frame_manifest},
    }


def _active_goal_from_intent(
    ctx: _RunnerContext,
    intent_dict: Mapping[str, Any],
    base_goal: Any,
    *,
    decision_now_ms: int,
    ttl_ms: int = 1000,
) -> dict[str, Any] | None:
    lifecycle = resolve_active_goal_lifecycle(dict(intent_dict), now_ms=int(decision_now_ms))
    if not lifecycle.ok or lifecycle.current_active_goal is None:
        return None
    goal_dict = lifecycle.current_active_goal.to_dict()
    base_payload = (
        dict(base_goal.get("payload", {}) or {})
        if isinstance(base_goal, Mapping) and isinstance(base_goal.get("payload"), Mapping)
        else {}
    )
    merged_payload = {**base_payload, **dict(goal_dict.get("payload", {}) or {})}
    goal_dict["payload"] = merged_payload
    min_exp = int(decision_now_ms) + max(1000, int(ttl_ms or 1000))
    if int(goal_dict.get("expires_at_ms", 0) or 0) < min_exp:
        goal_dict["expires_at_ms"] = min_exp
    return goal_dict


def _record_settled_orchestrator_episode(ctx: _RunnerContext, ep: dict[str, Any]) -> None:
    ctx.orchestrator_episode_results.append(deepcopy(ep))
    verdict = str(ep.get("verdict", "UNKNOWN") or "UNKNOWN")
    if verdict not in {"VERIFIED", "REJECTED", "UNKNOWN"}:
        verdict = "UNKNOWN"
    ctx.orchestrator_episode_counters["total_episodes"] += 1
    if verdict == "VERIFIED":
        ctx.orchestrator_episode_counters["verified_count"] += 1
    elif verdict == "REJECTED":
        ctx.orchestrator_episode_counters["rejected_count"] += 1
    else:
        ctx.orchestrator_episode_counters["unknown_count"] += 1
    kind = str(ep.get("episode_kind", "") or "")
    if kind == "handoff":
        ctx.orchestrator_episode_counters["handoff_count"] += 1
    elif kind == "stage_cycle":
        ctx.orchestrator_episode_counters["stage_cycle_count"] += 1
    elif kind == "intent_cycle":
        ctx.orchestrator_episode_counters["intent_cycle_count"] += 1
    stage = str(ep.get("stage_id", "") or "")
    if stage:
        row = ctx.orchestrator_episode_counters["by_stage"].setdefault(
            stage, {"VERIFIED": 0, "REJECTED": 0, "UNKNOWN": 0}
        )
        row[verdict] += 1
    watcher = str(ep.get("watcher_id", "") or "")
    if watcher:
        row = ctx.orchestrator_episode_counters["by_watcher"].setdefault(
            watcher, {"VERIFIED": 0, "REJECTED": 0, "UNKNOWN": 0}
        )
        row[verdict] += 1
    strategy_id = str(ep.get("strategy_id", "") or "")
    strategy_row = None
    if strategy_id:
        strategy_row = ctx.orchestrator_episode_counters["by_strategy"].setdefault(
            strategy_id, {"VERIFIED": 0, "REJECTED": 0, "UNKNOWN": 0, "committed": 0}
        )
        strategy_row[verdict] += 1
    if ep.get("learnable_eligible") is True:
        ctx.orchestrator_episode_counters["learnable_eligible_count"] += 1
    if ep.get("aborted_inflight") is True:
        ctx.orchestrator_episode_counters["aborted_inflight_count"] += 1
    if ep.get("input_clean") is False:
        ctx.orchestrator_episode_counters["unclean_input_count"] += 1
    next_chain, proof_ok = advance_orchestrator_proof_chain_hash(
        str(ctx.orchestrator_episode_counters.get("causal_proof_chain_hash", "") or ""),
        run_id=str(ctx.control.run_id or ""),
        episode=ep,
    )
    ctx.orchestrator_episode_counters["causal_proof_chain_hash"] = next_chain
    if proof_ok:
        ctx.orchestrator_episode_counters["proof_backed_count"] += 1
    commit = ep.get("checkpoint_commit_receipt")
    if isinstance(commit, Mapping) and commit:
        if commit.get("idempotent") is True:
            ctx.orchestrator_episode_counters["idempotent_count"] += 1
        elif commit.get("committed") is True:
            ctx.orchestrator_episode_counters["committed_count"] += 1
            if strategy_row is not None:
                strategy_row["committed"] += 1
        elif commit.get("ok") is False:
            ctx.orchestrator_episode_counters["commit_failed_count"] += 1
            err_code = str(commit.get("error_code") or "UNKNOWN_COMMIT_ERROR")
            reasons = ctx.orchestrator_episode_counters["commit_failure_reasons"]
            reasons[err_code] = reasons.get(err_code, 0) + 1
        if "cas_duration_ms" in commit:
            dur = float(commit.get("cas_duration_ms", 0.0) or 0.0)
            ctx.orchestrator_cas_durations_ms.append(dur)
            ctx.orchestrator_episode_counters["cas_commit_count"] += 1
            ctx.orchestrator_episode_counters["cas_duration_sum_ms"] += dur
    ctx.emit_runtime_event(
        "orchestrator_episode_settled",
        node_id=str(ep.get("node_id", "") or ""),
        detail=str(ep.get("reason", "") or verdict),
        state=str(ctx.control.state),
        outcome=verdict.lower(),
        episode_id=str(ep.get("episode_id", "") or ""),
        episode_kind=kind,
        stage_id=stage,
        watcher_id=watcher,
        strategy_id=strategy_id,
        verdict=verdict,
        learnable_eligible=bool(ep.get("learnable_eligible", False)),
        committed=bool(isinstance(commit, Mapping) and commit.get("committed") is True),
        runner_owned=True,
    )


def _credit_controller_result_to_stage_cycle(ctx: _RunnerContext, ctrl_result: Any, now_mono: float) -> None:
    if ctx.active_stage_cycle is None or not isinstance(ctrl_result, dict):
        return
    if ctrl_result.get("skill_input_issued") is False:
        return
    receipts = ctrl_result.get("input_receipts")
    issued_count = 0
    if isinstance(receipts, list) and receipts:
        issued_count = sum(
            1
            for item in receipts
            if isinstance(item, dict)
            and str(item.get("phase", "")) in {"key_down", "mouse_down", "click", "press"}
            and not bool((item.get("input_result") or {}).get("dry_run", True))
            and bool(item.get("ok", False))
        )
        if issued_count == 0 and bool(ctrl_result.get("real_input", False)):
            issued_count = 1
    elif bool(ctrl_result.get("real_input", False)):
        issued_count = 1
    if issued_count > 0:
        ctx.active_stage_cycle["issued_input_count"] = int(ctx.active_stage_cycle.get("issued_input_count", 0)) + issued_count
        if float(ctx.active_stage_cycle.get("first_action_monotonic", 0.0) or 0.0) <= 0.0:
            ctx.active_stage_cycle["first_action_monotonic"] = float(
                ctx.active_stage_cycle.get("started_monotonic", now_mono) or now_mono
            )
        ctx.active_stage_cycle["last_action_monotonic"] = now_mono
        ctx.active_stage_cycle["last_action_completed_monotonic"] = max(
            float(ctx.active_stage_cycle.get("last_action_completed_monotonic", 0.0) or 0.0),
            now_mono,
        )
        if bool(ctrl_result.get("real_input", False)):
            ctx.active_stage_cycle["real_input"] = True


def _build_orchestrator_episode_summary(ctx: _RunnerContext) -> dict[str, Any]:
    c = ctx.orchestrator_episode_counters
    cas_count = int(c["cas_commit_count"])
    ordered = sorted(float(v) for v in ctx.orchestrator_cas_durations_ms)
    p95 = (
        float(ordered[min(len(ordered) - 1, max(0, int(round(0.95 * len(ordered) - 1))))])
        if ordered
        else 0.0
    )
    summary = {
        "schema": ORCHESTRATOR_EPISODE_SUMMARY_SCHEMA,
        "run_id": str(ctx.control.run_id or ""),
        "total_episodes": int(c["total_episodes"]),
        "retained_count": len(ctx.orchestrator_episode_results),
        "omitted_count": int(ctx.orchestrator_episode_results.retention()["omitted"]),
        "verified_count": int(c["verified_count"]),
        "rejected_count": int(c["rejected_count"]),
        "unknown_count": int(c["unknown_count"]),
        "handoff_count": int(c["handoff_count"]),
        "stage_cycle_count": int(c["stage_cycle_count"]),
        "intent_cycle_count": int(c["intent_cycle_count"]),
        "learnable_eligible_count": int(c["learnable_eligible_count"]),
        "committed_count": int(c["committed_count"]),
        "idempotent_count": int(c["idempotent_count"]),
        "commit_failed_count": int(c["commit_failed_count"]),
        "commit_failure_reasons": dict(c["commit_failure_reasons"]),
        "aborted_inflight_count": int(c["aborted_inflight_count"]),
        "unclean_input_count": int(c["unclean_input_count"]),
        "proof_backed_count": int(c["proof_backed_count"]),
        "causal_proof_chain_hash": str(c["causal_proof_chain_hash"] or ""),
        "cas_commit_count": cas_count,
        "cas_duration_avg_ms": round(float(c["cas_duration_sum_ms"]) / cas_count, 3) if cas_count else 0.0,
        "cas_duration_p95_ms": round(p95, 3),
        "by_verdict": {
            "VERIFIED": int(c["verified_count"]),
            "REJECTED": int(c["rejected_count"]),
            "UNKNOWN": int(c["unknown_count"]),
        },
        "by_kind": {
            "handoff": int(c["handoff_count"]),
            "stage_cycle": int(c["stage_cycle_count"]),
            "intent_cycle": int(c["intent_cycle_count"]),
        },
        "by_stage": deepcopy(c["by_stage"]),
        "by_watcher": deepcopy(c["by_watcher"]),
        "by_strategy": deepcopy(c["by_strategy"]),
    }
    summary["summary_integrity_hash"] = compute_orchestrator_summary_integrity_hash(summary)
    return summary


def _settle_active_intent_cycle(
    ctx: _RunnerContext,
    after_observation: Mapping[str, Any] | None,
    *,
    now_mono: float,
    interrupted: bool = False,
    terminal_reason: str = "",
    aborted_inflight: bool | None = None,
    force_input_unclean: bool = False,
) -> dict[str, Any] | None:
    open_ic = ctx.active_intent_cycle
    ctx.active_intent_cycle = None
    if open_ic is None:
        return None
    issued_count = int(open_ic.get("issued_input_count", 0) or 0)
    if issued_count <= 0:
        return None
    effective_input_clean = False if force_input_unclean else bool(open_ic.get("input_clean", True))
    eval_ic = evaluate_orchestrator_episode_verdict(
        run_id=str(ctx.control.run_id or ""),
        action_id=str(open_ic.get("action_id", "") or open_ic.get("episode_id", "")),
        postcondition=open_ic.get("postcondition"),
        before_observation=open_ic.get("before_observation"),
        after_observation=after_observation,
        action_started_monotonic=float(open_ic.get("first_action_monotonic", 0.0) or 0.0),
        action_completed_monotonic=float(open_ic.get("last_action_completed_monotonic", 0.0) or 0.0),
        now_monotonic=float(now_mono),
        issued_action_count=issued_count,
        input_clean=effective_input_clean,
        interrupted=bool(interrupted),
    )
    settled = {
        "schema": "orchestrator_episode_receipt_v0_1",
        "episode_id": str(open_ic["episode_id"]),
        "episode_kind": "intent_cycle",
        "run_id": str(ctx.control.run_id or ""),
        "node_id": str(open_ic.get("node_id", "") or ""),
        "stage_id": "",
        "watcher_id": "",
        "intent_id": str(open_ic.get("intent_id", "") or ""),
        "intent_kind": str(open_ic.get("intent_kind", "") or ""),
        "strategy_id": str(open_ic.get("strategy_id", "") or ""),
        "binding_id": str(open_ic.get("binding_id", "") or ""),
        "started_at_ms": int(open_ic.get("started_at_ms", 0) or 0),
        "finished_at_ms": int(float(now_mono) * 1000.0),
        "duration_ms": max(0, int((float(now_mono) - float(open_ic.get("started_monotonic", now_mono))) * 1000)),
        "issued_action_count": issued_count,
        "real_input": bool(open_ic.get("real_input", False)),
        "input_clean": bool(eval_ic["input_clean"]),
        "verdict": str(eval_ic["verdict"]),
        "reason": str(terminal_reason or eval_ic["reason"]),
        "business_category": str(eval_ic["business_category"]),
        "causal_verification": eval_ic["causal_verification"],
        "learnable_eligible": bool(eval_ic["verdict"] in {"VERIFIED", "REJECTED"}),
        "aborted_inflight": bool(interrupted if aborted_inflight is None else aborted_inflight),
    }
    _record_settled_orchestrator_episode(ctx, settled)
    return settled


def _clear_or_settle_intent_cycle(ctx: _RunnerContext, now_mono: float) -> None:
    if ctx.active_intent_cycle is None:
        return
    if int(ctx.active_intent_cycle.get("issued_input_count", 0) or 0) > 0:
        _settle_active_intent_cycle(ctx,
            None,
            now_mono=float(now_mono),
            interrupted=bool(ctx.control.snapshot().get("stop_requested") or ctx.control.snapshot().get("cancel_requested")),
        )
    else:
        ctx.active_intent_cycle = None


def _maybe_checkpoint_commit_orchestrator_episode(
    ctx: _RunnerContext,
    ep: dict[str, Any],
    *,
    active_intent: Mapping[str, Any] | None,
    optimization_policy: Mapping[str, Any] | None,
    checkpoint_commit_enabled: bool,
    node_id: str,
    invocation_id: str = "",
) -> dict[str, Any] | None:
    verdict = str(ep.get("verdict", "UNKNOWN") or "UNKNOWN")
    intent_dict = dict(active_intent) if isinstance(active_intent, Mapping) else {}
    has_approved_intent = bool(
        intent_dict.get("strategy_id")
        and intent_dict.get("memory_scope_id")
        and intent_dict.get("strategy_set_revision")
    )
    if verdict not in {"VERIFIED", "REJECTED"}:
        ep["learnable_eligible"] = False
        ep["strategy_attribution_status"] = "VERDICT_NOT_LEARNABLE"
        return None
    if not has_approved_intent:
        ep["learnable_eligible"] = False
        ep["strategy_attribution_status"] = "UNBOUND_BUSINESS_RECEIPT_ONLY"
        return None
    if intent_dict.get("partition_complete") is False:
        ep["learnable_eligible"] = False
        ep["strategy_attribution_status"] = "CONTEXT_PARTITION_IDENTITY_MISSING"
        return None
    dispatch_evidence = build_strategy_dispatch_evidence_for_orchestrator_episode(
        ep, active_intent=intent_dict
    )
    ep["strategy_dispatch_evidence"] = dispatch_evidence
    ep["learnable_eligible"] = bool(dispatch_evidence.get("dispatch_ok") is True)
    ep["strategy_id"] = str(intent_dict.get("strategy_id", "") or "")
    ep["memory_scope_id"] = str(intent_dict.get("memory_scope_id", "") or "")
    ep["strategy_set_revision"] = str(intent_dict.get("strategy_set_revision", "") or "")
    ep["strategy_attribution_status"] = "ATTRIBUTED_APPROVED_STRATEGY"
    if not checkpoint_commit_enabled or ctx.strategy_episode_checkpoint_committer is None:
        return dispatch_evidence
    ctrl_snap = ctx.control.snapshot()
    is_interrupted = bool(ctrl_snap.get("cancel_requested") or ctrl_snap.get("stop_requested"))
    try:
        committed = ctx.strategy_episode_checkpoint_committer(
            deepcopy(intent_dict),
            deepcopy(dispatch_evidence),
            deepcopy(dict(optimization_policy)) if isinstance(optimization_policy, Mapping) else {},
            str(ctx.control.run_id or ""),
            str(invocation_id or ""),
            str(node_id or ""),
            f"orchestrator_{ep.get('episode_kind', 'episode')}",
            str(ep.get("episode_id", "") or ""),
            verdict,
            is_interrupted,
            int(ep.get("net_duration_ms", ep.get("duration_ms", 0)) or 0),
        )
    except Exception as exc:
        committed = StrategyEpisodeCommitResult(
            False,
            error_code="STRATEGY_CHECKPOINT_COMMITTER_EXCEPTION",
            detail=f"{type(exc).__name__}: {exc}",
        )
    if isinstance(committed, StrategyEpisodeCommitResult):
        payload = committed.to_dict()
        ep_receipt = dict(payload.get("episode_receipt", {}) or {})
        cm_receipt = dict(payload.get("commit_receipt", {}) or {})
        if not cm_receipt and not committed.ok:
            cm_receipt = {
                "ok": False,
                "committed": False,
                "checkpoint_commit": True,
                "episode_id": str(ep.get("episode_id", "") or ""),
                "error_code": committed.error_code or "STRATEGY_CHECKPOINT_COMMIT_FAILED",
                "detail": committed.detail,
            }
        ep["checkpoint_commit_receipt"] = cm_receipt
        if ep_receipt:
            ctx.strategy_episode_receipts.append(deepcopy(ep_receipt))
            if ctx.history_limit is not None and len(ctx.strategy_episode_receipts) > ctx.history_limit:
                del ctx.strategy_episode_receipts[: len(ctx.strategy_episode_receipts) - ctx.history_limit]
        if cm_receipt:
            ctx.strategy_memory_commit_receipts.append(deepcopy(cm_receipt))
            if ctx.history_limit is not None and len(ctx.strategy_memory_commit_receipts) > ctx.history_limit:
                del ctx.strategy_memory_commit_receipts[: len(ctx.strategy_memory_commit_receipts) - ctx.history_limit]
    return dispatch_evidence


def _settle_stage_cycle(
    ctx: _RunnerContext,
    node: RuntimeNode, stage_cycle_obj: dict[str, Any], *,
    stage_before_obs: Mapping[str, Any] | None, stage_after_obs: Mapping[str, Any] | None,
    stage_goal_predicate: Mapping[str, Any], stage_cycle_resolution: str,
    watcher_id: str, stage_outcome_cls: str, stage_checkpoint_commit: bool,
    finished_at: float, action_completed_at: float, allow_continuous_after: bool,
    settlement_field: str, window_blocked_reason: str = "",
) -> dict[str, Any]:
    ctrl_snap_stage = ctx.control.snapshot()
    stage_interrupted = bool(
        ctrl_snap_stage.get("cancel_requested") or ctrl_snap_stage.get("stop_requested")
    )
    stage_eval = evaluate_orchestrator_episode_verdict(
        run_id=str(ctx.control.run_id or ""),
        action_id=str(stage_cycle_obj["primary_dispatch_id"]),
        postcondition=stage_goal_predicate,
        before_observation=stage_before_obs,
        after_observation=stage_after_obs,
        action_started_monotonic=float(stage_cycle_obj["first_action_monotonic"]),
        action_completed_monotonic=action_completed_at,
        now_monotonic=finished_at,
        issued_action_count=int(stage_cycle_obj["issued_input_count"]),
        input_clean=True,
        interrupted=stage_interrupted,
        outcome_classification=stage_outcome_cls,
        window_blocked_reason=window_blocked_reason,
        allow_after_during_continuous_action=allow_continuous_after,
    )
    total_stage_ms = max(0, int((finished_at - float(stage_cycle_obj["started_monotonic"])) * 1000))
    net_stage_ms = max(0, total_stage_ms - int(stage_cycle_obj["suspended_duration_ms"]))
    settled_stage_receipt = {
        "schema": "orchestrator_episode_receipt_v0_1",
        "episode_id": stage_cycle_obj["episode_id"],
        "episode_kind": "stage_cycle",
        "run_id": str(ctx.control.run_id or ""),
        "node_id": stage_cycle_obj["capability_node_id"],
        settlement_field: str(node.id),
        "stage_id": stage_cycle_obj["stage_id"],
        "phase_identity": list(stage_cycle_obj["phase_identity"]),
        "watcher_id": watcher_id,
        "stage_cycle_resolution": stage_cycle_resolution,
        "dispatch_id": stage_cycle_obj["primary_dispatch_id"],
        "dispatch_receipt_id": f"receipt:{stage_cycle_obj['primary_dispatch_id']}:stage_cycle",
        "goal_id": stage_cycle_obj["goal_id"],
        "intent_id": stage_cycle_obj["intent_id"],
        "binding_id": stage_cycle_obj["binding_id"],
        "executor_ref": stage_cycle_obj["executor_ref"],
        "strategy_id": str(stage_cycle_obj.get("strategy_id", "") or ""),
        "candidate_id": str(stage_cycle_obj.get("candidate_id", "") or ""),
        "strategy_snapshot_revision": stage_cycle_obj.get("strategy_snapshot_revision"),
        "applied_controller_params": deepcopy(
            stage_cycle_obj.get("applied_controller_params", {})
        ),
        "applied_action_pool_params": deepcopy(
            stage_cycle_obj.get("applied_action_pool_params", {})
        ),
        "segment_dispatch_count": int(stage_cycle_obj["segment_dispatch_count"]),
        "continuous_reentry_count": int(stage_cycle_obj["continuous_reentry_count"]),
        "suspended_handoff_count": len(stage_cycle_obj["suspended_by_handoffs"]),
        "suspended_duration_ms": int(stage_cycle_obj["suspended_duration_ms"]),
        "started_at_ms": stage_cycle_obj["started_at_ms"],
        "finished_at_ms": int(finished_at * 1000),
        "duration_ms": total_stage_ms,
        "net_duration_ms": net_stage_ms,
        "issued_action_count": int(stage_cycle_obj["issued_input_count"]),
        "real_input": bool(stage_cycle_obj["real_input"]),
        "input_clean": True,
        "before_frame_id": stage_eval["before_frame_id"],
        "after_frame_id": stage_eval["after_frame_id"],
        "verdict": stage_eval["verdict"],
        "reason": stage_eval["reason"],
        "business_category": stage_eval["business_category"],
        "causal_verification": stage_eval["causal_verification"],
        "learnable_eligible": False,
        "aborted_inflight": False,
    }
    if stage_cycle_obj.get("corridor_hold"):
        settled_stage_receipt["corridor_hold"] = deepcopy(stage_cycle_obj["corridor_hold"])
    if stage_eval["verdict"] == "VERIFIED" and stage_cycle_obj.get("corridor_stall"):
        settled_stage_receipt["corridor_stall"] = deepcopy(stage_cycle_obj["corridor_stall"])
    if (
        stage_eval["verdict"] == "VERIFIED"
        and stage_before_obs and stage_after_obs
        and node.input_bindings.get("corridor_approach") is not None
    ):
        corridor_approach = _resolve_bound_value(
            node, "corridor_approach", ctx.data_outputs, ctx.recognition_results, ctx.input_results
        )
        if isinstance(corridor_approach, Mapping):
            sample = measure_corridor_displacement(stage_before_obs, corridor_approach, stage_after_obs)
            if sample is not None:
                settled_stage_receipt["corridor_displacement"] = sample
    stage_intent = (
        _resolve_bound_value(node, "active_intent", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
        if node.input_bindings.get("active_intent") is not None
        else stage_cycle_obj.get("selected_active_intent")
    )
    if node.input_bindings.get("optimization_policy") is not None:
        stage_policy, _ = _resource_value_for_binding(ctx.plan, node, "optimization_policy")
    else:
        stage_policy = stage_cycle_obj.get("optimization_policy")
    _maybe_checkpoint_commit_orchestrator_episode(ctx,
        settled_stage_receipt,
        active_intent=stage_intent if isinstance(stage_intent, Mapping) else None,
        optimization_policy=stage_policy if isinstance(stage_policy, Mapping) else None,
        checkpoint_commit_enabled=stage_checkpoint_commit,
        node_id=str(node.id),
        invocation_id=ctx.capability_invocation_lifecycle.active_invocation_id_for(node),
    )
    _record_settled_orchestrator_episode(ctx, settled_stage_receipt)
    return settled_stage_receipt


def default_behavior_handoff(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    controlled_route_next_node_override = None
    watcher_mode = node.params.get("trigger_mode") == "watcher"
    binding = node.input_bindings["default_dispatch"]
    trigger = ctx.selected_handoff
    ctx.selected_handoff = None
    if watcher_mode and trigger is None:
        scope = ctx.state_machine.admitted_monitor_scope()
        targets = frozenset(
            watcher.target_node for watcher in ctx.plan.watchers
            if watcher.enabled and watcher.action == GLOBAL_WATCHER_HANDOFF_ACTION
            and watcher.target_node in ctx.default_handoff_nodes[binding.source_node]
            and watcher.scope in {"global", scope}
        )
        while ctx.global_watcher_scheduler.active and targets and ctx.inflight_task_supervisor.has_active_task:
            interrupted = ctx.control_interrupt_result(ctx.current, "watcher_handoff_wait")
            if interrupted is not None:
                return interrupted
            if ctx.inflight_task_supervisor.observed_progress("weighted_action_pool_cycle_started"):
                trigger = _run_global_watcher_scheduler_tick(ctx, "handoff_boundary", targets)
                if trigger is not None:
                    break
            if ctx.inflight_task_supervisor.peek_terminal() is not None:
                break
            if ctx.inflight_task_supervisor.observed_progress("timed_directional_hold_started"):
                trigger = _run_global_watcher_scheduler_tick(ctx, "handoff_boundary", targets)
                if trigger is not None:
                    break
            ctx.control.sleep(0.05, node_id=ctx.current, detail="watcher_handoff_wait")
    if watcher_mode and trigger is not None and trigger.target_node != ctx.current:
        ctx.selected_handoff = trigger
        controlled_route_next_node_override = trigger.target_node
        outcome, detail = "selected", "WATCHER_HANDOFF_GATE_SELECTED"
    elif watcher_mode and trigger is None:
        if ctx.inflight_task_supervisor.peek_terminal() is not None:
            interrupted = ctx.control_interrupt_result(ctx.current, "after_default_terminal")
            if interrupted is not None:
                return interrupted
            dispatched_task = ctx.data_outputs.get(binding.source_node, {}).get("inflight_task")
            active = ctx.inflight_task_supervisor.active_identity()
            if active is None or dispatched_task != active.to_dict():
                return _Stop(False, "DEFAULT_HANDOFF_ACTIVE_DISPATCH_REQUIRED")
            terminal_result, consume_detail = ctx.inflight_task_supervisor.consume_terminal(active)
            if terminal_result is None:
                return _Stop(False, f"DEFAULT_HANDOFF_TERMINAL_CONSUME_FAILED:{consume_detail}",
                )

            bridged_record = terminal_result.to_dict()
            ctx.record_controller_task_result(active.task_id, bridged_record)
            _credit_controller_result_to_stage_cycle(ctx,
                terminal_result.controller_result,
                time.monotonic(),
            )
            terminal_input_clean = bool(
                (terminal_result.controller_result or {}).get(
                    "input_clean",
                    (terminal_result.diagnostics or {}).get("input_clean", False),
                )
            )
            needs_reposition = (
                terminal_result.outcome == "reposition_required"
                and bool(ctx.nodes[binding.source_node].params.get(WEIGHTED_ACTION_POOL_BINDING_PARAM))
            )
            terminal_status = (
                "SUCCEEDED"
                if terminal_result.ok and terminal_result.outcome == "success"
                else "REJECTED"
                if needs_reposition
                else "TIMEOUT"
                if terminal_result.outcome == "timeout"
                else "CANCELLED"
                if terminal_result.outcome == "cancelled"
                else "FAILED"
            )
            terminal_dispatch_receipt = GoalDispatchReceipt(
                receipt_id=f"receipt:{active.dispatch_id}:inflight_terminal",
                dispatch_id=active.dispatch_id,
                goal_id=active.goal_id,
                intent_id=active.intent_id,
                binding_id=active.binding_id,
                executor_ref=active.executor_ref,
                status=terminal_status,
                detail=str(terminal_result.detail or terminal_result.outcome),
                real_input=bool((terminal_result.controller_result or {}).get("real_input", False)),
                controller_started=True,
                payload={
                    "input_clean": terminal_input_clean,
                    "runner_managed_inflight": True,
                    "controller_task_result": dict(bridged_record),
                },
            )
            receipt_dict = terminal_dispatch_receipt.to_dict()
            feedback_dict = goal_result_feedback_from_dispatch_receipt(terminal_dispatch_receipt)
            if terminal_dispatch_receipt.receipt_id not in ctx.bounded_dispatch_receipt_ids:
                ctx.bounded_dispatch_receipt_ids.add(terminal_dispatch_receipt.receipt_id)
                counts = ctx.skill_dispatch_receipt_counts.setdefault(terminal_dispatch_receipt.executor_ref, {})
                counts[terminal_dispatch_receipt.status] = counts.get(terminal_dispatch_receipt.status, 0) + 1
            if isinstance(feedback_dict, dict) and (fb_status := feedback_dict.get("status")):
                ctx.goal_feedback_counts[fb_status] = ctx.goal_feedback_counts.get(fb_status, 0) + 1
            source_dispatch = ctx.goal_dispatch_results.get(binding.source_node)
            if isinstance(source_dispatch, dict):
                source_dispatch["dispatch_receipt"] = receipt_dict
                source_dispatch["goal_result_feedback"] = feedback_dict
            ctx.emit_runtime_event(
                "controller_task_finished",
                node_id=active.task_id,
                parent_node_id=binding.source_node,
                detail=str(terminal_result.detail or terminal_result.outcome),
                state=str(ctx.control.state),
                outcome=str(terminal_result.outcome),
                controller_kind=str((terminal_result.controller_result or {}).get("controller_kind", "") or ""),
                controller_task_result=dict(bridged_record),
                dispatch_id=active.dispatch_id,
                task_identity=active.to_dict(),
                runner_owned=True,
                bridged_from_active_goal=True,
                runner_managed_inflight=True,
            )
            ctx.emit_runtime_event(
                "inflight_task_terminal_collected",
                node_id=active.task_id,
                parent_node_id=binding.source_node,
                detail=consume_detail,
                state=str(ctx.control.state),
                outcome=str(terminal_result.outcome),
                task_identity=active.to_dict(),
                controller_task_result=dict(bridged_record),
                runner_owned=True,
            )
            interrupted = ctx.control_interrupt_result(ctx.current, "default_terminal_consumed")
            if interrupted is not None:
                return interrupted
            if terminal_result.outcome == "timeout":
                return _Stop(False, str(terminal_result.detail or "TIMED_DIRECTIONAL_ACTION_TIMEOUT"),
                    terminal_outcome="timeout",
                )

            if terminal_result.outcome == "cancelled":
                return _Stop(False, str(terminal_result.detail or "DEFAULT_BEHAVIOR_CANCELLED"),
                )

            if not terminal_result.ok or (terminal_result.outcome != "success" and not needs_reposition):
                return _Stop(False, f"DEFAULT_BEHAVIOR_TERMINAL_FAILED:{terminal_result.detail or terminal_result.outcome}",
                )

            if not terminal_input_clean:
                return _Stop(False, "DEFAULT_BEHAVIOR_TERMINAL_INPUT_NOT_CLEAN"
                )

            _credit_controller_result_to_stage_cycle(ctx,
                terminal_result.controller_result
                if isinstance(terminal_result.controller_result, dict)
                else None,
                time.monotonic(),
            )
            source_node = ctx.nodes[binding.source_node]
            default_mode = str(source_node.params.get("default_execution_mode", "once") or "once")
            corridor_watch = (ctx.active_stage_cycle or {}).get("corridor_watch") or {}
            completing_corridor_hold = bool(corridor_watch.get("near_only"))
            if needs_reposition:
                if not ctx.conditional_handoff_release("weighted_action_pool_reposition"):
                    return _Stop(False, "DEFAULT_BEHAVIOR_CYCLE_RELEASE_UNCONFIRMED")
                engagement = terminal_result.controller_result["spatial"]["engagement_envelopes"][0]
                ctx.data_outputs[ctx.current] = {
                    "engagement": engagement,
                    "handoff": {
                        "default_node": binding.source_node,
                        "phase_identity": active.phase_identity,
                        "terminal_task_result": bridged_record,
                        "release_confirmed": True,
                    },
                }
                ctx.emit_runtime_event("default_handoff_release", node_id=ctx.current,
                    detail="WEIGHTED_ACTION_POOL_REPOSITION_REQUIRED", outcome="reposition_required",
                    handoff=ctx.data_outputs[ctx.current]["handoff"])
                outcome, detail = "reposition_required", terminal_result.detail
            elif default_mode == "continuous" or completing_corridor_hold:
                interrupted = ctx.control_interrupt_result(ctx.current, "before_default_continuous_reentry")
                if interrupted is not None:
                    return interrupted
                if not ctx.conditional_handoff_release("default_behavior_cycle_complete"):
                    return _Stop(False, "DEFAULT_BEHAVIOR_CYCLE_RELEASE_UNCONFIRMED"
                    )

                if completing_corridor_hold:
                    observation = ctx.active_stage_cycle.get("corridor_last_observation") or {}
                    source_observation = ctx.active_stage_cycle.get("before_observation") or {}
                    origin_relative = source_observation.get("minimap_route", {}).get("corridor_relative_position_px")
                    current_relative = observation.get("relative_position_px")
                    inputs = (terminal_result.controller_result or {}).get("input_receipts", [])
                    down_at, up_at = (
                        next((float(row.get("dispatch_returned_monotonic", 0) or 0)
                              for row in inputs if row.get("phase") == phase and row.get("ok") is True), 0.0)
                        for phase in ("key_down", "key_up")
                    )
                    observed_at = observation.get("captured_at_monotonic") or 0
                    if (
                        observation.get("current_cell") == corridor_watch["origin"]
                        and observation.get("layout_id") == corridor_watch["layout_id"]
                        and (terminal_result.controller_result or {}).get("real_input") is True
                        and origin_relative and current_relative
                        and 0 < down_at < up_at
                        and down_at + 0.7 * (up_at - down_at) <= observed_at <= up_at
                    ):
                        axis = "xy".index(corridor_watch["axis"])
                        traveled = abs(current_relative[axis] - origin_relative[axis])
                        if traveled < 24:
                            ctx.active_stage_cycle["corridor_stall"] = {
                                "before_frame_id": source_observation["frame_id"],
                                "after_frame_id": observation["frame_id"],
                                "displacement_px": traveled,
                            }
                phase = (ctx.state_machine.current_state, ctx.state_machine.active_scope, ctx.state_machine.transition_count)
                if active.phase_identity != phase:
                    outcome, detail = "skipped", "DEFAULT_BEHAVIOR_PHASE_CHANGED"
                else:
                    blocked = ctx.default_reentry_block_reason(source_node.params["output_transport_id"])
                    if blocked:
                        return _Stop(False, blocked)
                    exhaustion_gate_id = ""
                    exhaustion_gate_node = None
                    for g_id in ctx.default_handoff_nodes.get(binding.source_node, ()):
                        g_node = ctx.nodes.get(g_id)
                        if (
                            g_node is not None
                            and str(g_node.params.get("stage_cycle_resolution", "none") or "none") == "goal_reached"
                            and isinstance(g_node.params.get("stage_goal_predicate"), dict)
                            and bool(g_node.params["stage_goal_predicate"].get("settle_on_segment_exhaustion", False))
                        ):
                            exhaustion_gate_id = g_id
                            exhaustion_gate_node = g_node
                            break
                    exhausted_settled = False
                    if ctx.active_stage_cycle is not None and exhaustion_gate_node is not None:
                        exh_pred = dict(exhaustion_gate_node.params.get("stage_goal_predicate") or {})
                        max_segments = max(1, int(exh_pred.get("max_segments_per_cycle", 1) or 1))
                        if int(ctx.active_stage_cycle.get("segment_dispatch_count", 0)) >= max_segments:
                            now_exh = time.monotonic()
                            stage_cycle_obj = ctx.active_stage_cycle
                            ctx.active_stage_cycle = None
                            exh_wids = [
                                str(w.id)
                                for w in ctx.plan.watchers
                                if w.enabled
                                and w.action == GLOBAL_WATCHER_HANDOFF_ACTION
                                and w.target_node == exhaustion_gate_id
                            ]
                            exh_wid = exh_wids[0] if exh_wids else ""
                            exh_before_obs = (
                                stage_cycle_obj["before_observations_by_watcher"].get(exh_wid)
                                if exh_wid
                                else None
                            ) or stage_cycle_obj.get("before_observation")
                            exh_latest_obs = (
                                (stage_cycle_obj.get("latest_observations_by_watcher") or {}).get(exh_wid)
                                if exh_wid
                                else None
                            )
                            exh_after_obs = (
                                {
                                    **deepcopy(dict(exh_latest_obs)),
                                    "timed_out": True,
                                    "observation_window_completed": True,
                                }
                                if isinstance(exh_latest_obs, Mapping)
                                else None
                            )
                            ctrl_snap_exh = ctx.control.snapshot()
                            exh_interrupted = bool(
                                ctrl_snap_exh.get("cancel_requested") or ctrl_snap_exh.get("stop_requested")
                            )
                            exh_eval = evaluate_orchestrator_episode_verdict(
                                run_id=str(ctx.control.run_id or ""),
                                action_id=str(stage_cycle_obj["primary_dispatch_id"]),
                                postcondition=exh_pred,
                                before_observation=exh_before_obs,
                                after_observation=exh_after_obs,
                                action_started_monotonic=float(stage_cycle_obj["first_action_monotonic"]),
                                action_completed_monotonic=now_exh,
                                now_monotonic=now_exh,
                                issued_action_count=int(stage_cycle_obj["issued_input_count"]),
                                input_clean=True,
                                interrupted=exh_interrupted,
                                outcome_classification="evaluate",
                                allow_after_during_continuous_action=True,
                            )
                            total_exh_ms = max(
                                0, int((now_exh - float(stage_cycle_obj["started_monotonic"])) * 1000)
                            )
                            net_exh_ms = max(
                                0, total_exh_ms - int(stage_cycle_obj["suspended_duration_ms"])
                            )
                            exh_receipt = {
                                "schema": "orchestrator_episode_receipt_v0_1",
                                "episode_id": stage_cycle_obj["episode_id"],
                                "episode_kind": "stage_cycle",
                                "run_id": str(ctx.control.run_id or ""),
                                "node_id": stage_cycle_obj["capability_node_id"],
                                "settled_by_handoff_node": exhaustion_gate_id,
                                "stage_id": stage_cycle_obj["stage_id"],
                                "phase_identity": list(stage_cycle_obj["phase_identity"]),
                                "watcher_id": exh_wid,
                                "stage_cycle_resolution": "segment_exhausted",
                                "dispatch_id": stage_cycle_obj["primary_dispatch_id"],
                                "dispatch_receipt_id": f"receipt:{stage_cycle_obj['primary_dispatch_id']}:stage_cycle",
                                "goal_id": stage_cycle_obj["goal_id"],
                                "intent_id": stage_cycle_obj["intent_id"],
                                "binding_id": stage_cycle_obj["binding_id"],
                                "executor_ref": stage_cycle_obj["executor_ref"],
                                "strategy_id": str(stage_cycle_obj.get("strategy_id", "") or ""),
                                "candidate_id": str(stage_cycle_obj.get("candidate_id", "") or ""),
                                "strategy_snapshot_revision": stage_cycle_obj.get(
                                    "strategy_snapshot_revision"
                                ),
                                "applied_controller_params": deepcopy(
                                    stage_cycle_obj.get("applied_controller_params", {})
                                ),
                                "segment_dispatch_count": int(stage_cycle_obj["segment_dispatch_count"]),
                                "continuous_reentry_count": int(
                                    stage_cycle_obj["continuous_reentry_count"]
                                ),
                                "suspended_handoff_count": len(stage_cycle_obj["suspended_by_handoffs"]),
                                "suspended_duration_ms": int(stage_cycle_obj["suspended_duration_ms"]),
                                "started_at_ms": stage_cycle_obj["started_at_ms"],
                                "finished_at_ms": int(now_exh * 1000),
                                "duration_ms": total_exh_ms,
                                "net_duration_ms": net_exh_ms,
                                "issued_action_count": int(stage_cycle_obj["issued_input_count"]),
                                "real_input": bool(stage_cycle_obj["real_input"]),
                                "input_clean": True,
                                "before_frame_id": exh_eval["before_frame_id"],
                                "after_frame_id": exh_eval["after_frame_id"],
                                "verdict": exh_eval["verdict"],
                                "reason": exh_eval["reason"],
                                "business_category": exh_eval["business_category"],
                                "causal_verification": exh_eval["causal_verification"],
                                "learnable_eligible": False,
                                "aborted_inflight": False,
                            }
                            exh_intent = (
                                _resolve_bound_value(
                                    exhaustion_gate_node,
                                    "active_intent",
                                    ctx.data_outputs,
                                    ctx.recognition_results,
                                    ctx.input_results,
                                )
                                if exhaustion_gate_node.input_bindings.get("active_intent") is not None
                                else stage_cycle_obj.get("selected_active_intent")
                            )
                            if exhaustion_gate_node.input_bindings.get("optimization_policy") is not None:
                                exh_policy, _ = _resource_value_for_binding(
                                    ctx.plan, exhaustion_gate_node, "optimization_policy"
                                )
                            else:
                                exh_policy = stage_cycle_obj.get("optimization_policy")
                            _maybe_checkpoint_commit_orchestrator_episode(ctx,
                                exh_receipt,
                                active_intent=exh_intent if isinstance(exh_intent, Mapping) else None,
                                optimization_policy=(
                                    exh_policy if isinstance(exh_policy, Mapping) else None
                                ),
                                checkpoint_commit_enabled=bool(
                                    exhaustion_gate_node.params.get("stage_checkpoint_commit", False)
                                ),
                                node_id=exhaustion_gate_id,
                                invocation_id=ctx.capability_invocation_lifecycle.active_invocation_id_for(
                                    exhaustion_gate_node
                                ),
                            )
                            _record_settled_orchestrator_episode(ctx, exh_receipt)
                            exhausted_settled = True
                    controlled_route_next_node_override = binding.source_node
                    outcome, detail = "reenter", "DEFAULT_BEHAVIOR_CONTINUOUS_REENTRY"
                    if ctx.active_stage_cycle is not None and not exhausted_settled:
                        if completing_corridor_hold:
                            corridor_watch["near_only"] = False
                        ctx.active_stage_cycle["continuous_reentry_count"] += 1
                        ctx.active_stage_cycle["last_action_completed_monotonic"] = time.monotonic()
                    ctx.emit_runtime_event(
                        "default_behavior_cycle_reentry",
                        node_id=ctx.current,
                        detail=detail,
                        outcome=outcome,
                        default_node=binding.source_node,
                        task_identity=active.to_dict(),
                        input_release_confirmed=True,
                        stage_cycle_exhausted_settled=exhausted_settled,
                    )
            else:
                outcome, detail = "skipped", "DEFAULT_BEHAVIOR_COMPLETED_ONCE"
        else:
            outcome, detail = "skipped", "WATCHER_HANDOFF_NO_ACTIVE_EVENT"
    elif not watcher_mode and ctx.current in ctx.data_outputs:
        outcome, detail = "skipped", "DEFAULT_HANDOFF_ALREADY_HANDLED"
    else:
        interrupted = ctx.control_interrupt_result(ctx.current, "before_default_handoff")
        if interrupted is not None:
            return interrupted
        dispatched_task = ctx.data_outputs.get(binding.source_node, {}).get("inflight_task")
        active = ctx.inflight_task_supervisor.active_identity()
        if active is None or dispatched_task != active.to_dict():
            return _Stop(False, "DEFAULT_HANDOFF_ACTIVE_DISPATCH_REQUIRED")
        if trigger is not None:
            phase = (ctx.state_machine.current_state, ctx.state_machine.active_scope, ctx.state_machine.transition_count)
            if active.phase_identity != phase or not trigger.fresh(time.monotonic(), phase[2]):
                return _Stop(False, "WATCHER_HANDOFF_EVENT_SUPERSEDED")
            previous = ctx.data_outputs.get(ctx.current)
            if (
                previous is not None
                and not previous.get("reentry_admitted")
                and not (
                    previous.get("returned")
                    and (previous.get("handoff") or {}).get("phase_identity") != phase
                )
            ):
                return _Stop(False, "WATCHER_HANDOFF_PREVIOUS_RETURN_REQUIRED")
        ctx.emit_runtime_event("default_handoff_requested", node_id=ctx.current,
            detail="WATCHER_CONDITION_SELECTED" if trigger else "CONDITION_REACHED_HANDOFF",
            task_identity=active.to_dict(), watcher_id=trigger.watcher_id if trigger else "")
        cancelled = ctx.inflight_task_supervisor.cancel_for_handoff(
            expected=active,
            timeout_ms=ctx.nodes[binding.source_node].params["cancellation_timeout_ms"],
        )
        cancellation = cancelled.to_dict()
        _credit_controller_result_to_stage_cycle(ctx,
            (cancelled.task_result or {}).get("controller_result")
            if isinstance(cancelled.task_result, dict)
            else None,
            time.monotonic(),
        )
        released = cancelled.barrier_open and ctx.conditional_handoff_release("conditional_task_handoff")
        handoff = {
            "default_node": binding.source_node,
            "phase_identity": active.phase_identity,
            "cancellation_receipt": cancellation,
            "release_confirmed": released,
        }
        if trigger is not None:
            handoff["watcher_evidence"] = {
                "watcher_id": trigger.watcher_id, "watch_node": trigger.watch_node,
                "frame_id": trigger.frame_id, "scope": trigger.recognition["scope"],
                "phase_epoch": trigger.phase_epoch,
                "phase_entered_monotonic": ctx.state_machine.phase_entered_monotonic,
                "captured_at_monotonic": trigger.recognition["captured_at_monotonic"],
            }
        ctx.data_outputs[ctx.current] = {"handoff": handoff}
        ctx.emit_runtime_event("default_handoff_release", node_id=ctx.current,
            detail=cancelled.detail, outcome="released" if released else "failure", handoff=handoff)
        if not released:
            return _Stop(False, f"DEFAULT_HANDOFF_RELEASE_UNCONFIRMED:{cancelled.detail}")

        if trigger is not None:
            interrupted = ctx.control_interrupt_result(ctx.current, "after_default_release")
            if interrupted is not None:
                return interrupted
            blocked = ctx.default_reentry_block_reason(ctx.nodes[binding.source_node].params["output_transport_id"])
            if blocked or not trigger.fresh(time.monotonic(), ctx.state_machine.transition_count):
                return _Stop(False, blocked or "WATCHER_HANDOFF_EVENT_EXPIRED_AFTER_RELEASE")

        outcome, detail = "released", cancelled.detail
        if (
            trigger is not None
            and trigger.recognition.get("corridor_watch", {}).get("room_changed")
            and ctx.plan.outgoing_exec_edges(ctx.current, "corridor_room_changed")
        ):
            outcome = "corridor_room_changed"
        condition_id = trigger.watcher_id if trigger else ctx.current
        ctx.condition_handoff_counts[condition_id] = ctx.condition_handoff_counts.get(condition_id, 0) + 1
        now_handoff = time.monotonic()
        stage_cycle_resolution = str(node.params.get("stage_cycle_resolution", "none") or "none")
        stage_goal_predicate = (
            node.params.get("stage_goal_predicate")
            if isinstance(node.params.get("stage_goal_predicate"), dict)
            else {}
        )
        auxiliary_suspend = bool(node.params.get("auxiliary_suspend_stage_cycle", False))
        stage_checkpoint_commit = bool(node.params.get("stage_checkpoint_commit", False))
        settled_stage_receipt: dict[str, Any] | None = None
        if ctx.active_stage_cycle is not None:
            if auxiliary_suspend and stage_cycle_resolution == "none":
                ctx.active_stage_cycle["state"] = "SUSPENDED_BY_HANDOFF"
                ctx.active_stage_cycle["suspend_started_monotonic"] = now_handoff
                ctx.active_stage_cycle["suspended_by_handoffs"].append(ctx.handoff_episode_seq + 1)
            elif stage_cycle_resolution != "none":
                stage_cycle_obj = ctx.active_stage_cycle
                ctx.active_stage_cycle = None
                stage_before_obs = (
                    stage_cycle_obj["before_observations_by_watcher"].get(trigger.watcher_id)
                    if trigger is not None
                    else None
                ) or stage_cycle_obj.get("before_observation")
                stage_after_obs = dict(trigger.recognition) if trigger is not None else None
                stage_outcome_cls = (
                    "environment_precondition_unmet"
                    if stage_cycle_resolution == "precondition_unmet"
                    else "stalled_failure"
                    if stage_cycle_resolution == "stalled_failure"
                    else "evaluate"
                )
                settled_stage_receipt = _settle_stage_cycle(ctx,
                    node, stage_cycle_obj, stage_before_obs=stage_before_obs,
                    stage_after_obs=stage_after_obs, stage_goal_predicate=stage_goal_predicate,
                    stage_cycle_resolution=stage_cycle_resolution,
                    watcher_id=trigger.watcher_id if trigger is not None else "",
                    stage_outcome_cls=stage_outcome_cls, stage_checkpoint_commit=stage_checkpoint_commit,
                    finished_at=now_handoff, action_completed_at=now_handoff,
                    allow_continuous_after=True, settlement_field="settled_by_handoff_node",
                )
                handoff["settled_stage_episode_receipt"] = deepcopy(settled_stage_receipt)
                ctx.data_outputs[ctx.current]["stage_episode_receipt"] = deepcopy(settled_stage_receipt)
        _clear_or_settle_intent_cycle(ctx, now_handoff)
        ctx.handoff_episode_seq += 1
        handoff_dispatch_id = f"{active.dispatch_id}:handoff:{ctx.handoff_episode_seq}"
        ctx.active_handoff_episode = {
            "episode_id": f"{ctx.control.run_id}:handoff:{ctx.handoff_episode_seq}:{ctx.current}:{trigger.frame_id if trigger is not None else 'flow'}",
            "handoff_seq": ctx.handoff_episode_seq,
            "handoff_node_id": ctx.current,
            "default_node": binding.source_node,
            "stage_id": str(ctx.state_machine.current_state or ""),
            "phase_identity": active.phase_identity,
            "watcher_id": trigger.watcher_id if trigger is not None else "",
            "watch_node": trigger.watch_node if trigger is not None else "",
            "trigger_frame_id": trigger.frame_id if trigger is not None else "",
            "dispatch_id": handoff_dispatch_id,
            "goal_id": active.goal_id,
            "intent_id": active.intent_id,
            "binding_id": active.binding_id,
            "executor_ref": f"orchestrator.handoff:{trigger.watcher_id if trigger is not None else ctx.current}",
            "before_observation": deepcopy(dict(trigger.recognition)) if trigger is not None else {},
            "started_monotonic": now_handoff,
            "started_at_ms": int(now_handoff * 1000),
            "child_invocations": [],
            "child_input_count": 0,
            "first_child_action_monotonic": 0.0,
            "last_child_action_completed_monotonic": 0.0,
            "child_observations": {},
            "child_execution_error": "",
            "real_input": False,
        }
    return _StepResult(outcome=outcome, detail=detail, controlled_route_next_node_override=controlled_route_next_node_override)


def default_behavior_return(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    binding = node.input_bindings["handoff"]
    source = ctx.data_outputs.get(binding.source_node, {})
    handoff = source.get("handoff")
    if handoff is None or not handoff["release_confirmed"] or source.get("returned"):
        return _Stop(False, "DEFAULT_HANDOFF_RETURN_WITHOUT_OPEN_HANDOFF")
    # A child that only started an asynchronous action has not returned its input.
    if ctx.inflight_task_supervisor.has_active_task or not ctx.conditional_handoff_release("conditional_task_return"):
        return _Stop(False, "CONDITIONAL_TASK_RELEASE_UNCONFIRMED")
    source["returned"] = True
    phase = (ctx.state_machine.current_state, ctx.state_machine.active_scope, ctx.state_machine.transition_count)
    reentry_block = ""
    if not node.params["resume_default"]:
        reason = "CONDITIONAL_EXIT_WITHOUT_RESUME"
    elif handoff["phase_identity"] != phase:
        reason = "DEFAULT_BEHAVIOR_PHASE_CHANGED"
    else:
        reentry_block = ctx.default_reentry_block_reason(ctx.nodes[handoff["default_node"]].params["output_transport_id"])
        reason = reentry_block
    outcome, detail = ("finished", reason) if reason else ("resume", "DEFAULT_BEHAVIOR_REENTRY_ADMITTED")
    source["reentry_admitted"] = outcome == "resume"

    now_return = time.monotonic()
    settled_handoff_receipt: dict[str, Any] | None = None
    returned_stage_receipt = handoff.get("settled_stage_episode_receipt")
    handoff_dispatch_evidence: dict[str, Any] | None = None
    if ctx.active_handoff_episode is not None:
        open_h = ctx.active_handoff_episode
        ctx.active_handoff_episode = None
        handoff_postcondition = (
            node.params.get("handoff_postcondition")
            if isinstance(node.params.get("handoff_postcondition"), dict)
            else {}
        )
        outcome_classification = str(node.params.get("outcome_classification", "evaluate") or "evaluate")
        checkpoint_commit_enabled = bool(node.params.get("checkpoint_commit_enabled", False))
        settle_stage_cycle = bool(node.params.get("settle_stage_cycle", False))
        post_obs: Any = None
        if node.input_bindings.get("post_observation") is not None:
            post_obs = _resolve_bound_value(
                node, "post_observation", ctx.data_outputs, ctx.recognition_results, ctx.input_results
            )
        elif handoff_postcondition.get("node_id"):
            declared_node_id = str(handoff_postcondition.get("node_id") or "")
            post_obs = open_h["child_observations"].get(declared_node_id)
        if node.input_bindings.get("postcondition_expected") is not None:
            handoff_postcondition = {
                **handoff_postcondition,
                "expected": _resolve_bound_value(
                    node, "postcondition_expected", ctx.data_outputs, ctx.recognition_results, ctx.input_results
                ),
            }
        if settle_stage_cycle:
            stage = ctx.active_stage_cycle
            if (
                stage is None or stage["state"] != "SUSPENDED_BY_HANDOFF"
                or stage["phase_identity"] != handoff["phase_identity"]
                or stage["capability_node_id"] != handoff["default_node"]
                or stage["suspended_by_handoffs"][-1] != open_h["handoff_seq"]
                or outcome == "resume"
            ):
                return _Stop(False, "STAGE_SETTLEMENT_HANDOFF_MISMATCH")
            ctx.active_stage_cycle = None
            stage["real_input"] = bool(stage["real_input"] or open_h["real_input"])
            stage["issued_input_count"] += open_h["child_input_count"]
            returned_stage_receipt = _settle_stage_cycle(ctx,
                node, stage, stage_before_obs=stage["before_observation"],
                stage_after_obs=post_obs if isinstance(post_obs, Mapping) else None,
                stage_goal_predicate=handoff_postcondition, stage_cycle_resolution="postcondition",
                watcher_id=open_h["watcher_id"], stage_outcome_cls=outcome_classification,
                stage_checkpoint_commit=checkpoint_commit_enabled, finished_at=now_return,
                action_completed_at=max(
                    stage["last_action_completed_monotonic"], open_h["last_child_action_completed_monotonic"]
                ),
                allow_continuous_after=False, settlement_field="settled_by_return_node",
                window_blocked_reason=reentry_block,
            )
        ctrl_snap_ret = ctx.control.snapshot()
        ret_interrupted = bool(
            ctrl_snap_ret.get("cancel_requested") or ctrl_snap_ret.get("stop_requested")
        )
        handoff_eval = evaluate_orchestrator_episode_verdict(
            run_id=str(ctx.control.run_id or ""),
            action_id=str(open_h["dispatch_id"]),
            postcondition=handoff_postcondition,
            before_observation=open_h.get("before_observation"),
            after_observation=post_obs if isinstance(post_obs, Mapping) else None,
            action_started_monotonic=float(open_h["first_child_action_monotonic"]),
            action_completed_monotonic=float(open_h["last_child_action_completed_monotonic"]),
            now_monotonic=now_return,
            issued_action_count=int(open_h["child_input_count"]),
            input_clean=True,
            interrupted=ret_interrupted,
            window_blocked_reason=str(reentry_block or ""),
            outcome_classification=outcome_classification,
            child_execution_error=str(open_h["child_execution_error"] or ""),
        )
        handoff_duration_ms = max(0, int((now_return - float(open_h["started_monotonic"])) * 1000))
        settled_handoff_receipt = {
            "schema": "orchestrator_episode_receipt_v0_1",
            "episode_id": open_h["episode_id"],
            "episode_kind": "handoff",
            "run_id": str(ctx.control.run_id or ""),
            "node_id": ctx.current,
            "handoff_node_id": open_h["handoff_node_id"],
            "stage_id": open_h["stage_id"],
            "phase_identity": list(open_h["phase_identity"]),
            "watcher_id": open_h["watcher_id"],
            "watch_node": open_h["watch_node"],
            "trigger_frame_id": open_h["trigger_frame_id"],
            "dispatch_id": open_h["dispatch_id"],
            "dispatch_receipt_id": f"receipt:{open_h['dispatch_id']}:handoff",
            "goal_id": open_h["goal_id"],
            "intent_id": open_h["intent_id"],
            "binding_id": open_h["binding_id"],
            "executor_ref": open_h["executor_ref"],
            "child_invocations": list(open_h["child_invocations"]),
            "return_outcome": outcome,
            "return_reason": detail,
            "started_at_ms": open_h["started_at_ms"],
            "finished_at_ms": int(now_return * 1000),
            "duration_ms": handoff_duration_ms,
            "issued_action_count": int(open_h["child_input_count"]),
            "real_input": bool(open_h["real_input"]),
            "input_clean": True,
            "before_frame_id": handoff_eval["before_frame_id"],
            "after_frame_id": handoff_eval["after_frame_id"],
            "verdict": handoff_eval["verdict"],
            "reason": handoff_eval["reason"],
            "business_category": handoff_eval["business_category"],
            "causal_verification": handoff_eval["causal_verification"],
            "learnable_eligible": False,
            "aborted_inflight": False,
        }
        handoff_intent = (
            _resolve_bound_value(node, "active_intent", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
            if node.input_bindings.get("active_intent") is not None
            else None
        )
        handoff_policy, _ = (
            _resource_value_for_binding(ctx.plan, node, "optimization_policy")
            if node.input_bindings.get("optimization_policy") is not None
            else (None, "")
        )
        handoff_dispatch_evidence = _maybe_checkpoint_commit_orchestrator_episode(ctx,
            settled_handoff_receipt,
            active_intent=handoff_intent if isinstance(handoff_intent, Mapping) else None,
            optimization_policy=handoff_policy if isinstance(handoff_policy, Mapping) else None,
            checkpoint_commit_enabled=checkpoint_commit_enabled and not settle_stage_cycle,
            node_id=ctx.current,
            invocation_id=str(
                open_h["child_invocations"][0]["invocation_id"]
                if open_h["child_invocations"]
                else ""
            ),
        )
        _record_settled_orchestrator_episode(ctx, settled_handoff_receipt)

    if ctx.active_stage_cycle is not None and ctx.active_stage_cycle.get("state") == "SUSPENDED_BY_HANDOFF":
        if outcome == "resume":
            suspend_started = float(ctx.active_stage_cycle.get("suspend_started_monotonic", 0.0) or 0.0)
            if suspend_started > 0.0:
                ctx.active_stage_cycle["suspended_duration_ms"] += max(
                    0, int((now_return - suspend_started) * 1000)
                )
            ctx.active_stage_cycle["suspend_started_monotonic"] = 0.0
            ctx.active_stage_cycle["state"] = "ACTIVE"

    ctx.data_outputs[ctx.current] = {
        "outcome": outcome,
        "reason": detail,
        "input_release_confirmed": True,
        "handoff_episode_receipt": deepcopy(settled_handoff_receipt) if settled_handoff_receipt else None,
        "stage_episode_receipt": deepcopy(returned_stage_receipt),
        "strategy_dispatch_evidence": deepcopy(handoff_dispatch_evidence) if handoff_dispatch_evidence else None,
    }
    ctx.emit_runtime_event("default_handoff_return", node_id=ctx.current, detail=detail,
        outcome=outcome, input_release_confirmed=True, default_node=handoff["default_node"])
    return _StepResult(outcome=outcome, detail=detail)
