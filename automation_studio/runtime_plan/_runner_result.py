"""Runner terminal settlement and receipt assembly."""
from __future__ import annotations

import time
from copy import deepcopy
from typing import Any, Mapping

from automation_studio.action_effect_verification import evaluate_orchestrator_episode_verdict

from ._runner_orchestrator import (
    _build_orchestrator_episode_summary,
    _record_settled_orchestrator_episode,
    _settle_active_intent_cycle,
)
from ._runner_state import RuntimeRunResult, _RunnerContext, _Stop
from ._runner_vision_ops import _publish_detection_event_for_recognition
from .diagnostics import bounded_failure_summary_text
from .ocr_runtime import (
    OCR_RUNTIME_DIAGNOSTICS_SCHEMA,
    OCR_RUNTIME_FOUNDATION_CONTRACT,
    OCR_RUNTIME_OP,
    OCR_WATCHER_MONITOR_LIMITED_CONTRACT,
    OCR_WATCHER_MONITOR_STABILITY_CONTRACT,
    OCR_WATCHER_OP,
)
from .yolo_runtime import (
    YOLO_RUNTIME_DIAGNOSTICS_SCHEMA,
    YOLO_RUNTIME_FOUNDATION_CONTRACT,
    YOLO_RUNTIME_OP,
    YOLO_WATCHER_MONITOR_LIMITED_CONTRACT,
    YOLO_WATCHER_MONITOR_STABILITY_CONTRACT,
    YOLO_WATCHER_OP,
)


def _final_state_for_result(ctx: _RunnerContext, ok: bool, outcome: str = "") -> str:
    ctx.control.checkpoint(detail="runner terminal fence")
    current_state = str(ctx.control.state)
    if current_state in {"stopped", "cancelled", "timeout", "failed"}:
        return current_state
    if current_state == "stopping":
        return "stopped"
    if not ok:
        return "timeout" if outcome == "timeout" else "failed"
    return "completed"


def _yolo_preflight_summary(ctx: _RunnerContext, error_code: str, *, backend_calls: int, backend_failures: int) -> tuple[str, str, str]:
    code = str(error_code or "")
    if not ctx.yolo_node_ids:
        return "not_applicable", "none", "当前蓝图没有 YOLO 节点。"
    if code == "YOLO_WATCHER_MONITOR_LIMITED_DISABLED":
        return "permission_gate", "watcher_gate", "当前蓝图包含 YOLO Watcher；请同时开启 YOLO Runtime 与 YOLO Watcher / Monitor。"
    if code == "YOLO_RUNTIME_FOUNDATION_DISABLED":
        return "permission_gate", "runtime_gate", "YOLO Runtime 尚未开启；当前节点还没有进入模型或后端检查。"
    if code == "YOLO_RUNTIME_BACKEND_REQUIRED":
        return "backend_preflight", "backend", "权限门已通过，但没有可用的宿主 YOLO 后端。"
    if code.startswith("YOLO_RUNTIME_MODEL_REQUIRED"):
        return "resource_preflight", "model_binding", "权限门已通过，但 YOLO 节点没有连接模型资源。"
    if code.startswith("YOLO_RUNTIME_MODEL_PATH_REQUIRED"):
        return "resource_preflight", "model_path", "模型资源需要本地权重路径或已批准的 ModelResource 引用。"
    if code.startswith("YOLO_RUNTIME_REGION_INVALID"):
        return "resource_preflight", "region_value", "权限门已通过，但检测区域为空或尺寸无效。"
    if backend_calls and backend_failures >= backend_calls:
        return "backend_execution", "backend_failed", "权限与资源预检已通过，但后端执行失败。"
    if backend_calls:
        return "backend_execution", "none", "权限与资源预检已通过，已经进入 YOLO 后端执行。"
    return "ready", "none", "YOLO 权限与资源预检已通过，等待执行节点。"


def _describe_failed_route(ctx: _RunnerContext, failure_fact: dict[str, Any]) -> None:
    node_id = failure_fact["node_id"]
    outputs = ctx.data_outputs.get(node_id, {})
    result_payload = outputs.get("result")
    input_payload = ctx.input_results.get(node_id)
    for key in ("error_code", "detail"):
        value = outputs.get(key)
        if not value and isinstance(result_payload, Mapping):
            value = result_payload.get(key)
        if text := bounded_failure_summary_text(value):
            failure_fact[f"node_{key}"] = text
    if "node_error_code" not in failure_fact or "node_detail" not in failure_fact:
        raw_error = ""
        for candidate in (input_payload, result_payload):
            if isinstance(candidate, Mapping):
                raw_error = candidate.get("error") or candidate.get("reason") or ""
                if not raw_error and isinstance(candidate.get("metadata"), Mapping):
                    raw_error = candidate["metadata"].get("reason") or ""
                if raw_error:
                    break
        if error_text := bounded_failure_summary_text(raw_error):
            if "node_error_code" not in failure_fact:
                code_candidate = error_text.split(":", 1)[0].strip()
                if (
                    code_candidate
                    and code_candidate.replace("_", "").isalnum()
                    and code_candidate == code_candidate.upper()
                ):
                    failure_fact["node_error_code"] = code_candidate
            if "node_detail" not in failure_fact:
                failure_fact["node_detail"] = error_text
        elif "node_detail" not in failure_fact and ctx.trace and ctx.trace[-1].node_id == node_id:
            if trace_detail := bounded_failure_summary_text(ctx.trace[-1].detail):
                failure_fact["node_detail"] = trace_detail


def _settle_interrupted_episodes(
    ctx: _RunnerContext, *, ok: bool, error_arg: str, is_interrupted_terminal: bool,
) -> None:
    now_terminal = time.monotonic()
    if ctx.active_handoff_episode is not None:
        open_h = ctx.active_handoff_episode
        ctx.active_handoff_episode = None
        eval_h = evaluate_orchestrator_episode_verdict(
            run_id=str(ctx.control.run_id or ""),
            action_id=str(open_h.get("dispatch_id", "") or open_h.get("episode_id", "")),
            postcondition=None,
            before_observation=open_h.get("before_observation"),
            after_observation=None,
            action_started_monotonic=float(open_h.get("first_child_action_monotonic", 0.0) or 0.0),
            action_completed_monotonic=float(open_h.get("last_child_action_completed_monotonic", 0.0) or 0.0),
            now_monotonic=now_terminal,
            issued_action_count=int(open_h.get("child_input_count", 0) or 0),
            input_clean=False if not ok and not is_interrupted_terminal else True,
            interrupted=is_interrupted_terminal,
            child_execution_error=str(open_h.get("child_execution_error") or error_arg or ""),
        )
        _record_settled_orchestrator_episode(ctx, {
            "schema": "orchestrator_episode_receipt_v0_1",
            "episode_id": open_h["episode_id"],
            "episode_kind": "handoff",
            "run_id": str(ctx.control.run_id or ""),
            "node_id": open_h["handoff_node_id"],
            "stage_id": open_h["stage_id"],
            "phase_identity": list(open_h["phase_identity"]),
            "watcher_id": open_h["watcher_id"],
            "dispatch_id": open_h["dispatch_id"],
            "goal_id": open_h["goal_id"],
            "intent_id": open_h["intent_id"],
            "child_invocations": list(open_h["child_invocations"]),
            "started_at_ms": open_h["started_at_ms"],
            "finished_at_ms": int(now_terminal * 1000),
            "duration_ms": max(0, int((now_terminal - float(open_h["started_monotonic"])) * 1000)),
            "issued_action_count": int(open_h["child_input_count"]),
            "real_input": bool(open_h["real_input"]),
            "input_clean": bool(eval_h["input_clean"]),
            "verdict": "UNKNOWN",
            "reason": "CAUSAL_RUN_INTERRUPTED" if is_interrupted_terminal else "RUN_TERMINATED_BEFORE_HANDOFF_RETURN",
            "business_category": "interrupted" if is_interrupted_terminal else "unknown",
            "causal_verification": eval_h["causal_verification"],
            "learnable_eligible": False,
            "aborted_inflight": True,
            "strategy_attribution_status": "ABORTED_INFLIGHT_NOT_COMMITTED",
        })
    if ctx.active_stage_cycle is not None:
        open_s = ctx.active_stage_cycle
        ctx.active_stage_cycle = None
        eval_s = evaluate_orchestrator_episode_verdict(
            run_id=str(ctx.control.run_id or ""),
            action_id=str(open_s.get("primary_dispatch_id", "") or open_s.get("episode_id", "")),
            postcondition=None,
            before_observation=open_s.get("before_observation"),
            after_observation=None,
            action_started_monotonic=float(open_s.get("first_action_monotonic", 0.0) or 0.0),
            action_completed_monotonic=float(open_s.get("last_action_completed_monotonic", 0.0) or 0.0),
            now_monotonic=now_terminal,
            issued_action_count=int(open_s.get("issued_input_count", 0) or 0),
            input_clean=False if not ok and not is_interrupted_terminal else True,
            interrupted=is_interrupted_terminal,
        )
        _record_settled_orchestrator_episode(ctx, {
            "schema": "orchestrator_episode_receipt_v0_1",
            "episode_id": open_s["episode_id"],
            "episode_kind": "stage_cycle",
            "run_id": str(ctx.control.run_id or ""),
            "node_id": open_s["capability_node_id"],
            "stage_id": open_s["stage_id"],
            "phase_identity": list(open_s["phase_identity"]),
            "watcher_id": "",
            "dispatch_id": open_s["primary_dispatch_id"],
            "goal_id": open_s["goal_id"],
            "intent_id": open_s["intent_id"],
            "segment_dispatch_count": int(open_s["segment_dispatch_count"]),
            "continuous_reentry_count": int(open_s["continuous_reentry_count"]),
            "suspended_handoff_count": len(open_s["suspended_by_handoffs"]),
            "started_at_ms": open_s["started_at_ms"],
            "finished_at_ms": int(now_terminal * 1000),
            "duration_ms": max(0, int((now_terminal - float(open_s["started_monotonic"])) * 1000)),
            "net_duration_ms": max(
                0,
                int((now_terminal - float(open_s["started_monotonic"])) * 1000)
                - int(open_s["suspended_duration_ms"]),
            ),
            "issued_action_count": int(open_s["issued_input_count"]),
            "real_input": bool(open_s["real_input"]),
            "input_clean": bool(eval_s["input_clean"]),
            "verdict": "UNKNOWN",
            "reason": "CAUSAL_RUN_INTERRUPTED" if is_interrupted_terminal else "RUN_TERMINATED_BEFORE_STAGE_SETTLEMENT",
            "business_category": "interrupted" if is_interrupted_terminal else "unknown",
            "causal_verification": eval_s["causal_verification"],
            "learnable_eligible": False,
            "aborted_inflight": True,
            "strategy_attribution_status": "ABORTED_INFLIGHT_NOT_COMMITTED",
        })


def _attach_provenance(ctx: _RunnerContext, kwargs: dict[str, Any], ok: bool) -> None:
    for trace_event in ctx.trace:
        if not trace_event.provenance:
            trace_event.provenance = ctx.runtime_provenance_for_node(trace_event.node_id)
    ctx.recognition_results.update(ctx.project_node_result_provenance(ctx.recognition_results))
    ctx.input_results.update(ctx.project_node_result_provenance(ctx.input_results))
    ctx.data_outputs.update(ctx.project_node_result_provenance(ctx.data_outputs))
    ctx.action_targets.update(ctx.project_node_result_provenance(ctx.action_targets))
    ctx.controller_task_results.update(
        ctx.project_node_result_provenance(ctx.controller_task_results)
    )
    ctx.goal_dispatch_results.update(
        ctx.project_node_result_provenance(ctx.goal_dispatch_results)
    )
    terminal_node_id = ""
    if ctx.visited:
        terminal_node_id = str(ctx.visited[-1] or "")
    if not terminal_node_id and ctx.trace:
        terminal_node_id = str(ctx.trace[-1].node_id or "")
    terminal_provenance = (
        ctx.runtime_provenance_for_node(terminal_node_id)
        if terminal_node_id
        else ctx.runtime_root_provenance()
    )
    root_provenance = ctx.runtime_root_provenance()
    kwargs.setdefault(
        "hierarchical_provenance",
        {
            "schema": "runtime_hierarchical_provenance_closure_v0_1",
            "closed": True,
            "root": root_provenance,
            "terminal_node_id": terminal_node_id,
            "terminal": terminal_provenance,
        },
    )
    kwargs.setdefault("terminal_result_provenance", terminal_provenance)
    kwargs.setdefault(
        "failure_provenance", terminal_provenance if not ok else {}
    )
    kwargs.setdefault(
        "receipt_provenance", terminal_provenance or root_provenance
    )


def _attach_capability_results(
    ctx: _RunnerContext, kwargs: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    capability_lifecycle_snapshot = ctx.capability_invocation_lifecycle.snapshot()
    kwargs.setdefault(
        "capability_invocation_frames",
        list(capability_lifecycle_snapshot.get("frames", [])),
    )
    kwargs.setdefault(
        "capability_invocation_results",
        list(capability_lifecycle_snapshot.get("results", [])),
    )
    kwargs.setdefault(
        "capability_invocation_receipts",
        list(capability_lifecycle_snapshot.get("receipts", [])),
    )
    kwargs.setdefault(
        "capability_cleanup_receipts",
        list(capability_lifecycle_snapshot.get("cleanup_receipts", [])),
    )
    kwargs.setdefault(
        "capability_invocation_stack_empty",
        bool(capability_lifecycle_snapshot.get("active_stack_empty", True)),
    )
    capability_service_snapshot = dict(
        capability_lifecycle_snapshot.get("service_registry", {}) or {}
    )
    kwargs.setdefault("capability_service_registry", capability_service_snapshot)
    kwargs.setdefault(
        "capability_service_leases",
        list(capability_service_snapshot.get("leases", [])),
    )
    kwargs.setdefault(
        "capability_service_resolution_receipts",
        list(capability_service_snapshot.get("resolution_receipts", [])),
    )
    kwargs.setdefault(
        "capability_service_leases_empty",
        bool(capability_service_snapshot.get("active_leases_empty", True)),
    )
    kwargs.setdefault(
        "desktop_operator_resolutions",
        [deepcopy(item) for item in ctx.desktop_operator_resolutions],
    )
    kwargs.setdefault(
        "target_ready_receipts",
        [deepcopy(item) for item in ctx.target_ready_receipts],
    )
    kwargs.setdefault(
        "target_health_snapshots",
        [deepcopy(item) for item in ctx.target_health_snapshots],
    )
    kwargs.setdefault(
        "resolved_target_bindings",
        [deepcopy(item) for item in ctx.resolved_target_bindings],
    )
    kwargs.setdefault(
        "target_consumption_receipts",
        [deepcopy(item) for item in ctx.target_consumption_receipts],
    )
    kwargs.setdefault(
        "target_unavailable_signals",
        [deepcopy(item) for item in ctx.target_unavailable_signals],
    )
    kwargs.setdefault(
        "target_recovery_requests",
        [deepcopy(item) for item in ctx.target_recovery_requests],
    )
    kwargs.setdefault(
        "target_recovery_receipts",
        [deepcopy(item) for item in ctx.target_recovery_receipts],
    )
    kwargs.setdefault(
        "desktop_target_recoveries",
        [deepcopy(item) for item in ctx.desktop_target_recoveries],
    )
    kwargs.setdefault(
        "desktop_recovery_confirmations",
        [deepcopy(item) for item in ctx.desktop_recovery_confirmations],
    )
    kwargs.setdefault(
        "strategy_selections",
        [deepcopy(item) for item in ctx.strategy_selections],
    )
    kwargs.setdefault(
        "strategy_episode_receipts",
        [deepcopy(item) for item in ctx.strategy_episode_receipts],
    )
    kwargs.setdefault(
        "strategy_memory_commit_receipts",
        [deepcopy(item) for item in ctx.strategy_memory_commit_receipts],
    )
    kwargs.setdefault(
        "strategy_memory_confirmations",
        [deepcopy(item) for item in ctx.strategy_memory_confirmations],
    )
    kwargs.setdefault(
        "natural_language_goal_adapter_results",
        [deepcopy(item) for item in ctx.natural_language_goal_adapter_results],
    )
    kwargs.setdefault(
        "goal_adapter_receipts",
        [deepcopy(item) for item in ctx.goal_adapter_receipts],
    )
    kwargs.setdefault(
        "adapted_goal_requests",
        [deepcopy(item) for item in ctx.adapted_goal_requests],
    )
    kwargs.setdefault(
        "adapted_target_descriptors",
        [deepcopy(item) for item in ctx.adapted_target_descriptors],
    )
    return capability_lifecycle_snapshot, capability_service_snapshot


def _ocr_snapshot(ctx: _RunnerContext, detection_bus_v2_events: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema_version": "ocr_runtime_snapshot_v0_1",
        "contract": OCR_RUNTIME_FOUNDATION_CONTRACT,
        "node_ids": list(ctx.ocr_node_ids),
        "node_count": len(ctx.ocr_node_ids),
        "watcher_node_ids": list(ctx.ocr_watcher_node_ids),
        "watcher_node_count": len(ctx.ocr_watcher_node_ids),
        "runner_gate_enabled": bool(ctx.ocr_runtime_enabled),
        "runtime_enabled": bool(ctx.runtime_ocr_enabled),
        "watcher_monitor_limited_gate_enabled": bool(ctx.ocr_watcher_monitor_limited_enabled),
        "watcher_monitor_limited_runtime_enabled": bool(ctx.runtime_ocr_watcher_monitor_enabled),
        "watcher_monitor_contract": OCR_WATCHER_MONITOR_LIMITED_CONTRACT,
        "self_check": bool(ctx.self_check),
        "backend_injected": bool(ctx.ocr_executor is not None),
        "backend_calls": int(ctx.ocr_backend_calls),
        "backend_failures": int(ctx.ocr_backend_failures),
        "recognition_count": sum(1 for node_id in ctx.ocr_node_ids if node_id in ctx.recognition_results),
        "watcher_recognition_count": sum(1 for node_id in ctx.ocr_watcher_node_ids if node_id in ctx.recognition_results),
        "detection_bus_runtime_owner": ctx.detection_bus_runtime_owner,
        "detection_bus_event_count": sum(
            1
            for item in detection_bus_v2_events
            if isinstance(item, dict) and item.get("source_op") in {OCR_RUNTIME_OP, OCR_WATCHER_OP}
        ),
        "watcher_detection_bus_event_count": sum(
            1
            for item in detection_bus_v2_events
            if isinstance(item, dict) and item.get("source_op") == OCR_WATCHER_OP
        ),
        "diagnostics_contract": OCR_WATCHER_MONITOR_STABILITY_CONTRACT,
        "diagnostics_schema": OCR_RUNTIME_DIAGNOSTICS_SCHEMA,
        "backend_elapsed_total_ms": round(ctx.ocr_backend_elapsed_total_ms, 3),
        "backend_elapsed_average_ms": round(ctx.ocr_backend_elapsed_total_ms / max(1, ctx.ocr_backend_calls), 3) if ctx.ocr_backend_calls else 0.0,
        "backend_elapsed_max_ms": round(ctx.ocr_backend_elapsed_max_ms, 3),
        "backend_call_record_count": len(ctx.ocr_backend_call_records),
        "backend_call_records": [dict(item) for item in ctx.ocr_backend_call_records],
        "watcher_diagnostics": [
            {
                "result_key": str(result_key),
                "node_id": str(value.get("source_node", result_key) or result_key),
                "watcher_name": str(value.get("watcher_name", value.get("source_node", result_key)) or result_key),
                "backend": str(value.get("backend", "") or ""),
                "backend_ok": bool(value.get("backend_ok", False)),
                "backend_error_code": str(((value.get("metadata") or {}) if isinstance(value.get("metadata"), dict) else {}).get("backend_error_code", "") or ""),
                "backend_engine_state": str(((value.get("metadata") or {}) if isinstance(value.get("metadata"), dict) else {}).get("backend_engine_state", "") or ""),
                "elapsed_ms": float(((value.get("metadata") or {}) if isinstance(value.get("metadata"), dict) else {}).get("backend_elapsed_ms", 0.0) or 0.0),
                "matched": bool(value.get("matched", False)),
                "predicate_reason": str(value.get("predicate_reason", "") or ""),
                "confidence": float(value.get("confidence", 0.0) or 0.0),
                "text_length": len(str(value.get("text", "") or "")),
                "text_preview": str(value.get("text", "") or "").replace("\r", " ").replace("\n", " ").strip()[:160],
                "line_count": len(value.get("lines", []) or []),
                "word_count": len(value.get("words", []) or []),
                "box_count": len(value.get("boxes", []) or []),
                "frame_id": str(value.get("frame_id", "") or ""),
                "event_id": str(value.get("event_id", value.get("detection_event_id", "")) or ""),
                "detection_bus_v2_event_id": str(value.get("detection_bus_v2_event_id", "") or ""),
                "read_only": True,
            }
            for result_key, value in ctx.recognition_results.items()
            if isinstance(value, dict)
            and (
                str(value.get("op", "") or "") == OCR_WATCHER_OP
                or str(value.get("result_type", "") or "") == "watcher_ocr_text"
            )
        ],
        "temporary_state_empty": bool(
            not bool(ctx.runtime_global_watcher_enabled)
            or bool(ctx.global_watcher_scheduler.snapshot().get("temporary_state_empty", True))
        ),
        "read_only_results": True,
        "real_input_enabled": False,
        "global_watcher_scheduler_coupled": bool(ctx.runtime_global_watcher_enabled and ctx.ocr_watcher_node_ids and ctx.ocr_watcher_monitor_limited_enabled),
        "persistent_backend_task": False,
        "error": str(ctx.ocr_runtime_error or ""),
    }


def _yolo_snapshot(
    ctx: _RunnerContext, detection_bus_v2_events: list[dict[str, Any]],
    yolo_stage: str, yolo_blocking_category: str, yolo_user_message: str,
) -> dict[str, Any]:
    return {
        "schema_version": "yolo_runtime_snapshot_v0_2",
        "contract": YOLO_RUNTIME_FOUNDATION_CONTRACT,
        "diagnostics_contract": YOLO_WATCHER_MONITOR_STABILITY_CONTRACT,
        "diagnostics_schema": YOLO_RUNTIME_DIAGNOSTICS_SCHEMA,
        "node_ids": list(ctx.yolo_node_ids),
        "node_count": len(ctx.yolo_node_ids),
        "runtime_node_count": max(0, len(ctx.yolo_node_ids) - len(ctx.yolo_watcher_node_ids)),
        "watcher_node_ids": list(ctx.yolo_watcher_node_ids),
        "watcher_node_count": len(ctx.yolo_watcher_node_ids),
        "runtime_gate_required": bool(ctx.yolo_node_ids),
        "watcher_gate_required": bool(ctx.yolo_watcher_node_ids),
        "preflight_stage": yolo_stage,
        "blocking_category": yolo_blocking_category,
        "user_message": yolo_user_message,
        "runner_gate_enabled": bool(ctx.yolo_runtime_enabled),
        "runtime_enabled": bool(ctx.runtime_yolo_enabled),
        "watcher_monitor_limited_gate_enabled": bool(ctx.yolo_watcher_monitor_limited_enabled),
        "watcher_monitor_limited_runtime_enabled": bool(ctx.runtime_yolo_watcher_monitor_enabled),
        "watcher_monitor_contract": YOLO_WATCHER_MONITOR_LIMITED_CONTRACT,
        "self_check": bool(ctx.self_check),
        "backend_injected": bool(ctx.yolo_executor is not None),
        "backend_calls": int(ctx.yolo_backend_calls),
        "backend_failures": int(ctx.yolo_backend_failures),
        "backend_recoveries": int(ctx.yolo_backend_recoveries),
        "backend_elapsed_total_ms": round(ctx.yolo_backend_elapsed_total_ms, 3),
        "backend_elapsed_average_ms": round(ctx.yolo_backend_elapsed_total_ms / max(1, ctx.yolo_backend_calls), 3) if ctx.yolo_backend_calls else 0.0,
        "backend_elapsed_max_ms": round(ctx.yolo_backend_elapsed_max_ms, 3),
        "backend_budget_record_count": int(ctx.yolo_backend_budget_record_count),
        "backend_budget_exceeded_count": int(ctx.yolo_backend_budget_exceeded_count),
        "model_cache_hits": int(ctx.yolo_model_cache_hits),
        "model_cache_misses": int(ctx.yolo_model_cache_misses),
        "model_load_count_max": int(ctx.yolo_model_load_count_max),
        "detect_count_max": int(ctx.yolo_detect_count_max),
        "performance_budget_soft_only": True,
        "hard_timeout_enforced": False,
        "backend_call_records": [dict(item) for item in ctx.yolo_backend_call_records],
        "recognition_count": sum(1 for node_id in ctx.yolo_node_ids if node_id in ctx.recognition_results),
        "watcher_recognition_count": sum(1 for node_id in ctx.yolo_watcher_node_ids if node_id in ctx.recognition_results),
        "detection_bus_runtime_owner": ctx.detection_bus_runtime_owner,
        "detection_bus_event_count": sum(
            1 for item in detection_bus_v2_events
            if isinstance(item, dict) and item.get("source_op") in {YOLO_RUNTIME_OP, YOLO_WATCHER_OP}
        ),
        "watcher_detection_bus_event_count": sum(
            1 for item in detection_bus_v2_events
            if isinstance(item, dict) and item.get("source_op") == YOLO_WATCHER_OP
        ),
        "watcher_diagnostics": [
            {
                "result_key": str(result_key),
                "node_id": str(value.get("source_node", result_key) or result_key),
                "watcher_name": str(value.get("watcher_name", value.get("source_node", result_key)) or result_key),
                "backend": str(value.get("backend", "") or ""),
                "backend_ok": bool(value.get("backend_ok", False)),
                "backend_detail": str(((value.get("metadata") or {}) if isinstance(value.get("metadata"), dict) else {}).get("backend_detail", "") or ""),
                "backend_error_code": str(((((value.get("metadata") or {}) if isinstance(value.get("metadata"), dict) else {}).get("backend_raw", {}) or {}) if isinstance(((value.get("metadata") or {}) if isinstance(value.get("metadata"), dict) else {}).get("backend_raw", {}), dict) else {}).get("error_code", "") or ""),
                "backend_engine_state": str(((((value.get("metadata") or {}) if isinstance(value.get("metadata"), dict) else {}).get("backend_raw", {}) or {}) if isinstance(((value.get("metadata") or {}) if isinstance(value.get("metadata"), dict) else {}).get("backend_raw", {}), dict) else {}).get("engine_state", "") or ""),
                "elapsed_ms": float(((value.get("metadata") or {}) if isinstance(value.get("metadata"), dict) else {}).get("backend_elapsed_ms", 0.0) or 0.0),
                "matched": bool(value.get("matched", False)),
                "predicate_reason": str(value.get("predicate_reason", "") or ""),
                "confidence": float(value.get("confidence", 0.0) or 0.0),
                "label": str(value.get("label", "") or ""),
                "class_id": int(value.get("class_id")) if value.get("class_id") is not None else -1,
                "detection_count": int(value.get("detection_count", 0) or 0),
                "box": dict(value.get("box", {})) if isinstance(value.get("box"), dict) else {},
                "model_path": str(((value.get("model") or {}) if isinstance(value.get("model"), dict) else {}).get("path", "") or ""),
                "frame_id": str(value.get("frame_id", "") or ""),
                "event_id": str(value.get("event_id", value.get("detection_event_id", "")) or ""),
                "detection_bus_v2_event_id": str(value.get("detection_bus_v2_event_id", "") or ""),
                "read_only": True,
            }
            for result_key, value in ctx.recognition_results.items()
            if isinstance(value, dict)
            and (
                str(value.get("op", "") or "") == YOLO_WATCHER_OP
                or str(value.get("result_type", "") or "") == "watcher_yolo_detect"
            )
        ],
        "temporary_state_empty": bool(
            not bool(ctx.runtime_global_watcher_enabled)
            or bool(ctx.global_watcher_scheduler.snapshot().get("temporary_state_empty", True))
        ),
        "read_only_results": True,
        "real_input_enabled": False,
        "watcher_enabled": bool(ctx.runtime_yolo_watcher_monitor_enabled),
        "global_watcher_scheduler_coupled": bool(ctx.runtime_global_watcher_enabled and ctx.yolo_watcher_node_ids and ctx.yolo_watcher_monitor_limited_enabled),
        "subblueprint_enabled": False,
        "persistent_backend_task": False,
        "error": str(ctx.yolo_runtime_error or ""),
    }


def _make_result(ctx: _RunnerContext, terminal: _Stop) -> RuntimeRunResult:
    """Settle open work, finalize control and assemble the authoritative receipt."""
    ok, error_arg = terminal.ok, terminal.error
    terminal_outcome = terminal.terminal_outcome
    kwargs: dict[str, Any] = {}
    if terminal.failure_provenance is not None:
        kwargs["failure_provenance"] = terminal.failure_provenance
    failure_fact = terminal.failure_diagnostic
    inflight_task_supervisor = ctx.inflight_task_supervisor
    if failure_fact is not None and failure_fact["kind"] == "ROUTE_TERMINATED":
        _describe_failed_route(ctx, failure_fact)
    original_error = error_arg
    final_state = _final_state_for_result(ctx, ok, terminal_outcome)
    is_interrupted_terminal = bool(
        final_state in {"cancelled", "stopped", "timeout"}
        or ctx.control.snapshot().get("cancel_requested")
        or ctx.control.snapshot().get("stop_requested")
    )
    _settle_interrupted_episodes(
        ctx, ok=ok, error_arg=error_arg, is_interrupted_terminal=is_interrupted_terminal,
    )
    yolo_stage, yolo_blocking_category, yolo_user_message = _yolo_preflight_summary(ctx,
        ctx.yolo_runtime_error or error_arg,
        backend_calls=ctx.yolo_backend_calls,
        backend_failures=ctx.yolo_backend_failures,
    )
    if ctx.global_watcher_scheduler.active:
        ctx.global_watcher_scheduler.stop(error_arg or final_state)
    inflight_shutdown = inflight_task_supervisor.shutdown(timeout_ms=1000)
    shutdown_task_identity = dict(inflight_shutdown.get("task_identity", {}) or {})
    shutdown_task_result = dict(inflight_shutdown.get("task_result", {}) or {})
    shutdown_task_id = str(shutdown_task_identity.get("task_id", "") or "")
    if shutdown_task_id and shutdown_task_result:
        # A fast Controller can become terminal after the last regular
        # runner poll but before final result materialization.  shutdown()
        # already joins and owns that terminal result; preserve it in the
        # same authoritative controller_task_results projection instead of
        # silently dropping it because the normal consume_terminal branch
        # lost the scheduling race.
        if shutdown_task_id not in ctx.controller_task_results:
            ctx.record_controller_task_result(shutdown_task_id, shutdown_task_result)
            ctx.emit_runtime_event(
                "inflight_task_terminal_collected_at_shutdown",
                node_id=shutdown_task_id,
                detail="terminal Controller result collected during runner shutdown",
                state=str(ctx.control.state),
                outcome=str(shutdown_task_result.get("outcome", "") or "terminal"),
                task_identity=dict(shutdown_task_identity),
                controller_task_result=dict(shutdown_task_result),
                runner_owned=True,
            )
    shutdown_emergency = dict(inflight_shutdown.get("emergency_release", {}) or {})
    if shutdown_emergency.get("attempted") is True:
        ctx.emit_runtime_event(
            "inflight_task_emergency_release",
            node_id=str((inflight_shutdown.get("task_identity") or {}).get("task_id", "runner_shutdown")),
            detail=str(shutdown_emergency.get("detail", "emergency input release")),
            state=str(ctx.control.state),
            outcome="released" if shutdown_emergency.get("input_clean") is True else "failed",
            phase=str(shutdown_emergency.get("phase", "runner_shutdown")),
            emergency_release=dict(shutdown_emergency),
            replacement_dispatch_barrier_open=False,
            runner_owned=True,
        )
    if inflight_shutdown.get("active_after_shutdown") is True or inflight_shutdown.get("ok") is not True:
        ok = False
        error_arg = error_arg or str(inflight_shutdown.get("detail", "INFLIGHT_TASK_SHUTDOWN_FAILED"))
        final_state = _final_state_for_result(ctx, ok, terminal_outcome)
    if ctx.active_intent_cycle is not None:
        _settle_active_intent_cycle(ctx,
            None,
            now_mono=float(ctx.observation_monotonic()),
            interrupted=is_interrupted_terminal,
            terminal_reason=(
                "CAUSAL_RUN_INTERRUPTED"
                if is_interrupted_terminal
                else ("RUN_TERMINATED_BEFORE_INTENT_CYCLE_SETTLEMENT" if not ok else "")
            ),
            aborted_inflight=bool(is_interrupted_terminal or not ok),
            force_input_unclean=bool(not ok and not is_interrupted_terminal),
        )
    if not ctx.capability_invocation_lifecycle.active_stack_empty:
        lifecycle_interrupt = final_state if final_state in {"cancelled", "stopped", "timeout"} else "failed"
        lifecycle_reason = error_arg or (
            "CAPABILITY_INVOCATION_RUN_TERMINATED_BEFORE_TERMINAL_PORT"
        )
        lifecycle_events = ctx.capability_invocation_lifecycle.finalize_active(
            interrupt=lifecycle_interrupt,
            reason=lifecycle_reason,
            data_outputs=ctx.data_outputs,
        )
        for lifecycle_event in lifecycle_events:
            if ctx.track_task_progress:
                ctx.task_progress.end_stage(lifecycle_event.terminal_result)
            ctx.emit_runtime_event(
                lifecycle_event.event,
                node_id="",
                detail=lifecycle_event.detail,
                state=str(ctx.control.state),
                invocation_id=lifecycle_event.invocation_id,
                import_id=lifecycle_event.import_id,
                instance_path=lifecycle_event.instance_path,
                runner_owned=True,
                **({"capability_terminal_evidence": lifecycle_event.terminal_evidence} if ctx.continuous else {}),
            )
        if ok:
            ok = False
            error_arg = lifecycle_reason
            final_state = _final_state_for_result(ctx, ok, terminal_outcome)
    # Shutdown/finalizers can consume the remaining deadline or expose a
    # cancellation. Reconcile once at the authoritative result boundary.
    ok, final_state, error_arg = ctx.control.finalize_result(ok, error_arg, outcome=terminal_outcome)
    if failure_fact is not None:
        # Finalizers/control may replace the primary terminal reason. Keep
        # the original fact, but never promote it over that final outcome.
        kwargs["failure_provenance"] = {**failure_fact, "runner_owned": True, "reason": original_error}
    snapshot = ctx.control.snapshot()
    for _node_id, _recognition in list(ctx.recognition_results.items()):
        if _node_id not in ctx.published_recognition_nodes and isinstance(_recognition, dict):
            _publish_detection_event_for_recognition(ctx, _node_id, _recognition)
    event_bus_snapshot = ctx.event_bus.snapshot()
    detection_events = list(event_bus_snapshot.get("events", []))
    detection_bus_v2_snapshot = ctx.detection_bus_v2.snapshot() if ctx.detection_bus_v2 is not None else {}
    detection_bus_v2_events = list(detection_bus_v2_snapshot.get("events", [])) if isinstance(detection_bus_v2_snapshot, dict) else []
    state_machine_snapshot = ctx.state_machine.snapshot()
    monitor_scope_snapshot = ctx.state_machine.monitor_scope_snapshot()
    if ctx.hierarchical_provenance_enabled:
        _attach_provenance(ctx, kwargs, ok)
    kwargs.setdefault("mode", ctx.mode)
    kwargs.setdefault("recognition_results", ctx.recognition_results)
    kwargs.setdefault("input_results", ctx.input_results)
    kwargs.setdefault("data_outputs", ctx.data_outputs)
    kwargs.setdefault("variable_store", ctx.variable_store)
    kwargs.setdefault("timer_store", ctx.timer_store)
    kwargs.setdefault("action_targets", ctx.action_targets)
    kwargs.setdefault("subblueprint_call_results", list(ctx.subblueprint_call_results))
    kwargs.setdefault("controller_task_results", {key: dict(value) for key, value in ctx.controller_task_results.items()})
    kwargs.setdefault("goal_dispatch_results", {key: dict(value) for key, value in ctx.goal_dispatch_results.items()})
    kwargs.setdefault("inflight_task", {
        **inflight_task_supervisor.snapshot(),
        "shutdown": dict(inflight_shutdown),
    })
    kwargs.setdefault("subblueprint_call_stack_events", list(ctx.subblueprint_call_stack_events))
    kwargs.setdefault("subblueprint_control_diagnostics", list(ctx.subblueprint_control_diagnostics))
    kwargs.setdefault("subblueprint_call_stack_empty", not ctx.subblueprint_call_stack)
    capability_lifecycle_snapshot, capability_service_snapshot = _attach_capability_results(ctx, kwargs)
    kwargs.update({
        "run_id": snapshot.get("run_id", ""),
        "run_state": snapshot.get("state", ""),
        "run_started_at": snapshot.get("started_at", ""),
        "run_finished_at": snapshot.get("finished_at", ""),
        "run_elapsed_ms": int(snapshot.get("elapsed_ms", 0) or 0),
        "run_control": snapshot,
        "control_events": ctx.control.events_as_dicts(),
        "detection_events": detection_events,
        "event_bus": event_bus_snapshot,
        "detection_bus_v2": detection_bus_v2_snapshot,
        "detection_bus_v2_events": detection_bus_v2_events,
        "detection_bus_v2_publish_results": list(ctx.detection_bus_v2_publish_results),
        "detection_bus_v2_monitor_results": list(ctx.detection_bus_v2_monitor_results),
        "state_machine": state_machine_snapshot,
        "monitor_scope": monitor_scope_snapshot,
        "global_watcher_scheduler": ctx.global_watcher_scheduler.snapshot(),
        "ocr_runtime": _ocr_snapshot(ctx, detection_bus_v2_events),
        "yolo_runtime": _yolo_snapshot(
            ctx, detection_bus_v2_events, yolo_stage, yolo_blocking_category, yolo_user_message,
        ),
    })
    ctx.emit_runtime_event("event_bus_snapshot", state=str(snapshot.get("state", final_state) or final_state), detail=f"detection_events={len(detection_events)}")
    ctx.emit_runtime_event("run_finished", state=str(snapshot.get("state", final_state) or final_state), detail=error_arg or final_state)
    if ctx.continuous:
        kwargs["run_budget"] = {
            "mode": "continuous",
            "total_step_limit": None,
            "max_steps_between_waits": ctx.max_steps,
            "entry_node": ctx.plan.entry_node,
        }
        kwargs["history_retention"] = {
            name: history.retention()
            for name, history in (
                ("visited", ctx.visited), ("log_lines", ctx.logs), ("trace", ctx.trace),
                ("subblueprint_call_results", ctx.subblueprint_call_results),
                ("subblueprint_call_stack_events", ctx.subblueprint_call_stack_events),
                ("subblueprint_control_diagnostics", ctx.subblueprint_control_diagnostics),
                ("detection_bus_v2_publish_results", ctx.detection_bus_v2_publish_results),
                ("detection_bus_v2_monitor_results", ctx.detection_bus_v2_monitor_results),
                ("orchestrator_episode_results", ctx.orchestrator_episode_results),
            )
        }
        kwargs["history_retention"]["controller_task_results"] = {
            "limit": ctx.history_limit,
            "retained": len(ctx.controller_task_results),
            "total": ctx.controller_task_results_total,
            "omitted": ctx.controller_task_results_omitted,
        }
        kwargs["history_retention"].update(capability_lifecycle_snapshot["history_retention"])
        kwargs["history_retention"].update(capability_service_snapshot["history_retention"])
    else:
        kwargs["run_budget"] = {
            "mode": "finite",
            "total_step_limit": ctx.max_steps,
            "max_steps": ctx.max_steps,
            "entry_node": ctx.plan.entry_node,
        }
    kwargs["goal_feedback_counts"] = dict(ctx.goal_feedback_counts)
    kwargs["condition_handoff_counts"] = dict(ctx.condition_handoff_counts)
    kwargs["orchestrator_episode_results"] = list(ctx.orchestrator_episode_results)
    kwargs["orchestrator_episode_summary"] = _build_orchestrator_episode_summary(ctx)
    kwargs["skill_dispatch_receipt_counts"] = ctx.skill_dispatch_receipt_counts
    if ctx.track_task_progress:
        kwargs["task_progress"], kwargs["task_verification"] = ctx.task_progress.finish(
            ok=ok, variable_store=ctx.variable_store, error=original_error,
        )
    health, snapshots = ctx.recognition_flight_recorder.finish()
    result = RuntimeRunResult(ok, list(ctx.visited), list(ctx.logs), list(ctx.trace), error_arg,
                              recognition_health=health, **kwargs)
    result.recognition_snapshot_jpegs = snapshots
    return result
