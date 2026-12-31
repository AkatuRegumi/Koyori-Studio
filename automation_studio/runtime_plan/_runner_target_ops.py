"""Scene, desktop, recognition, geometry and minimap target nodes."""
from __future__ import annotations

import random
import time
from copy import deepcopy
from typing import Any, Mapping

from automation_studio.deterministic_desktop_operator import (
    DesktopOperatorResolutionResult,
    DesktopRecoveryConfirmationResult,
    DesktopTargetConsumptionResult,
    DesktopTargetRecoveryResult,
    admit_resolved_target,
)
from automation_studio.minimap_grid_navigation import (
    build_minimap_door_action_target,
    plan_minimap_route,
)
from automation_studio.scene_state_source import project_scene_state_age_validity
from automation_studio.visual_aim import (
    MAX_VISUAL_AIM_MOVES,
    VISUAL_AIM_NUMERIC_PARAMS,
    visual_aim_step as compute_visual_aim_step,
)

from ._runner_conditions import _resolve_dotted_mapping_path
from ._runner_monitor_ops import (
    _apply_event_freshness_gate_to_recognition,
    _event_freshness_gate,
    _watcher_event_found,
    _watcher_event_summary,
    _watcher_name_from_recognition,
)
from ._runner_state import RuntimeTraceEvent, _Jump, _NodeOutcome, _RunnerContext, _StepResult, _Stop
from ._runner_values import (
    _action_target_failure_fact,
    _apply_offset_and_random_to_xy,
    _as_bool,
    _binding_list_for_port,
    _convert_xy_between_spaces,
    _make_action_target,
    _next_node_for_outcome,
    _recognition_anchor_xy,
    _recognition_box_bounds,
    _recognition_frame_lineage,
    _recognition_target_final_admission_policy,
    _recognition_target_identity_components,
    _resolve_action_target_for_node,
    _resolve_bound_value,
    _resolve_resource_value,
    _resource_value_for_binding,
    _runner_failure_fact,
    _target_capture_source,
    _target_coordinate_space_from_param,
    _target_source_region,
    _target_xy,
)
from .models import RuntimeNode
from .structured_data_runtime import resolve_structured_path


def desktop_resolve_target(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    goal_request = _resolve_bound_value(
        node,
        "goal_request",
        ctx.data_outputs,
        ctx.recognition_results,
        ctx.input_results,
    )
    operator_profile, operator_profile_resource_id = _resource_value_for_binding(
        ctx.plan, node, "operator_profile"
    )
    invocation_id = ctx.capability_invocation_lifecycle.active_invocation_id_for(node)
    if not isinstance(goal_request, dict):
        outcome = "failure"
        detail = "DESKTOP_OPERATOR_GOAL_REQUEST_MISSING"
        result_payload = {
            "ok": False,
            "error_code": "DESKTOP_OPERATOR_GOAL_REQUEST_MISSING",
            "detail": detail,
            "binding": {},
            "ready_receipt": {},
            "health_snapshot": {},
            "attempts": [],
        }
    elif not isinstance(operator_profile, dict):
        outcome = "failure"
        detail = (
            "DESKTOP_OPERATOR_PROFILE_MISSING: "
            f"resource_id={operator_profile_resource_id or '<unbound>'}"
        )
        result_payload = {
            "ok": False,
            "error_code": "DESKTOP_OPERATOR_PROFILE_MISSING",
            "detail": detail,
            "binding": {},
            "ready_receipt": {},
            "health_snapshot": {},
            "attempts": [],
        }
    elif ctx.desktop_operator_resolver is None:
        outcome = "failure"
        detail = "DESKTOP_OPERATOR_RESOLVER_UNAVAILABLE"
        result_payload = {
            "ok": False,
            "error_code": "DESKTOP_OPERATOR_RESOLVER_UNAVAILABLE",
            "detail": detail,
            "binding": {},
            "ready_receipt": {},
            "health_snapshot": {},
            "attempts": [],
        }
    else:
        try:
            resolved = ctx.desktop_operator_resolver(
                deepcopy(goal_request),
                deepcopy(operator_profile),
                str(ctx.control.run_id or ""),
                str(invocation_id or ""),
                ctx.current,
            )
        except Exception as exc:
            resolved = DesktopOperatorResolutionResult(
                ok=False,
                error_code="DESKTOP_OPERATOR_RESOLVER_EXCEPTION",
                detail=f"{type(exc).__name__}: {exc}",
            )
        if not isinstance(resolved, DesktopOperatorResolutionResult):
            resolved = DesktopOperatorResolutionResult(
                ok=False,
                error_code="DESKTOP_OPERATOR_RESOLVER_RESULT_INVALID",
                detail=(
                    "resolver must return DesktopOperatorResolutionResult, got "
                    f"{type(resolved).__name__}"
                ),
            )
        result_payload = resolved.to_dict()
        outcome = "success" if resolved.ok else "failure"
        detail = resolved.detail or resolved.error_code or outcome

    binding_payload = dict(result_payload.get("binding", {}) or {})
    ready_payload = dict(result_payload.get("ready_receipt", {}) or {})
    health_payload = dict(result_payload.get("health_snapshot", {}) or {})
    ctx.data_outputs[ctx.current] = {
        "result": deepcopy(result_payload),
        "resolved_binding": binding_payload,
        "ready_receipt": ready_payload,
        "health_snapshot": health_payload,
        "ok": bool(result_payload.get("ok", False)),
        "error_code": str(result_payload.get("error_code", "") or ""),
        "attempts": [
            deepcopy(item)
            for item in list(result_payload.get("attempts", []) or [])
            if isinstance(item, dict)
        ],
        "operator_profile_resource_id": operator_profile_resource_id,
        "real_input": False,
        "shell_enabled": False,
    }
    ctx.desktop_operator_resolutions.append(deepcopy(result_payload))
    if binding_payload:
        ctx.resolved_target_bindings.append(deepcopy(binding_payload))
    if ready_payload:
        ctx.target_ready_receipts.append(deepcopy(ready_payload))
    if health_payload:
        ctx.target_health_snapshots.append(deepcopy(health_payload))
    ctx.logs.append(
        f"[DESKTOP_OPERATOR] {ctx.current} outcome={outcome} {detail}"
    )
    ctx.emit_runtime_event(
        "desktop_target_resolved"
        if outcome == "success"
        else "desktop_target_resolution_failed",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=outcome,
        invocation_id=str(invocation_id or ""),
        binding_id=str(binding_payload.get("binding_id", "") or ""),
        target_identity=str(binding_payload.get("target_identity", "") or ""),
        strategy_id=str(binding_payload.get("strategy_id", "") or ""),
        real_input=False,
        shell_enabled=False,
        runner_owned=True,
    )
    return _StepResult(outcome=outcome, detail=detail)


def desktop_admit_target_binding(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    binding_payload = _resolve_bound_value(
        node, "resolved_binding", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    ready_payload = _resolve_bound_value(
        node, "ready_receipt", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    health_payload = _resolve_bound_value(
        node, "health_snapshot", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    admission = (
        ctx.desktop_target_admitter(binding_payload, ready_payload, health_payload)
        if ctx.desktop_target_admitter is not None
        else admit_resolved_target(binding_payload, ready_payload, health_payload)
    )
    admission_payload = admission.to_dict()
    outcome = "success" if admission.ok else "failure"
    detail = admission.detail or admission.error_code or outcome
    ctx.data_outputs[ctx.current] = {
        "result": deepcopy(admission_payload),
        "ok": admission.ok,
        "binding_id": admission.binding_id,
        "target_identity": admission.target_identity,
        "generation": admission.generation,
        "error_code": admission.error_code,
        "real_input": False,
        "shell_enabled": False,
    }
    ctx.logs.append(f"[DESKTOP_TARGET_ADMISSION] {ctx.current} outcome={outcome} {detail}")
    ctx.emit_runtime_event(
        "desktop_target_admitted" if admission.ok else "desktop_target_admission_refused",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=outcome,
        binding_id=admission.binding_id,
        target_identity=admission.target_identity,
        generation=admission.generation,
        real_input=False,
        shell_enabled=False,
        runner_owned=True,
    )
    return _StepResult(outcome=outcome, detail=detail)


def desktop_consume_target_binding(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    binding_payload = _resolve_bound_value(
        node, "resolved_binding", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    ready_payload = _resolve_bound_value(
        node, "ready_receipt", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    health_payload = _resolve_bound_value(
        node, "health_snapshot", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    invocation_id = ctx.capability_invocation_lifecycle.active_invocation_id_for(node)
    if ctx.desktop_target_consumer is None:
        consumed = DesktopTargetConsumptionResult(
            False,
            error_code="DESKTOP_TARGET_CONSUMER_UNAVAILABLE",
            detail="host-owned downstream target consumer is unavailable",
        )
    else:
        try:
            consumed = ctx.desktop_target_consumer(
                deepcopy(binding_payload) if isinstance(binding_payload, dict) else {},
                deepcopy(ready_payload) if isinstance(ready_payload, dict) else {},
                deepcopy(health_payload) if isinstance(health_payload, dict) else {},
                str(ctx.control.run_id or ""),
                str(invocation_id or ""),
                ctx.current,
            )
        except Exception as exc:
            consumed = DesktopTargetConsumptionResult(
                False,
                error_code="DESKTOP_TARGET_CONSUMER_EXCEPTION",
                detail=f"{type(exc).__name__}: {exc}",
            )
    if not isinstance(consumed, DesktopTargetConsumptionResult):
        consumed = DesktopTargetConsumptionResult(
            False,
            error_code="DESKTOP_TARGET_CONSUMER_RESULT_INVALID",
            detail=f"consumer must return DesktopTargetConsumptionResult, got {type(consumed).__name__}",
        )
    payload = consumed.to_dict()
    receipt_payload = dict(payload.get("consumption_receipt", {}) or {})
    unavailable_payload = dict(payload.get("unavailable_signal", {}) or {})
    recovery_request_payload = dict(payload.get("recovery_request", {}) or {})
    outcome = "success" if consumed.ok else "failure"
    detail = consumed.detail or consumed.error_code or outcome
    ctx.data_outputs[ctx.current] = {
        "result": deepcopy(payload),
        "consumption_receipt": receipt_payload,
        "target_unavailable_signal": unavailable_payload,
        "recovery_request": recovery_request_payload,
        "ok": consumed.ok,
        "error_code": consumed.error_code,
        "real_input": False,
        "shell_enabled": False,
    }
    if receipt_payload:
        ctx.target_consumption_receipts.append(deepcopy(receipt_payload))
    if unavailable_payload:
        ctx.target_unavailable_signals.append(deepcopy(unavailable_payload))
    if recovery_request_payload:
        ctx.target_recovery_requests.append(deepcopy(recovery_request_payload))
    ctx.logs.append(f"[DESKTOP_TARGET_CONSUME] {ctx.current} outcome={outcome} {detail}")
    ctx.emit_runtime_event(
        "desktop_target_consumed" if consumed.ok else "desktop_target_consumption_failed",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=outcome,
        invocation_id=str(invocation_id or ""),
        binding_id=str(receipt_payload.get("binding_id", "") or ""),
        target_identity=str(receipt_payload.get("target_identity", "") or ""),
        generation=int(receipt_payload.get("generation", 0) or 0),
        target_unavailable=bool(unavailable_payload),
        **{key: receipt_payload[key] for key in (
            "target_handoff_generation", "hwnd", "previous_input_release_confirmed", "foreground_verified",
        ) if key in receipt_payload},
        real_input=False,
        shell_enabled=False,
        runner_owned=True,
    )
    return _StepResult(outcome=outcome, detail=detail)


def desktop_recover_target(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    unavailable_payload = _resolve_bound_value(
        node, "target_unavailable_signal", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    recovery_request_payload = _resolve_bound_value(
        node, "recovery_request", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    operator_profile, operator_profile_resource_id = _resource_value_for_binding(
        ctx.plan, node, "operator_profile"
    )
    invocation_id = ctx.capability_invocation_lifecycle.active_invocation_id_for(node)
    if ctx.desktop_operator_recovery_resolver is None:
        recovered = DesktopTargetRecoveryResult(
            False,
            error_code="DESKTOP_OPERATOR_RECOVERY_RESOLVER_UNAVAILABLE",
            detail="host-owned recovery resolver is unavailable",
        )
    else:
        try:
            recovered = ctx.desktop_operator_recovery_resolver(
                deepcopy(unavailable_payload) if isinstance(unavailable_payload, dict) else {},
                deepcopy(recovery_request_payload) if isinstance(recovery_request_payload, dict) else {},
                deepcopy(operator_profile) if isinstance(operator_profile, dict) else {},
                str(ctx.control.run_id or ""),
                str(invocation_id or ""),
                ctx.current,
            )
        except Exception as exc:
            recovered = DesktopTargetRecoveryResult(
                False,
                error_code="DESKTOP_OPERATOR_RECOVERY_EXCEPTION",
                detail=f"{type(exc).__name__}: {exc}",
            )
    if not isinstance(recovered, DesktopTargetRecoveryResult):
        recovered = DesktopTargetRecoveryResult(
            False,
            error_code="DESKTOP_OPERATOR_RECOVERY_RESULT_INVALID",
            detail=f"recovery resolver must return DesktopTargetRecoveryResult, got {type(recovered).__name__}",
        )
    payload = recovered.to_dict()
    binding_payload = dict(payload.get("binding", {}) or {})
    ready_payload = dict(payload.get("ready_receipt", {}) or {})
    health_payload = dict(payload.get("health_snapshot", {}) or {})
    recovery_receipt_payload = dict(payload.get("recovery_receipt", {}) or {})
    outcome = "success" if recovered.ok else "failure"
    detail = recovered.detail or recovered.error_code or outcome
    ctx.data_outputs[ctx.current] = {
        "result": deepcopy(payload),
        "resolved_binding": binding_payload,
        "ready_receipt": ready_payload,
        "health_snapshot": health_payload,
        "recovery_completed_receipt": recovery_receipt_payload,
        "ok": recovered.ok,
        "error_code": recovered.error_code,
        "operator_profile_resource_id": operator_profile_resource_id,
        "real_input": False,
        "shell_enabled": False,
    }
    ctx.desktop_target_recoveries.append(deepcopy(payload))
    if binding_payload:
        ctx.resolved_target_bindings.append(deepcopy(binding_payload))
    if ready_payload:
        ctx.target_ready_receipts.append(deepcopy(ready_payload))
    if health_payload:
        ctx.target_health_snapshots.append(deepcopy(health_payload))
    if recovery_receipt_payload:
        ctx.target_recovery_receipts.append(deepcopy(recovery_receipt_payload))
    ctx.logs.append(f"[DESKTOP_TARGET_RECOVER] {ctx.current} outcome={outcome} {detail}")
    ctx.emit_runtime_event(
        "desktop_target_recovered" if recovered.ok else "desktop_target_recovery_failed",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=outcome,
        invocation_id=str(invocation_id or ""),
        previous_binding_id=str(recovery_receipt_payload.get("previous_binding_id", "") or ""),
        new_binding_id=str(recovery_receipt_payload.get("new_binding_id", "") or ""),
        new_generation=int(recovery_receipt_payload.get("new_generation", 0) or 0),
        real_input=False,
        shell_enabled=False,
        runner_owned=True,
    )
    return _StepResult(outcome=outcome, detail=detail)


def desktop_confirm_recovery(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    recovery_receipt_payload = _resolve_bound_value(
        node, "recovery_completed_receipt", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    consumption_receipt_payload = _resolve_bound_value(
        node, "target_consumption_receipt", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if ctx.desktop_recovery_confirmer is None:
        confirmation = DesktopRecoveryConfirmationResult(
            False,
            error_code="DESKTOP_RECOVERY_CONFIRMER_UNAVAILABLE",
            detail="host-owned recovery confirmer is unavailable",
        )
    else:
        try:
            confirmation = ctx.desktop_recovery_confirmer(
                deepcopy(recovery_receipt_payload) if isinstance(recovery_receipt_payload, dict) else {},
                deepcopy(consumption_receipt_payload) if isinstance(consumption_receipt_payload, dict) else {},
            )
        except Exception as exc:
            confirmation = DesktopRecoveryConfirmationResult(
                False,
                error_code="DESKTOP_RECOVERY_CONFIRMATION_EXCEPTION",
                detail=f"{type(exc).__name__}: {exc}",
            )
    if not isinstance(confirmation, DesktopRecoveryConfirmationResult):
        confirmation = DesktopRecoveryConfirmationResult(
            False,
            error_code="DESKTOP_RECOVERY_CONFIRMATION_RESULT_INVALID",
            detail=f"confirmer must return DesktopRecoveryConfirmationResult, got {type(confirmation).__name__}",
        )
    payload = confirmation.to_dict()
    outcome = "success" if confirmation.ok else "failure"
    detail = confirmation.detail or confirmation.error_code or outcome
    ctx.data_outputs[ctx.current] = {
        "result": deepcopy(payload),
        "ok": confirmation.ok,
        "previous_binding_id": confirmation.previous_binding_id,
        "new_binding_id": confirmation.new_binding_id,
        "new_generation": confirmation.new_generation,
        "error_code": confirmation.error_code,
        "real_input": False,
        "shell_enabled": False,
    }
    ctx.desktop_recovery_confirmations.append(deepcopy(payload))
    ctx.logs.append(f"[DESKTOP_RECOVERY_CONFIRM] {ctx.current} outcome={outcome} {detail}")
    ctx.emit_runtime_event(
        "desktop_target_recovery_confirmed" if confirmation.ok else "desktop_target_recovery_confirmation_failed",
        node_id=ctx.current,
        detail=detail,
        state=str(ctx.control.state),
        outcome=outcome,
        previous_binding_id=confirmation.previous_binding_id,
        new_binding_id=confirmation.new_binding_id,
        new_generation=confirmation.new_generation,
        real_input=False,
        shell_enabled=False,
        runner_owned=True,
    )
    return _StepResult(outcome=outcome, detail=detail)


def target_from_scene_state(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    outcome = "success"
    scene_state = _resolve_bound_value(node, "scene_state", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    exact_proof = {}
    expected_target_id = str(node.params.get("expected_target_id", "") or "").strip()
    path = str(node.params.get("navigation_path", "navigation.target_position") or "navigation.target_position")
    reference = None
    if path == "navigation.target_position" and isinstance(scene_state, dict):
        # A data edge can still name the selection made before a later observation.
        # Use execution order (including failed observations), never the last success
        # of a failed source or the order of nodes in the saved document.
        positions = ctx.observation_trace_positions
        latest = max(positions, key=positions.get, default=None)
        if latest is not None and latest != node.input_bindings["scene_state"].source_node:
            reference = scene_state
            expected_target_id = expected_target_id or str(reference.get("navigation", {}).get("target_id") or "")
            observed = ctx.data_outputs[latest]
            scene_state = observed["scene_state"] if observed["result"]["ok"] else {}
    navigation = (
        dict(scene_state.get("navigation", {}) or {})
        if isinstance(scene_state, dict)
        else {}
    )
    visible = bool(navigation.get("target_visible", False))
    require_visible = bool(node.params.get("require_visible", True))
    require_fresh = bool(node.params.get("require_fresh", True))
    current_target_id = str(navigation.get("target_id", "") or "").strip()
    target_track_id_selected = str(navigation.get("target_track_id", "") or "")
    perception = scene_state.get("perception", {}) if isinstance(scene_state, dict) else {}
    tracked_target = (path == "navigation.target_position" and target_track_id_selected and any(
        row.get("role") == "target" and row.get("track_id") == target_track_id_selected
        for row in perception.get("temporal_scene_state", {}).get("current_entities", ())
    ))
    if (reference is not None or tracked_target or node.params.get("require_exact_entity_evidence", False)
            or perception.get("observation_manifest", {}).get("sources")):
        from automation_studio.output_dispatch_final_admission import inspect_scene_target_evidence
        exact_proof = inspect_scene_target_evidence(
            scene_state if isinstance(scene_state, dict) else {},
            now_ms=ctx.observation_monotonic() * 1000,
            expected_target_id=expected_target_id if path == "navigation.target_position" else "",
            reference_scene=reference,
        )
    evidence_ids_selected = list(navigation.get("evidence_ids", []) or [])
    target_identity_matches = (
        not expected_target_id or current_target_id == expected_target_id
    )
    found, position = _resolve_dotted_mapping_path(scene_state, path) if isinstance(scene_state, dict) else (False, None)
    if (
        expected_target_id
        and path == "navigation.target_position"
        and isinstance(scene_state, dict)
    ):
        # Clicking-the-Past contract: when historical context supplies
        # target identity (expected_target_id), re-ground coordinates
        # strictly on the current frame's matching visible entity even
        # if list reordering promoted another entity into navigation.target_id.
        current_frame_id = str(scene_state.get("frame_id", "") or "")
        matched_entities = [
            item
            for item in list(scene_state.get("entities", []) or [])
            if isinstance(item, Mapping)
            and str(item.get("role", "") or "") == "target"
            and str(item.get("entity_id", "") or "").strip() == expected_target_id
        ]
        if len(matched_entities) == 1:
            entity = dict(matched_entities[0])
            entity_pos = entity.get("position")
            entity_last_seen = str(entity.get("last_seen_frame_id", "") or "")
            entity_current = (
                entity.get("visible") is True
                and int(entity.get("missing_frames", 0) or 0) == 0
                and (not current_frame_id or not entity_last_seen or entity_last_seen == current_frame_id)
            )
            position = dict(entity_pos) if isinstance(entity_pos, Mapping) else None
            found = isinstance(position, dict) and "x" in position and "y" in position
            visible = bool(entity_current and found)
            current_target_id = expected_target_id
            target_track_id_selected = str(entity.get("track_id", "") or "")
            evidence_ids_selected = list(entity.get("evidence_ids", []) or [])
            target_identity_matches = True
        elif current_target_id != expected_target_id or len(matched_entities) > 1:
            found = False
            position = None
            visible = False
            target_identity_matches = False
    fresh = bool(isinstance(scene_state, dict) and scene_state.get("fresh") is True)
    if not isinstance(position, dict) or "x" not in position or "y" not in position:
        found = False
    if (
        not isinstance(scene_state, dict)
        or not found
        or (require_visible and not visible)
        or (require_fresh and not fresh)
        or not target_identity_matches
        or (exact_proof and not exact_proof['ok'])
    ):
        outcome = "failure"
        ctx.action_targets.pop(ctx.current, None)
        ctx.data_outputs[ctx.current] = {
            "target": None,
            "result": None,
            "x": None,
            "y": None,
            "visible": visible,
            "fresh": fresh,
            "path_found": found,
            "expected_target_id": expected_target_id,
            "current_target_id": current_target_id,
            "target_identity_matches": target_identity_matches,
            "entity_evidence_admission": exact_proof,
        }
        detail = (
            f"dynamic target unavailable path={path!r} found={found} "
            f"visible={visible} fresh={fresh} expected_target_id={expected_target_id!r} "
            f"current_target_id={current_target_id!r}"
        )
        ctx.logs.append(f"[TARGET] {ctx.current} from_scene_state {detail}")
    else:
        x = float(position.get("x", 0) or 0) + int(node.params.get("offset_x", 0) or 0)
        y = float(position.get("y", 0) or 0) + int(node.params.get("offset_y", 0) or 0)
        coordinate_space = str(scene_state.get("coordinate_space", "screen") or "screen")
        frame_manifest = dict(perception.get("frame_manifest", {}) or {})
        frame_metadata = dict(frame_manifest.get("metadata", {}) or {})
        source_frame_captured_at = frame_manifest.get("captured_at_monotonic")
        target_id_for_metadata = current_target_id or str(navigation.get("target_id", "") or "")
        target_track_id_for_metadata = target_track_id_selected or str(navigation.get("target_track_id", "") or "")
        try:
            source_frame_age_at_target_build_ms = max(
                0.0,
                (ctx.observation_monotonic() - float(source_frame_captured_at)) * 1000.0,
            ) if source_frame_captured_at is not None else None
        except (TypeError, ValueError):
            source_frame_age_at_target_build_ms = None
        action_target_build_started_ns = time.perf_counter_ns()
        target = _make_action_target(
            node_id=ctx.current,
            x=x,
            y=y,
            coordinate_space=coordinate_space,
            source_kind="scene_state_dynamic_target",
            source_node=ctx.current,
            source_port="scene_state",
            metadata={
                "run_id": str(ctx.control.run_id),
                "frame_id": str(scene_state.get("frame_id", "") or ""),
                "source_frame_id": str(frame_manifest.get("frame_id", scene_state.get("frame_id", "")) or ""),
                "source_frame_captured_at_monotonic": source_frame_captured_at,
                "source_frame_age_at_target_build_ms": source_frame_age_at_target_build_ms,
                "source_generation": int(frame_manifest.get("source_generation", frame_metadata.get("source_generation", 0)) or 0),
                "backend_generation": int(frame_manifest.get("backend_generation", frame_metadata.get("backend_generation", 0)) or 0),
                "device_generation": int(frame_manifest.get("device_generation", frame_metadata.get("device_generation", 0)) or 0),
                "window_generation": int(frame_manifest.get("window_generation", frame_metadata.get("window_generation", 0)) or 0),
                "materialization_id": str(frame_manifest.get("materialization_id", frame_metadata.get("materialization_id", "")) or ""),
                "source_coordinate_space": str(frame_manifest.get("coordinate_space", coordinate_space) or coordinate_space),
                "scene_observed_at_ms": scene_state.get("observed_at_ms"),
                "scene_expires_at_ms": scene_state.get("expires_at_ms"),
                "evidence_ids": list(evidence_ids_selected),
                "target_id": target_id_for_metadata,
                "target_track_id": target_track_id_for_metadata,
                "expected_target_id": expected_target_id,
                "target_identity_matches": target_identity_matches,
                "fresh": fresh,
                "dynamic": True,
                "scene_state_path": path,
            },
        )
        target_metadata = dict(target.get("metadata", {}) or {})
        if "execution_scope_geometry" in frame_metadata:
            target_metadata["source_frame_manifest"] = {
                "capture_region": frame_manifest["capture_region"],
                "metadata": {
                    key: value for key, value in frame_metadata.items()
                    if key == "execution_scope_geometry" or key.startswith("target_handoff_")
                },
            }
        if not frame_manifest and perception.get('observation_manifest', {}).get('sources'):
            from automation_studio.intent_arbiter import scene_identity_from_scene_state
            for key in ('frame_id','source_frame_id','source_frame_captured_at_monotonic',
                        'source_frame_age_at_target_build_ms','source_generation','backend_generation',
                        'device_generation','window_generation'):
                target_metadata.pop(key, None)
            target_metadata.update(scene_identity_from_scene_state(scene_state))
        if exact_proof:
            from automation_studio.output_dispatch_final_admission import scene_target_final_admission_policy
            target_metadata.update(target_identity=exact_proof.get('target_identity',target_track_id_for_metadata),target_entity_id=target_id_for_metadata,
                target_reference_kind='entity',entity_evidence_admission=exact_proof,
                dispatch_final_admission=scene_target_final_admission_policy(scene_state,exact_proof,
                    max_age_ms=int(node.params.get('max_issue_source_frame_age_ms',500))))
        target_metadata["action_target_build_ms"] = max(
            0.0, (time.perf_counter_ns() - action_target_build_started_ns) / 1_000_000.0
        )
        target["metadata"] = target_metadata
        ctx.action_targets[ctx.current] = dict(target)
        ctx.data_outputs[ctx.current] = {
            "target": dict(target),
            "result": dict(target),
            "x": target["x"],
            "y": target["y"],
            "visible": visible,
            "fresh": fresh,
            "expected_target_id": expected_target_id,
            "current_target_id": current_target_id,
            "target_identity_matches": target_identity_matches,
        }
        detail = f"target=({target['x']},{target['y']}) space={target['coordinate_space']} frame={scene_state.get('frame_id', '-')}"
        ctx.logs.append(f"[TARGET] {ctx.current} from_scene_state {detail}")
    return _StepResult(outcome=outcome, detail=detail)


def target_tactical_group_from_scene_state(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    outcome = "success"
    from automation_studio.semantic_navigation_target import (
        evaluate_tactical_engagement,
        resolve_directional_anchor_offset,
        resolve_entity_group_selection,
        resolve_single_scout_unit,
    )
    scene_state = _resolve_bound_value(node, "scene_state", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    mode_param = str(node.params.get("mode", "tactical_engagement") or "tactical_engagement")
    require_fresh = bool(node.params.get("require_fresh", True))
    fresh = bool(isinstance(scene_state, dict) and scene_state.get("fresh") is True)
    bounds_w = int(node.params.get("bounds_width", 0) or 0)
    bounds_h = int(node.params.get("bounds_height", 0) or 0)
    bounds = (
        {
            "x": float(node.params.get("bounds_x", 0) or 0),
            "y": float(node.params.get("bounds_y", 0) or 0),
            "width": float(bounds_w),
            "height": float(bounds_h),
        }
        if bounds_w > 0 and bounds_h > 0
        else None
    )
    cluster_r = float(node.params.get("max_cluster_radius_px", 0.0) or 0.0)
    max_cluster = cluster_r if cluster_r > 0.0 else None
    anchor_x = int(node.params.get("retreat_anchor_x", -1))
    anchor_y = int(node.params.get("retreat_anchor_y", -1))
    retreat_anchor = {"x": float(anchor_x), "y": float(anchor_y)} if anchor_x >= 0 and anchor_y >= 0 else None

    if not isinstance(scene_state, dict) or (require_fresh and not fresh):
        outcome = "failure"
        ctx.action_targets.pop(ctx.current, None)
        ctx.data_outputs[ctx.current] = {
            "from_target": None,
            "to_target": None,
            "order_target": None,
            "decision": "SCENE_NOT_FRESH",
            "member_count": 0,
            "power_ratio": 0.0,
            "fresh": fresh,
        }
        detail = f"tactical group unavailable mode={mode_param} fresh={fresh}"
        ctx.logs.append(f"[TARGET] {ctx.current} tactical_group_from_scene_state {detail}")
    else:
        if mode_param == "group_select_only":
            group_res = resolve_entity_group_selection(
                scene_state,
                target_role=str(node.params.get("friendly_role", "ally") or "ally"),
                entity_selector=str(node.params.get("friendly_selector", "") or ""),
                max_cluster_radius_px=max_cluster,
                bounds=bounds,
                box_padding_px=float(node.params.get("box_padding_px", 12.0) or 12.0),
                require_fresh_entity=require_fresh,
            )
            plan_ok = bool(group_res.get("ok"))
            decision_name = "GROUP_SELECTED" if plan_ok else str(group_res.get("status", "NO_GROUP_MEMBERS"))
            member_count = int(group_res.get("member_count", 0) or 0)
            power_ratio = 0.0
            raw_from = group_res.get("from_target")
            raw_to = group_res.get("to_target")
            order_pt = retreat_anchor or group_res.get("centroid")
            raw_order = (
                {"x": int(round(order_pt["x"])), "y": int(round(order_pt["y"])), "metadata": {"target_kind": "group_order"}}
                if plan_ok and isinstance(order_pt, dict)
                else None
            )
            plan_reason = str(group_res.get("reason", ""))
        elif mode_param == "single_scout_unit":
            scout_res = resolve_single_scout_unit(
                scene_state,
                target_role=str(node.params.get("friendly_role", "ally") or "ally"),
                entity_selector=str(node.params.get("friendly_selector", "") or ""),
                scout_rule=str(node.params.get("scout_rule", "closest_to_destination") or "closest_to_destination"),
                scout_destination=retreat_anchor,
                bounds=bounds,
                box_padding_px=float(node.params.get("box_padding_px", 10.0) or 10.0),
                require_fresh_entity=require_fresh,
            )
            plan_ok = bool(scout_res.get("ok"))
            decision_name = str(scout_res.get("decision", "NO_FRIENDLY_UNITS"))
            member_count = int(scout_res.get("member_count", 0) or 0)
            power_ratio = 0.0
            raw_from = scout_res.get("from_target")
            raw_to = scout_res.get("to_target")
            raw_order = scout_res.get("order_target")
            plan_reason = str(scout_res.get("reason", ""))
        elif mode_param == "directional_anchor_offset":
            offset_res = resolve_directional_anchor_offset(
                scene_state,
                anchor_role=str(node.params.get("friendly_role", "building") or "building"),
                anchor_selector=str(node.params.get("friendly_selector", "") or ""),
                anchor_position=retreat_anchor,
                threat_role=str(node.params.get("enemy_role", "enemy") or "enemy"),
                threat_selector=str(node.params.get("enemy_selector", "") or ""),
                offset_distance_px=float(node.params.get("offset_distance_px", 140.0) or 140.0),
                offset_mode=str(node.params.get("offset_mode", "toward_threat") or "toward_threat"),
                clearance_px=float(node.params.get("clearance_px", 24.0) or 24.0),
                bounds=bounds,
                require_fresh_entity=require_fresh,
            )
            plan_ok = bool(offset_res.get("ok"))
            decision_name = str(offset_res.get("decision", "NO_CLEAR_PLACEMENT_POINT"))
            member_count = 1 if plan_ok else 0
            power_ratio = 0.0
            raw_from = offset_res.get("from_target")
            raw_to = offset_res.get("to_target")
            raw_order = offset_res.get("order_target")
            plan_reason = str(offset_res.get("reason", ""))
        else:
            plan_res = evaluate_tactical_engagement(
                scene_state,
                friendly_role=str(node.params.get("friendly_role", "ally") or "ally"),
                enemy_role=str(node.params.get("enemy_role", "enemy") or "enemy"),
                friendly_selector=str(node.params.get("friendly_selector", "") or ""),
                enemy_selector=str(node.params.get("enemy_selector", "") or ""),
                focus_rule=str(node.params.get("focus_rule", "highest_threat") or "highest_threat"),
                retreat_anchor=retreat_anchor,
                retreat_hp_ratio=float(node.params.get("retreat_hp_ratio", 0.35) or 0.35),
                retreat_power_ratio=float(node.params.get("retreat_power_ratio", 0.65) or 0.65),
                retreat_distance_px=float(node.params.get("retreat_distance_px", 160.0) or 160.0),
                max_cluster_radius_px=max_cluster,
                bounds=bounds,
                box_padding_px=float(node.params.get("box_padding_px", 12.0) or 12.0),
                require_fresh_entity=require_fresh,
            )
            plan_ok = bool(plan_res.get("ok"))
            decision_name = str(plan_res.get("decision", "NO_ENGAGEMENT_TARGET"))
            sel_group = plan_res.get("selection_group") if isinstance(plan_res.get("selection_group"), dict) else {}
            member_count = int(sel_group.get("member_count", 0) or 0)
            power_ratio = float(plan_res.get("power_ratio", 0.0) or 0.0)
            raw_from = plan_res.get("from_target")
            raw_to = plan_res.get("to_target")
            raw_order = plan_res.get("order_target")
            plan_reason = str(plan_res.get("reason", ""))

        if not plan_ok or not isinstance(raw_from, dict) or not isinstance(raw_to, dict) or not isinstance(raw_order, dict):
            outcome = "failure"
            ctx.action_targets.pop(ctx.current, None)
            ctx.data_outputs[ctx.current] = {
                "from_target": None,
                "to_target": None,
                "order_target": None,
                "decision": decision_name,
                "member_count": member_count,
                "power_ratio": power_ratio,
                "reason": plan_reason,
                "fresh": fresh,
            }
            detail = f"tactical group failed decision={decision_name} reason={plan_reason}"
            ctx.logs.append(f"[TARGET] {ctx.current} tactical_group_from_scene_state {detail}")
        else:
            coordinate_space = str(scene_state.get("coordinate_space", "window_client") or "window_client")
            perception = dict(scene_state.get("perception", {}) or {})
            frame_manifest = dict(perception.get("frame_manifest", {}) or {})
            shared_meta: dict[str, Any] = {
                "run_id": str(ctx.control.run_id),
                "scene_observed_at_ms": scene_state.get("observed_at_ms"),
                "scene_expires_at_ms": scene_state.get("expires_at_ms"),
                "fresh": fresh,
                "dynamic": True,
                "tactical_decision": decision_name,
                "member_count": member_count,
            }
            if not frame_manifest and perception.get("observation_manifest", {}).get("sources"):
                from automation_studio.intent_arbiter import scene_identity_from_scene_state
                shared_meta.update(scene_identity_from_scene_state(scene_state))

            def _wrap_tactical_target(raw_t: dict[str, Any], port_name: str) -> dict[str, Any]:
                extra = dict(raw_t.get("metadata", {}) or {})
                return _make_action_target(
                    node_id=ctx.current,
                    x=float(raw_t["x"]),
                    y=float(raw_t["y"]),
                    coordinate_space=coordinate_space,
                    source_kind="scene_state_tactical_group",
                    source_node=ctx.current,
                    source_port=port_name,
                    metadata={**shared_meta, **extra},
                )

            from_t = _wrap_tactical_target(raw_from, "from_target")
            to_t = _wrap_tactical_target(raw_to, "to_target")
            order_t = _wrap_tactical_target(raw_order, "order_target")
            ctx.action_targets[ctx.current] = dict(order_t)
            ctx.data_outputs[ctx.current] = {
                "from_target": dict(from_t),
                "to_target": dict(to_t),
                "order_target": dict(order_t),
                "decision": decision_name,
                "member_count": member_count,
                "power_ratio": power_ratio,
                "fresh": fresh,
            }
            detail = (
                f"decision={decision_name} members={member_count} "
                f"drag=({from_t['x']},{from_t['y']})->({to_t['x']},{to_t['y']}) "
                f"order=({order_t['x']},{order_t['y']}) space={coordinate_space}"
            )
            ctx.logs.append(f"[TARGET] {ctx.current} tactical_group_from_scene_state {detail}")
    return _StepResult(outcome=outcome, detail=detail)


def target_hazard_evasion_from_scene_state(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    from automation_studio.semantic_navigation_target import evaluate_boss_mechanic_evasion

    scene_state = _resolve_bound_value(node, "scene_state", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    require_fresh = bool(node.params.get("require_fresh", True))
    freshness = project_scene_state_age_validity(scene_state, now_ms=ctx.runner_owned_now_ms(node)[0])
    bounds_w = int(node.params.get("bounds_width", 0) or 0)
    bounds_h = int(node.params.get("bounds_height", 0) or 0)
    bounds = (
        {
            "x": float(node.params.get("bounds_x", 0) or 0),
            "y": float(node.params.get("bounds_y", 0) or 0),
            "width": float(bounds_w),
            "height": float(bounds_h),
        }
        if bounds_w > 0 and bounds_h > 0
        else None
    )
    if not freshness.is_current:
        outcome = "failure"
        ctx.action_targets.pop(ctx.current, None)
        ctx.data_outputs[ctx.current] = {
            "evasion_target": None,
            "boss_target": None,
            "decision": "SCENE_NOT_FRESH",
            "escape_key": "",
            "escape_direction": "",
            "in_hazard": False,
            "jump_required": False,
            "safe_to_attack": False,
            "hazard_count": 0,
        }
        detail = f"hazard evasion unavailable: {freshness.reason}"
        ctx.logs.append(f"[TARGET] {ctx.current} hazard_evasion_from_scene_state {detail}")
    else:
        plan_res = evaluate_boss_mechanic_evasion(
            scene_state,
            player_role=str(node.params.get("player_role", "player") or "player"),
            hazard_role=str(node.params.get("hazard_role", "hazard") or "hazard"),
            telegraph_role=str(node.params.get("telegraph_role", "telegraph") or "telegraph"),
            telegraph_fact_path=str(node.params.get("telegraph_fact_path", "facts.boss.jump_telegraph") or ""),
            boss_role=str(node.params.get("boss_role", "boss") or "boss"),
            safety_margin_px=float(node.params.get("safety_margin_px", 28.0)),
            escape_step_px=float(node.params.get("escape_step_px", 135.0) or 135.0),
            up_key=str(node.params.get("up_key", "w") or "w"),
            down_key=str(node.params.get("down_key", "s") or "s"),
            left_key=str(node.params.get("left_key", "a") or "a"),
            right_key=str(node.params.get("right_key", "d") or "d"),
            bounds=bounds,
            require_fresh=require_fresh,
        )
        if not plan_res.get("ok"):
            outcome = "failure"
            ctx.action_targets.pop(ctx.current, None)
            ctx.data_outputs[ctx.current] = {
                "evasion_target": None,
                "boss_target": None,
                "decision": str(plan_res.get("decision", "FAILURE")),
                "escape_key": "",
                "escape_direction": "",
                "in_hazard": False,
                "jump_required": False,
                "safe_to_attack": False,
                "hazard_count": 0,
            }
            detail = f"hazard evasion failed: {plan_res.get('decision')} ({plan_res.get('reason')})"
            ctx.logs.append(f"[TARGET] {ctx.current} hazard_evasion_from_scene_state {detail}")
        else:
            decision_name = str(plan_res["decision"])
            outcome = {
                "JUMP_TELEGRAPH": "jump_telegraph",
                "EVADE_HAZARD": "evade_hazard",
                "SAFE_WINDOW": "safe_window",
            }.get(decision_name, "failure")
            coordinate_space = str(scene_state.get("coordinate_space") or "window_client")
            shared_meta = {
                "source_scene_ref": str(plan_res.get("source_scene_ref") or ""),
                "source_frame_id": scene_state.get("frame_id", ""),
                "observed_at_ms": scene_state.get("observed_at_ms", 0),
                "decision": decision_name,
            }
            raw_ev = plan_res.get("evasion_target")
            ev_target = (
                _make_action_target(
                    node_id=ctx.current,
                    x=float(raw_ev["x"]),
                    y=float(raw_ev["y"]),
                    coordinate_space=coordinate_space,
                    source_kind="scene_state_hazard_evasion",
                    source_node=ctx.current,
                    source_port="evasion_target",
                    metadata={**shared_meta, **dict(raw_ev.get("metadata") or {})},
                )
                if isinstance(raw_ev, dict) else None
            )
            raw_boss = plan_res.get("boss_target")
            boss_target = (
                _make_action_target(
                    node_id=ctx.current,
                    x=float(raw_boss["x"]),
                    y=float(raw_boss["y"]),
                    coordinate_space=coordinate_space,
                    source_kind="scene_state_boss_target",
                    source_node=ctx.current,
                    source_port="boss_target",
                    metadata={**shared_meta, **dict(raw_boss.get("metadata") or {})},
                )
                if isinstance(raw_boss, dict) else None
            )
            if ev_target is not None:
                ctx.action_targets[ctx.current] = dict(ev_target)
            else:
                ctx.action_targets.pop(ctx.current, None)
            ctx.data_outputs[ctx.current] = {
                "evasion_target": dict(ev_target) if ev_target is not None else None,
                "boss_target": dict(boss_target) if boss_target is not None else None,
                "decision": decision_name,
                "escape_key": str(plan_res.get("escape_key") or ""),
                "escape_direction": str(plan_res.get("escape_direction") or ""),
                "in_hazard": bool(plan_res.get("in_hazard")),
                "jump_required": bool(plan_res.get("jump_required")),
                "safe_to_attack": bool(plan_res.get("safe_to_attack")),
                "hazard_count": int(plan_res.get("hazard_count") or 0),
            }
            detail = (
                f"decision={decision_name} dir={plan_res.get('escape_direction') or '-'} "
                f"key={plan_res.get('escape_key') or '-'} hazards={plan_res.get('hazard_count', 0)}"
            )
            ctx.logs.append(f"[TARGET] {ctx.current} hazard_evasion_from_scene_state {detail}")
    return _StepResult(outcome=outcome, detail=detail)


def target_point(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    x = node.params.get("x", 0)
    y = node.params.get("y", 0)
    coordinate_space = str(node.params.get("coordinate_space", "screen"))
    target = _make_action_target(
        node_id=ctx.current,
        x=x,
        y=y,
        coordinate_space=coordinate_space,
        source_kind="manual_point",
        source_node=ctx.current,
        metadata={"source_label": str(node.params.get("source_label", "manual_point"))},
    )
    ctx.action_targets[ctx.current] = dict(target)
    ctx.data_outputs[ctx.current] = {"target": dict(target), "result": dict(target), "x": target["x"], "y": target["y"]}
    detail = f"target=({target['x']},{target['y']}) space={target['coordinate_space']} source=manual_point"
    ctx.logs.append(f"[TARGET] {ctx.current} point {detail}")
    return _StepResult(detail=detail)


def target_from_resource_point(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    value, resource_id = _resolve_resource_value(ctx.plan, node, "point")
    if value is None:
        x = node.params.get("fallback_x", 0)
        y = node.params.get("fallback_y", 0)
        coordinate_space = str(node.params.get("fallback_coordinate_space", "screen"))
        source_kind = "fallback_point"
        metadata = {"missing_resource_id": resource_id}
    else:
        x = value.get("x", 0)
        y = value.get("y", 0)
        coordinate_space = str(value.get("coordinate_space", value.get("space", node.params.get("fallback_coordinate_space", "screen"))))
        source_kind = "resource_point"
        metadata = {"resource_id": resource_id, "resource_value": value}
    x = int(float(x or 0)) + int(node.params.get("offset_x", 0) or 0)
    y = int(float(y or 0)) + int(node.params.get("offset_y", 0) or 0)
    target = _make_action_target(
        node_id=ctx.current,
        x=x,
        y=y,
        coordinate_space=coordinate_space,
        source_kind=source_kind,
        source_node=resource_id or ctx.current,
        source_port="point",
        metadata=metadata,
    )
    ctx.action_targets[ctx.current] = dict(target)
    ctx.data_outputs[ctx.current] = {"target": dict(target), "result": dict(target), "x": target["x"], "y": target["y"]}
    detail = f"target=({target['x']},{target['y']}) space={target['coordinate_space']} source={source_kind}"
    ctx.logs.append(f"[TARGET] {ctx.current} from_resource_point {detail}")
    return _StepResult(detail=detail)


def target_from_structured_geometry(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    outcome = "success"
    record = _resolve_bound_value(
        node, "record", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    evidence = _resolve_bound_value(
        node, "evidence", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    error_code = ""
    detail = ""
    geometry_kind = str(node.params.get("geometry_kind", "auto") or "auto").strip().lower()
    geometry_path = str(node.params.get("geometry_path", "box") or "").strip()
    geometry_path_label = geometry_path if geometry_path else "<root>"
    require_evidence = bool(node.params.get("require_evidence", False))
    require_evidence_match = bool(node.params.get("require_evidence_match", True))
    max_issue_source_frame_age_ms = max(
        0.0, float(node.params.get("max_issue_source_frame_age_ms", 0) or 0)
    )

    if not isinstance(record, dict):
        error_code = "ACTION_TARGET_STRUCTURED_RECORD_REQUIRED"
        detail = "structured geometry target requires one runtime object record"
    else:
        found, geometry = resolve_structured_path(record, geometry_path)
        if not found or not isinstance(geometry, dict):
            error_code = "ACTION_TARGET_STRUCTURED_GEOMETRY_NOT_FOUND"
            detail = f"geometry_path={geometry_path_label} did not resolve to an object"
        elif require_evidence and not isinstance(evidence, dict):
            error_code = "ACTION_TARGET_STRUCTURED_EVIDENCE_REQUIRED"
            detail = "require_evidence=true but no RecognitionResult evidence is connected"
        elif (
            isinstance(evidence, dict)
            and require_evidence_match
            and not _as_bool(
                evidence.get("matched", evidence.get("hit", evidence.get("ok", False)))
            )
        ):
            error_code = "ACTION_TARGET_STRUCTURED_EVIDENCE_NOT_MATCHED"
            detail = "connected RecognitionResult evidence is not matched"
        elif max_issue_source_frame_age_ms > 0.0 and not isinstance(evidence, dict):
            error_code = "ACTION_TARGET_STRUCTURED_FRAME_LINEAGE_REQUIRED"
            detail = "max_issue_source_frame_age_ms requires connected RecognitionResult evidence"
        else:
            effective_kind = geometry_kind
            if effective_kind == "auto":
                effective_kind = (
                    "box"
                    if any(
                        key in geometry
                        for key in ("width", "height", "w", "h", "right", "bottom")
                    )
                    else "point"
                )
            if effective_kind not in {"point", "box"}:
                error_code = "ACTION_TARGET_STRUCTURED_GEOMETRY_KIND_INVALID"
                detail = f"unsupported geometry_kind={geometry_kind!r}"
            else:
                anchor = str(node.params.get("anchor", "center") or "center")
                if effective_kind == "box":
                    x, y, anchor_source = _recognition_anchor_xy(
                        {"box": dict(geometry)}, anchor
                    )
                else:
                    x, y = _target_xy({"point": dict(geometry)})
                    anchor_source = "point"

                if x is None or y is None:
                    error_code = "ACTION_TARGET_STRUCTURED_GEOMETRY_INVALID"
                    detail = (
                        f"{effective_kind} geometry at {geometry_path_label} "
                        "does not expose usable x/y bounds"
                    )
                else:
                    requested_space = str(
                        node.params.get("coordinate_space", "source") or "source"
                    )
                    coordinate_space = requested_space
                    if requested_space == "source":
                        if not isinstance(evidence, dict):
                            error_code = "ACTION_TARGET_STRUCTURED_SOURCE_SPACE_REQUIRES_EVIDENCE"
                            detail = (
                                "coordinate_space=source requires RecognitionResult evidence "
                                "to preserve upstream coordinate-space authority"
                            )
                        else:
                            coordinate_space = str(
                                evidence.get("coordinate_space", "") or ""
                            ).strip()
                            if not coordinate_space:
                                error_code = "ACTION_TARGET_STRUCTURED_COORDINATE_SPACE_MISSING"
                                detail = "connected evidence does not declare coordinate_space"

                    if not error_code:
                        x = int(float(x)) + int(node.params.get("offset_x", 0) or 0)
                        y = int(float(y)) + int(node.params.get("offset_y", 0) or 0)
                        record_bindings = _binding_list_for_port(node, "record")
                        record_binding = record_bindings[0] if record_bindings else None
                        record_source_node = (
                            str(record_binding.source_node)
                            if record_binding is not None
                            else ctx.current
                        )
                        record_source_port = (
                            str(record_binding.source_port)
                            if record_binding is not None
                            else "record"
                        )
                        evidence_meta = (
                            evidence.get("metadata")
                            if isinstance(evidence, dict)
                            and isinstance(evidence.get("metadata"), dict)
                            else {}
                        )
                        if isinstance(evidence, dict):
                            frame_lineage = _recognition_frame_lineage(evidence)
                        else:
                            frame_lineage = {
                                "frame_manifest": {},
                                "captured_at_monotonic": 0.0,
                                "scene_identity": {},
                                "lineage_present": False,
                            }
                        if (
                            max_issue_source_frame_age_ms > 0.0
                            and not bool(frame_lineage.get("lineage_present", False))
                        ):
                            error_code = "ACTION_TARGET_STRUCTURED_FRAME_LINEAGE_REQUIRED"
                            detail = (
                                "connected evidence has no usable frame lineage for "
                                "exact-issue source-age admission"
                            )
                        else:
                            scene_identity = dict(
                                frame_lineage.get("scene_identity", {}) or {}
                            )
                            target_metadata = {
                                "source_label": str(
                                    node.params.get("source_label", "structured_geometry")
                                    or "structured_geometry"
                                ),
                                "structured_geometry_path": geometry_path_label,
                                "structured_geometry_kind": effective_kind,
                                "structured_geometry": dict(geometry),
                                "anchor": anchor if effective_kind == "box" else "point",
                                "anchor_source": anchor_source,
                                "offset_x": int(node.params.get("offset_x", 0) or 0),
                                "offset_y": int(node.params.get("offset_y", 0) or 0),
                                "coordinate_space_v1": True,
                                "final_target": {
                                    "x": int(x),
                                    "y": int(y),
                                    "coordinate_space": coordinate_space,
                                },
                                "structured_record_source_node": record_source_node,
                                "structured_record_source_port": record_source_port,
                                "evidence_attached": isinstance(evidence, dict),
                                "evidence_origin": str(
                                    (
                                        evidence.get(
                                            "evidence_origin",
                                            evidence_meta.get("evidence_origin", ""),
                                        )
                                        if isinstance(evidence, dict)
                                        else ""
                                    )
                                    or ""
                                ),
                                "capture_source": (
                                    dict(evidence.get("capture_source", {}))
                                    if isinstance(evidence, dict)
                                    and isinstance(evidence.get("capture_source"), dict)
                                    else {}
                                ),
                                "source_region": (
                                    dict(evidence.get("source_region", {}))
                                    if isinstance(evidence, dict)
                                    and isinstance(evidence.get("source_region"), dict)
                                    else {}
                                ),
                                "source_frame_manifest": dict(
                                    frame_lineage.get("frame_manifest", {}) or {}
                                ),
                                "source_frame_captured_at_monotonic": float(
                                    frame_lineage.get("captured_at_monotonic", 0.0) or 0.0
                                ),
                                "frame_id": str(scene_identity.get("frame_id", "") or ""),
                                "materialization_id": str(
                                    scene_identity.get("materialization_id", "") or ""
                                ),
                                "source_generation": int(
                                    scene_identity.get("source_generation", 0) or 0
                                ),
                                "backend_generation": int(
                                    scene_identity.get("backend_generation", 0) or 0
                                ),
                                "device_generation": int(
                                    scene_identity.get("device_generation", 0) or 0
                                ),
                                "window_generation": int(
                                    scene_identity.get("window_generation", 0) or 0
                                ),
                                "max_dispatch_source_frame_age_ms": float(
                                    max_issue_source_frame_age_ms
                                ),
                                "fresh": bool(frame_lineage.get("lineage_present", False)),
                                "dynamic": True,
                                "target_reference_kind": "structured_geometry",
                            }
                            if isinstance(evidence, dict):
                                target_metadata["evidence"] = dict(evidence)
                            if max_issue_source_frame_age_ms > 0.0:
                                target_metadata["dispatch_final_admission"] = (
                                    _recognition_target_final_admission_policy(
                                        evidence,
                                        max_issue_source_frame_age_ms=max_issue_source_frame_age_ms,
                                        revalidate_position_on_newer_scene=False,
                                        max_target_revalidation_delta_px=0.0,
                                    )
                                )

                            target = _make_action_target(
                                node_id=ctx.current,
                                x=x,
                                y=y,
                                coordinate_space=coordinate_space,
                                source_kind="structured_geometry",
                                source_node=record_source_node,
                                source_port=record_source_port,
                                metadata=target_metadata,
                            )
                            ctx.action_targets[ctx.current] = dict(target)
                            ctx.data_outputs[ctx.current] = {
                                "target": dict(target),
                                "result": dict(target),
                                "x": target["x"],
                                "y": target["y"],
                                "geometry_kind": effective_kind,
                                "evidence_attached": isinstance(evidence, dict),
                                "error_code": "",
                                "capture_source": (
                                    dict(target.get("capture_source", {}))
                                    if isinstance(target.get("capture_source"), dict)
                                    else {}
                                ),
                                "source_region": (
                                    dict(target.get("source_region", {}))
                                    if isinstance(target.get("source_region"), dict)
                                    else {}
                                ),
                            }
                            detail = (
                                f"target=({target['x']},{target['y']}) "
                                f"space={target['coordinate_space']} "
                                f"geometry={effective_kind}:{geometry_path_label} "
                                f"evidence={isinstance(evidence, dict)}"
                            )
                            ctx.logs.append(
                                f"[TARGET] {ctx.current} from_structured_geometry {detail}"
                            )

    if error_code:
        outcome = "failure"
        ctx.data_outputs[ctx.current] = {
            "target": None,
            "result": None,
            "geometry_kind": geometry_kind,
            "evidence_attached": isinstance(evidence, dict),
            "error_code": error_code,
        }
        ctx.logs.append(
            f"[TARGET] {ctx.current} from_structured_geometry "
            f"error_code={error_code} {detail}"
        )
    return _StepResult(outcome=outcome, detail=detail)


def target_from_watcher_event(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    outcome = "success"
    recognition = _resolve_bound_value(node, "watcher_result", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    if not isinstance(recognition, dict):
        outcome = "failure"
        ctx.data_outputs[ctx.current] = {"event_found": False, "matched": False, "result": None}
        detail = "missing watcher_result input"
        ctx.logs.append(f"[TARGET] {ctx.current} from_watcher_event {detail}")
    else:
        recognition = dict(recognition)
        max_age_ms = int(node.params.get("max_age_ms", 0) or 0)
        if max_age_ms > 0:
            recognition = _apply_event_freshness_gate_to_recognition(
                recognition,
                _event_freshness_gate(recognition, max_age_ms=max_age_ms),
            )
        source_bindings = _binding_list_for_port(node, "watcher_result")
        source_binding = source_bindings[0] if source_bindings else None
        source_node = str(recognition.get("source_node", "") or (source_binding.source_node if source_binding else ctx.current))
        source_monitor_node = str(source_binding.source_node if source_binding is not None else "")
        recognition_metadata = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
        monitor_consumption = recognition.get("monitor_consumption") if isinstance(recognition.get("monitor_consumption"), dict) else recognition_metadata.get("monitor_consumption_v0_1", {})
        monitor_consumption = dict(monitor_consumption) if isinstance(monitor_consumption, dict) else {}
        if not source_monitor_node:
            source_monitor_node = str(monitor_consumption.get("monitor_node", "") or "")
        source_monitor_name = str(monitor_consumption.get("monitor_name", recognition_metadata.get("monitor_name", "")) or "")
        event_found = _watcher_event_found(recognition)
        matched = _as_bool(recognition.get("matched", recognition.get("hit", False)))
        actual_watcher_name = _watcher_name_from_recognition(recognition)
        expected_watcher_name = str(node.params.get("watcher_name", "") or "").strip()
        if expected_watcher_name and actual_watcher_name and expected_watcher_name != actual_watcher_name:
            outcome = "failure"
            detail = f"watcher_name mismatch expected={expected_watcher_name} actual={actual_watcher_name}"
            ctx.data_outputs[ctx.current] = {"event_found": event_found, "matched": matched, "recognition": recognition, "result": None, "watcher_name": actual_watcher_name}
            ctx.logs.append(f"[TARGET] {ctx.current} from_watcher_event {detail}")
        else:
            require_event = _as_bool(node.params.get("require_event", True))
            fallback_to_recognition = _as_bool(node.params.get("fallback_to_recognition_result", False))
            allow_fallback = _as_bool(node.params.get("allow_fallback", False))
            use_fixed_fallback = False
            if require_event and not event_found and not fallback_to_recognition and not allow_fallback:
                outcome = "failure"
                detail = f"watcher event not found outcome={recognition.get('watcher_outcome', '') or 'not_found'}"
                ctx.data_outputs[ctx.current] = {"event_found": False, "matched": matched, "recognition": recognition, "result": None, "watcher_name": actual_watcher_name}
                ctx.logs.append(f"[TARGET] {ctx.current} from_watcher_event {detail}")
            else:
                anchor = str(node.params.get("anchor", "center") or "center")
                anchor_source = ""
                if _as_bool(node.params.get("box_random", False)):
                    bounds = _recognition_box_bounds(recognition)
                    if bounds is not None:
                        left, top, right, bottom = bounds
                        x = random.randint(left, right)
                        y = random.randint(top, bottom)
                        anchor_source = "box.random"
                    else:
                        x, y, anchor_source = _recognition_anchor_xy(recognition, anchor)
                        anchor_source = f"{anchor_source}:box_random_fallback"
                else:
                    x, y, anchor_source = _recognition_anchor_xy(recognition, anchor)
                if x is None or y is None:
                    if allow_fallback:
                        use_fixed_fallback = True
                    else:
                        outcome = "failure"
                        detail = f"watcher result has no usable point/box anchor={anchor}"
                        ctx.data_outputs[ctx.current] = {"event_found": event_found, "matched": matched, "recognition": recognition, "result": None, "watcher_name": actual_watcher_name}
                        ctx.logs.append(f"[TARGET] {ctx.current} from_watcher_event {detail}")
                        ctx.trace.append(RuntimeTraceEvent(ctx.current, node.op, outcome, detail))
                        next_node = _next_node_for_outcome(ctx.plan, ctx.current, outcome)
                        if next_node is None:
                            return _Stop(False, f"node outcome {outcome} at {ctx.current} and no {outcome} edge exists", failure_diagnostic=_runner_failure_fact(node, "ROUTE_TERMINATED", source_port=outcome, dispatch_state="NOT_RECORDED"), terminal_outcome=outcome)
                        return _Jump(next_node)

                if use_fixed_fallback or ((not event_found) and allow_fallback and not fallback_to_recognition):
                    x = int(node.params.get("fallback_x", 0) or 0)
                    y = int(node.params.get("fallback_y", 0) or 0)
                    coordinate_space = str(node.params.get("fallback_coordinate_space", "screen") or "screen")
                    source_kind = "fallback_watcher_event"
                    anchor_source = "fallback"
                else:
                    coordinate_space = _target_coordinate_space_from_param(node.params, recognition, default="screen")
                    source_kind = "watcher_event" if event_found else "watcher_recognition_fallback"
                ox = int(node.params.get("offset_x", 0) or 0)
                oy = int(node.params.get("offset_y", 0) or 0)
                random_radius = max(0, int(node.params.get("random_radius", 0) or 0))
                final_x, final_y, target_trace = _apply_offset_and_random_to_xy(
                    int(x or 0),
                    int(y or 0),
                    offset_x=ox,
                    offset_y=oy,
                    random_radius=random_radius,
                )
                consumed_watcher = _watcher_event_summary(recognition, source_node=source_node)
                metadata = {
                    "watcher_action_target_v1": True,
                    "consumed_watcher": consumed_watcher,
                    "consumed_watcher_name": actual_watcher_name,
                    "consumed_event_node": source_node,
                    "consumed_event_outcome": consumed_watcher.get("watcher_outcome", ""),
                    "monitor_consumption": dict(monitor_consumption),
                    "source_monitor_node": source_monitor_node,
                    "source_monitor_name": source_monitor_name,
                    "source_watcher_node": str(monitor_consumption.get("source_node", consumed_watcher.get("source_node", source_node)) or source_node),
                    "source_watcher_name": str(monitor_consumption.get("source_watcher_name", actual_watcher_name) or actual_watcher_name),
                    "source_result_type": str(monitor_consumption.get("source_result_type", recognition.get("result_type", "")) or ""),
                    "consumption_accepted": bool(monitor_consumption.get("accepted", event_found)),
                    "consumption_rejection_reason": str(monitor_consumption.get("rejection_reason", "") or ""),
                    "event_found": event_found,
                    "matched": matched,
                    "anchor": anchor,
                    "anchor_source": anchor_source,
                    "box_random": _as_bool(node.params.get("box_random", False)),
                    "offset_x": ox,
                    "offset_y": oy,
                    "used_fallback": bool(use_fixed_fallback or ((not event_found) and allow_fallback and not fallback_to_recognition)),
                    "fallback_to_recognition_result": fallback_to_recognition,
                    "recognition": recognition,
                    "capture_source": dict(recognition.get("capture_source", {})) if isinstance(recognition.get("capture_source"), dict) else {},
                    "source_region": dict(recognition.get("source_region", {})) if isinstance(recognition.get("source_region"), dict) else {},
                    "source_space": str(recognition.get("coordinate_space", "screen") or "screen"),
                    "target_space": coordinate_space,
                    "coordinate_space_v1": True,
                }
                metadata.update(target_trace)
                metadata["final_target"] = {"x": final_x, "y": final_y, "coordinate_space": coordinate_space}
                target = _make_action_target(
                    node_id=ctx.current,
                    x=final_x,
                    y=final_y,
                    coordinate_space=coordinate_space,
                    source_kind=source_kind,
                    source_node=source_node,
                    source_port="result",
                    metadata=metadata,
                )
                ctx.action_targets[ctx.current] = dict(target)
                ctx.data_outputs[ctx.current] = {
                    "target": dict(target),
                    "result": dict(target),
                    "x": target["x"],
                    "y": target["y"],
                    "event_found": event_found,
                    "matched": matched,
                    "watcher_name": actual_watcher_name,
                    "consumed_watcher": consumed_watcher,
                    "monitor_consumption": dict(monitor_consumption),
                    "source_monitor_node": source_monitor_node,
                    "source_monitor_name": source_monitor_name,
                    "source_watcher_node": str(monitor_consumption.get("source_node", consumed_watcher.get("source_node", source_node)) or source_node),
                    "source_watcher_name": str(monitor_consumption.get("source_watcher_name", actual_watcher_name) or actual_watcher_name),
                    "source_result_type": str(monitor_consumption.get("source_result_type", recognition.get("result_type", "")) or ""),
                    "consumption_accepted": bool(monitor_consumption.get("accepted", event_found)),
                    "consumption_rejection_reason": str(monitor_consumption.get("rejection_reason", "") or ""),
                    "coordinate_space": target["coordinate_space"],
                    "recognition": recognition,
                    "capture_source": dict(target.get("capture_source", {})) if isinstance(target.get("capture_source"), dict) else {},
                    "source_region": dict(target.get("source_region", {})) if isinstance(target.get("source_region"), dict) else {},
                }
                detail = (
                    f"target=({target['x']},{target['y']}) space={target['coordinate_space']} "
                    f"watcher={actual_watcher_name or '<unknown>'} event_found={event_found} "
                    f"monitor={source_monitor_name or source_monitor_node or '-'} producer={monitor_consumption.get('source_node') or source_node} "
                    f"source={source_kind} anchor={anchor_source} offset=({ox},{oy}) random_radius={random_radius}"
                )
                ctx.logs.append(f"[TARGET] {ctx.current} from_watcher_event {detail}")
    return _StepResult(outcome=outcome, detail=detail)


def target_from_event_bus(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    outcome = "success"
    detail = ""
    def _blank_to_none(value: Any) -> str | None:
        text = str(value or "").strip()
        return text if text else None

    source_node_filter = _blank_to_none(node.params.get("source_node", ""))
    source_type_filter = _blank_to_none(node.params.get("source_type", ""))
    source_filter = _blank_to_none(node.params.get("source", ""))
    scope_filter = _blank_to_none(node.params.get("scope", ""))
    scope_policy = str(node.params.get("scope_policy", "explicit_or_any") or "explicit_or_any")
    active_scope = str(ctx.state_machine.active_scope or ctx.state_machine.scope_for_state() or "inline")
    accepted_scopes: list[str] | None = None
    if scope_policy == "active_scope":
        accepted_scopes = [scope_filter or active_scope]
    elif scope_policy == "active_scope_or_global":
        accepted_scopes = [scope_filter or active_scope, "global"]
    elif scope_policy == "global_only":
        accepted_scopes = ["global"]
    # explicit_or_any keeps the V4.16.2 behavior: explicit scope filter if filled, otherwise any scope.
    coordinate_space_filter = _blank_to_none(node.params.get("coordinate_space_filter", ""))
    min_score_param = node.params.get("min_score", None)
    try:
        min_score_filter = float(min_score_param) if min_score_param not in (None, "") else None
    except Exception:
        min_score_filter = None
    max_age_ms = int(node.params.get("max_age_ms", 1000) or 0)
    active_only = bool(node.params.get("active_only", True))
    matched_only = bool(node.params.get("matched_only", True))
    require_point = bool(node.params.get("require_point", True))
    guard = ctx.event_bus.consumer_guard(
        active_only=active_only,
        matched_only=matched_only,
        require_point=require_point,
        run_id=str(ctx.control.run_id or ""),
        source_node=source_node_filter,
        source_type=source_type_filter,
        source=source_filter,
        scope=scope_filter if accepted_scopes is None else None,
        scopes=accepted_scopes,
        coordinate_space=coordinate_space_filter,
        min_score=min_score_filter,
        max_age_ms=max_age_ms if max_age_ms > 0 else None,
    )
    candidate = guard.get("latest_candidate") if isinstance(guard.get("latest_candidate"), dict) else {}
    if not candidate:
        outcome = "failure"
        ctx.data_outputs[ctx.current] = {
            "matched": False,
            "result": None,
            "event_consumer_guard": guard,
            "candidate_count": guard.get("candidate_count", 0),
            "rejected_count": guard.get("rejected_count", 0),
            "scope_policy": scope_policy,
            "active_scope": active_scope,
            "accepted_scopes": list(accepted_scopes or ([scope_filter] if scope_filter else [])),
        }
        reasons: list[str] = []
        for item in guard.get("rejections", []) if isinstance(guard.get("rejections", []), list) else []:
            if isinstance(item, dict):
                reasons.extend([str(r) for r in item.get("reasons", []) if r])
        reason_text = ",".join(sorted(set(reasons))) if reasons else "no_candidate"
        detail = f"event_bus no candidate candidates={guard.get('candidate_count', 0)} rejected={guard.get('rejected_count', 0)} reasons={reason_text}"
        ctx.logs.append(f"[TARGET] {ctx.current} from_event_bus {detail}")
    else:
        point = candidate.get("point") if isinstance(candidate.get("point"), dict) else {}
        try:
            base_x = int(float(point.get("x", 0) or 0))
            base_y = int(float(point.get("y", 0) or 0))
        except Exception:
            outcome = "failure"
            ctx.data_outputs[ctx.current] = {"matched": False, "result": None, "event_consumer_guard": guard, "consumed_event": candidate}
            detail = f"event_bus candidate has invalid point event_id={candidate.get('event_id', '')}"
            ctx.logs.append(f"[TARGET] {ctx.current} from_event_bus {detail}")
        else:
            ox = int(node.params.get("offset_x", 0) or 0)
            oy = int(node.params.get("offset_y", 0) or 0)
            random_radius = max(0, int(node.params.get("random_radius", 0) or 0))
            x, y, target_trace = _apply_offset_and_random_to_xy(base_x, base_y, offset_x=ox, offset_y=oy, random_radius=random_radius)
            coordinate_space = str(node.params.get("coordinate_space", "source") or "source")
            if coordinate_space == "source":
                coordinate_space = str(candidate.get("coordinate_space", "screen") or "screen")
            target = _make_action_target(
                node_id=ctx.current,
                x=x,
                y=y,
                coordinate_space=coordinate_space,
                source_kind="event_bus_latest",
                source_node=str(candidate.get("source_node", "") or "event_bus"),
                source_port=str(candidate.get("source_port", "result") or "result"),
                metadata={
                    "consumed_detection_event": dict(candidate),
                    "consumed_event_id": candidate.get("event_id", ""),
                    "consumed_event_frame_id": candidate.get("frame_id", ""),
                    "consumed_event_age_ms": candidate.get("age_ms", 0),
                    "consumed_event_source_node": candidate.get("source_node", ""),
                    "consumed_event_source_type": candidate.get("source_type", ""),
                    "consumed_event_scope": candidate.get("scope", ""),
                    "consumed_event_score": candidate.get("score", 0),
                    "consumed_event_threshold": candidate.get("threshold", 0),
                    "event_consumer_guard": guard,
                    "scope_policy": scope_policy,
                    "active_scope": active_scope,
                    "accepted_scopes": list(accepted_scopes or ([scope_filter] if scope_filter else [])),
                    "target_before_offset": {"x": base_x, "y": base_y},
                    **target_trace,
                    "final_target": {"x": x, "y": y, "coordinate_space": coordinate_space},
                    "offset_x": ox,
                    "offset_y": oy,
                    "random_radius": random_radius,
                    "coordinate_space_v1": True,
                },
            )
            ctx.action_targets[ctx.current] = dict(target)
            ctx.data_outputs[ctx.current] = {
                "target": dict(target),
                "result": dict(target),
                "x": target["x"],
                "y": target["y"],
                "matched": True,
                "coordinate_space": target["coordinate_space"],
                "consumed_event_id": candidate.get("event_id", ""),
                "consumed_event_frame_id": candidate.get("frame_id", ""),
                "consumed_event_age_ms": candidate.get("age_ms", 0),
                "consumed_event_source_node": candidate.get("source_node", ""),
                "consumed_event": dict(candidate),
                "event_consumer_guard": guard,
                "scope_policy": scope_policy,
                "active_scope": active_scope,
                "accepted_scopes": list(accepted_scopes or ([scope_filter] if scope_filter else [])),
            }
            detail = (
                f"target=({target['x']},{target['y']}) space={target['coordinate_space']} "
                f"event_id={candidate.get('event_id', '')} frame_id={candidate.get('frame_id', '')} "
                f"age_ms={candidate.get('age_ms', 0)} source_node={candidate.get('source_node', '')} "
                f"scope={candidate.get('scope', '')} scope_policy={scope_policy} active_scope={active_scope} "
                f"score={float(candidate.get('score', 0) or 0):.3f} offset=({ox},{oy}) random_radius={random_radius}"
            )
            ctx.logs.append(f"[TARGET] {ctx.current} from_event_bus {detail}")
    return _StepResult(outcome=outcome, detail=detail)


def _camera_calibration(ctx, node, scene):
    from automation_studio.visual_aim import identify_camera_response
    from automation_studio.observation_barrier import frame_identity_from_scene_state

    ports = node.input_bindings
    if not {"probe_out", "probe_back", "probe_scene"} <= ports.keys():
        return None
    scenes, motions = [], []
    for name in ("probe_out", "probe_back"):
        receipt = ctx.input_results.get(ports[name].source_node, {})
        if not receipt.get("ok") or receipt.get("action") != "mouse_move_relative":
            return None
        scenes.append(receipt["canonical_action"]["before_scene_state"])
        motions.append(receipt["metadata"])
    returned = ctx.scene_source_last_success_by_node.get(ports["probe_scene"].source_node, {})
    if (frame_identity_from_scene_state(returned) != frame_identity_from_scene_state(scene)
            or returned.get("perception", {}).get("frame_manifest", {}).get("capture_region")
            != scene.get("perception", {}).get("frame_manifest", {}).get("capture_region")):
        return None
    params = identify_camera_response([*scenes, returned], motions, node.params["calibration_landmark"])
    if params and "probe_effect" in ports:
        source = ports["probe_effect"].source_node
        if ctx.nodes[source].op != "verify_action_effect":
            return None
        output = ctx.data_outputs.get(source, {})
        latency = output.get("verification_result", {}).get("observed_effect_latency_ms")
        if (not latency or latency > 600
                or frame_identity_from_scene_state(output["scene_state"]) != frame_identity_from_scene_state(scene)):
            return None
        params["prediction_ms"] = round(latency)
    return params


def camera_navigation(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    from automation_studio.semantic_navigation_target import evaluate_camera_navigation_step

    scene = _resolve_bound_value(node, "scene_state", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    options = {name: node.params[name] for name, *_ in VISUAL_AIM_NUMERIC_PARAMS}
    options.update(invert_x=node.params["invert_x"], invert_y=node.params["invert_y"],
                   prediction_ms=node.params["prediction_ms"])
    calibration = None
    if node.params.get("calibration_landmark") or "probe_out" in node.input_bindings:
        calibration = _camera_calibration(ctx, node, scene)
        if not calibration:
            ctx.data_outputs[ctx.current] = {"calibration": "UNKNOWN", "dx": 0, "dy": 0}
            return _StepResult(outcome="failure", detail="CAMERA_CALIBRATION_UNKNOWN")
        options.update(calibration)
        options["previous_camera_step"] = ctx.data_outputs.get(ctx.current, {})
    step = evaluate_camera_navigation_step(
        scene, now_ms=ctx.runner_owned_now_ms(node)[0], **options,
        target_role=node.params["target_role"], telegraph_fact_path=node.params["telegraph_fact_path"],
        far_area=node.params["far_area"], near_area=node.params["near_area"],
        search_on_loss=node.params["search_on_loss"],
        stationary_view=ctx.data_outputs.get(ctx.current, {}).get("decision") == "hold",
    )
    if calibration:
        step["calibration"] = calibration
    outcome = step["decision"]
    detail = (f"{step['reason']} frame={step['source_frame_id']} "
              f"error=({step['error_x']:.1f},{step['error_y']:.1f}) delta=({step['dx']},{step['dy']})")
    ctx.data_outputs[ctx.current] = step
    if not step["ok"]:
        step.update(error_code=step["reason"], detail=detail)
    return _StepResult(outcome=outcome, detail=detail)


def visual_aim_step(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    recognition = _resolve_bound_value(node, "recognition", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    options = {name: node.params[name] for name, *_ in VISUAL_AIM_NUMERIC_PARAMS}
    result = compute_visual_aim_step(
        recognition, **options, invert_x=node.params["invert_x"], invert_y=node.params["invert_y"]
    )
    previous = ctx.data_outputs.get(ctx.current, {}).get("visual_aim", {})
    index = previous.get("observations", 0) + 1
    samples = [*previous.get("samples", ()), dict(result, index=index)][-(MAX_VISUAL_AIM_MOVES + 1):]
    ctx.data_outputs[ctx.current] = {**result, "result": result,
                             "visual_aim": {"observations": index, "samples": samples}}
    outcome = "success" if result["has_target"] else "failure"
    detail = (f"{result['reason']} sample={index} error=({result['error_x']:.1f},{result['error_y']:.1f})"
              f" delta=({result['dx']},{result['dy']})")
    if outcome == "failure":
        ctx.data_outputs[ctx.current].update(error_code=result["reason"], detail=detail)
    return _StepResult(outcome=outcome, detail=detail)


def target_from_recognition(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    outcome = "success"
    target_from_miss = False
    recognition = _resolve_bound_value(node, "recognition", ctx.data_outputs, ctx.recognition_results, ctx.input_results)
    if not isinstance(recognition, dict):
        outcome = "failure"
        ctx.data_outputs[ctx.current] = {"matched": False, "result": None}
        detail = "missing recognition input"
        ctx.logs.append(f"[TARGET] {ctx.current} from_recognition {detail}")
    else:
        matched = _as_bool(recognition.get("matched", recognition.get("hit", recognition.get("ok", False))))
        require_match = bool(node.params.get("require_match", True))
        allow_fallback = bool(node.params.get("allow_fallback", False))
        use_fallback = False
        if not matched and require_match and not allow_fallback:
            sources = _binding_list_for_port(node, "recognition")
            target_from_miss = len(sources) == 1 and sources[0].source_node in ctx.recognition_misses
            outcome = "failure"
            ctx.data_outputs[ctx.current] = {"matched": False, "recognition": dict(recognition), "result": None}
            detail = "recognition not matched and fallback disabled"
            ctx.logs.append(f"[TARGET] {ctx.current} from_recognition {detail}")
        else:
            anchor = str(node.params.get("anchor", "center"))
            x, y, anchor_source = _recognition_anchor_xy(recognition, anchor)
            if x is None or y is None:
                if not allow_fallback:
                    outcome = "failure"
                    ctx.data_outputs[ctx.current] = {"matched": matched, "recognition": dict(recognition), "result": None}
                    detail = f"recognition has no usable point/box anchor={anchor}"
                    ctx.logs.append(f"[TARGET] {ctx.current} from_recognition {detail}")
                    ctx.trace.append(RuntimeTraceEvent(ctx.current, node.op, outcome, detail))
                    next_node = _next_node_for_outcome(ctx.plan, ctx.current, outcome)
                    if next_node is None:
                        return _Stop(False, f"node outcome {outcome} at {ctx.current} and no {outcome} edge exists", failure_diagnostic=_runner_failure_fact(node, "ROUTE_TERMINATED", source_port=outcome, dispatch_state="NOT_RECORDED"), terminal_outcome=outcome)
                    return _Jump(next_node)

                use_fallback = True
            if use_fallback or (not matched and allow_fallback):
                x = int(node.params.get("fallback_x", 0) or 0)
                y = int(node.params.get("fallback_y", 0) or 0)
                coordinate_space = str(node.params.get("fallback_coordinate_space", "screen"))
                source_kind = "fallback_recognition"
                anchor_source = "fallback"
            else:
                x = int(float(x or 0)) + int(node.params.get("offset_x", 0) or 0)
                y = int(float(y or 0)) + int(node.params.get("offset_y", 0) or 0)
                coordinate_space = str(node.params.get("coordinate_space", "screen"))
                if coordinate_space == "source":
                    coordinate_space = str(recognition.get("coordinate_space", "screen"))
                source_kind = "recognition_result"
            recognition_meta = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
            evidence_origin = str(
                recognition.get(
                    "evidence_origin",
                    recognition_meta.get(
                        "evidence_origin",
                        "mock" if recognition_meta.get("mock") is True else "",
                    ),
                )
                or ""
            )
            is_headless_template_recognition = bool(
                recognition.get("headless_runtime_route", recognition_meta.get("headless_runtime_route", False))
                or recognition.get("headless_template_coordinate_guard", recognition_meta.get("headless_template_coordinate_guard", ""))
            )
            if is_headless_template_recognition and source_kind == "recognition_result":
                recognition_kind = str(recognition.get("result_type", recognition.get("op", "")) or "")
                if recognition_kind == "color_match":
                    source_kind = "headless_color_match"
                elif recognition_kind == "multi_color_match":
                    source_kind = "headless_multi_color_match"
                elif recognition_kind == "multi_template_match":
                    source_kind = "headless_multi_template_match"
                else:
                    source_kind = "headless_template_match"
            recognition_binding = node.input_bindings.get("recognition")
            recognition_source_node = str(recognition.get("source_node", "") or (recognition_binding.source_node if recognition_binding else ctx.current))
            frame_lineage = _recognition_frame_lineage(recognition)
            max_issue_source_frame_age_ms = max(
                0.0,
                float(
                    node.params.get("max_issue_source_frame_age_ms", 0)
                    or 0
                ),
            )
            revalidate_position_on_newer_scene = bool(
                node.params.get(
                    "revalidate_position_on_newer_scene",
                    False,
                )
            )
            max_target_revalidation_delta_px = max(
                0.0,
                float(
                    node.params.get(
                        "max_target_revalidation_delta_px",
                        0.0,
                    )
                    or 0.0
                ),
            )
            recognition_target_identity = (
                _recognition_target_identity_components(recognition)
            )
            final_admission_policy = (
                _recognition_target_final_admission_policy(
                    recognition,
                    max_issue_source_frame_age_ms=max_issue_source_frame_age_ms,
                    revalidate_position_on_newer_scene=(
                        revalidate_position_on_newer_scene
                    ),
                    max_target_revalidation_delta_px=(
                        max_target_revalidation_delta_px
                    ),
                )
                if (
                    max_issue_source_frame_age_ms > 0.0
                    or revalidate_position_on_newer_scene
                )
                else {}
            )
            target_metadata = {
                "recognition": dict(recognition),
                "evidence_origin": evidence_origin,
                "matched": matched,
                "anchor": anchor,
                "anchor_source": anchor_source,
                "offset_x": int(node.params.get("offset_x", 0) or 0),
                "offset_y": int(node.params.get("offset_y", 0) or 0),
                "used_fallback": bool(use_fallback or (not matched and allow_fallback)),
                "capture_source": dict(recognition.get("capture_source", {})) if isinstance(recognition.get("capture_source"), dict) else {},
                "source_region": dict(recognition.get("source_region", {})) if isinstance(recognition.get("source_region"), dict) else {},
                "coordinate_space_v1": True,
                "final_target": {"x": int(x), "y": int(y), "coordinate_space": coordinate_space},
                "source_frame_manifest": dict(frame_lineage["frame_manifest"]),
                "source_frame_captured_at_monotonic": float(
                    frame_lineage["captured_at_monotonic"]
                ),
                "frame_id": str(
                    frame_lineage["scene_identity"].get("frame_id", "")
                    or ""
                ),
                "materialization_id": str(
                    frame_lineage["scene_identity"].get(
                        "materialization_id", ""
                    )
                    or ""
                ),
                "source_generation": int(
                    frame_lineage["scene_identity"].get(
                        "source_generation", 0
                    )
                    or 0
                ),
                "backend_generation": int(
                    frame_lineage["scene_identity"].get(
                        "backend_generation", 0
                    )
                    or 0
                ),
                "device_generation": int(
                    frame_lineage["scene_identity"].get(
                        "device_generation", 0
                    )
                    or 0
                ),
                "window_generation": int(
                    frame_lineage["scene_identity"].get(
                        "window_generation", 0
                    )
                    or 0
                ),
                "max_dispatch_source_frame_age_ms": float(
                    max_issue_source_frame_age_ms
                ),
                "max_target_revalidation_delta_px": float(
                    max_target_revalidation_delta_px
                ),
                "revalidate_position_on_newer_scene": bool(
                    revalidate_position_on_newer_scene
                ),
                "target_identity": str(
                    recognition_target_identity["target_identity"]
                ),
                "target_track_id": str(
                    recognition_target_identity["track_id"]
                ),
                "target_entity_id": str(
                    recognition_target_identity["entity_id"]
                ),
                "target_reference_kind": (
                    "entity"
                    if recognition_target_identity["target_identity"]
                    else "spatial"
                ),
                "fresh": True,
                "dynamic": True,
            }
            if final_admission_policy:
                target_metadata["dispatch_final_admission"] = dict(
                    final_admission_policy
                )
            if is_headless_template_recognition:
                target_metadata.update({
                    "headless_template_action_target_dry_run_integration": "headless_template_action_target_dry_run_integration_v0_1",
                    "headless_template_source": True,
                    "headless_runtime_route": True,
                    "headless_template_coordinate_guard": recognition.get("headless_template_coordinate_guard", recognition_meta.get("headless_template_coordinate_guard", "")),
                    "coordinate_contract": recognition.get("coordinate_contract", recognition_meta.get("coordinate_contract", "")),
                    "headless_runtime_provider": recognition.get("headless_runtime_provider", recognition_meta.get("provider_id", "")),
                    "headless_center": dict(recognition.get("headless_center", recognition.get("center", {}))) if isinstance(recognition.get("headless_center", recognition.get("center", {})), dict) else {},
                    "headless_box": dict(recognition.get("headless_box", recognition.get("box", {}))) if isinstance(recognition.get("headless_box", recognition.get("box", {})), dict) else {},
                    "region_offset": dict(recognition.get("region_offset", recognition_meta.get("region_offset", {}))) if isinstance(recognition.get("region_offset", recognition_meta.get("region_offset", {})), dict) else {},
                    "frame_size": dict(recognition.get("frame_size", recognition_meta.get("frame_size", {}))) if isinstance(recognition.get("frame_size", recognition_meta.get("frame_size", {})), dict) else {},
                    "template_size": dict(recognition.get("template_size", recognition_meta.get("template_size", {}))) if isinstance(recognition.get("template_size", recognition_meta.get("template_size", {})), dict) else {},
                })
            target = _make_action_target(
                node_id=ctx.current,
                x=x,
                y=y,
                coordinate_space=coordinate_space,
                source_kind=source_kind,
                source_node=recognition_source_node,
                source_port="result",
                metadata=target_metadata,
            )
            ctx.action_targets[ctx.current] = dict(target)
            ctx.data_outputs[ctx.current] = {"target": dict(target), "result": dict(target), "x": target["x"], "y": target["y"], "matched": matched, "recognition": dict(recognition), "coordinate_space": target["coordinate_space"], "capture_source": dict(target.get("capture_source", {})) if isinstance(target.get("capture_source"), dict) else {}, "source_region": dict(target.get("source_region", {})) if isinstance(target.get("source_region"), dict) else {}}
            detail = f"target=({target['x']},{target['y']}) space={target['coordinate_space']} matched={matched} source={source_kind} anchor={anchor_source}"
            ctx.logs.append(f"[TARGET] {ctx.current} from_recognition {detail}")
    return _StepResult(outcome=outcome, detail=detail, target_from_miss=target_from_miss)


def target_offset(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    target_resolution: dict[str, Any] = {}
    target, error = _resolve_action_target_for_node(node, "target", ctx.data_outputs, ctx.recognition_results, ctx.input_results, target_resolution)
    if target is None:
        return _Stop(False, f"target_offset {error} at {ctx.current}", failure_diagnostic=_action_target_failure_fact(node, target_resolution, dispatch="NOT_RECORDED"))
    x, y = _target_xy(target)
    ox = int(node.params.get("offset_x", 0) or 0)
    oy = int(node.params.get("offset_y", 0) or 0)
    new_target = _make_action_target(
        node_id=ctx.current,
        x=(x or 0) + ox,
        y=(y or 0) + oy,
        coordinate_space=str(target.get("coordinate_space", "screen")),
        source_kind="target_offset",
        source_node=str(target.get("source_node", ctx.current)),
        source_port=str(target.get("source_port", "target")),
        metadata={
            "source_target": dict(target),
            "offset_x": ox,
            "offset_y": oy,
            "capture_source": _target_capture_source(target) or {},
            "source_region": _target_source_region(target) or {},
            "coordinate_space_v1": True,
        },
    )
    ctx.action_targets[ctx.current] = dict(new_target)
    ctx.data_outputs[ctx.current] = {"target": dict(new_target), "result": dict(new_target), "x": new_target["x"], "y": new_target["y"], "coordinate_space": new_target["coordinate_space"]}
    detail = f"target=({new_target['x']},{new_target['y']}) space={new_target['coordinate_space']} offset=({ox},{oy})"
    ctx.logs.append(f"[TARGET] {ctx.current} offset {detail}")
    return _StepResult(detail=detail)


def target_convert_space(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    target_resolution: dict[str, Any] = {}
    target, error = _resolve_action_target_for_node(node, "target", ctx.data_outputs, ctx.recognition_results, ctx.input_results, target_resolution)
    if target is None:
        return _Stop(False, f"target_convert_space {error} at {ctx.current}", failure_diagnostic=_action_target_failure_fact(node, target_resolution, dispatch="NOT_RECORDED"))
    x, y = _target_xy(target)
    from_space = str(target.get("coordinate_space", "screen"))
    to_space = str(node.params.get("to_space", "screen"))
    source_region = _target_source_region(target)
    converted_x, converted_y, converted_space, transform = _convert_xy_between_spaces(
        x or 0,
        y or 0,
        from_space=from_space,
        to_space=to_space,
        source_region=source_region,
    )
    new_target = _make_action_target(
        node_id=ctx.current,
        x=converted_x,
        y=converted_y,
        coordinate_space=converted_space,
        source_kind="coordinate_transform",
        source_node=str(target.get("source_node", ctx.current)),
        source_port=str(target.get("source_port", "target")),
        metadata={
            "source_target": dict(target),
            "capture_source": _target_capture_source(target) or {},
            "source_region": source_region or {},
            "coordinate_transform": transform,
            "coordinate_space_v1": True,
        },
    )
    ctx.action_targets[ctx.current] = dict(new_target)
    ctx.data_outputs[ctx.current] = {"target": dict(new_target), "result": dict(new_target), "x": new_target["x"], "y": new_target["y"], "coordinate_space": new_target["coordinate_space"], "transform": transform}
    detail = f"({x},{y}) {from_space} -> ({new_target['x']},{new_target['y']}) {new_target['coordinate_space']} mode={transform.get('mode')}"
    ctx.logs.append(f"[TARGET] {ctx.current} convert_space {detail}")
    return _StepResult(detail=detail)


def target_debug_log(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    target_resolution: dict[str, Any] = {}
    target, error = _resolve_action_target_for_node(node, "target", ctx.data_outputs, ctx.recognition_results, ctx.input_results, target_resolution)
    if target is None:
        return _Stop(False, f"target_debug_log {error} at {ctx.current}", failure_diagnostic=_action_target_failure_fact(node, target_resolution, dispatch="NOT_RECORDED"))
    x, y = _target_xy(target)
    ctx.action_targets[ctx.current] = dict(target)
    ctx.data_outputs[ctx.current] = {"target": dict(target), "result": dict(target), "x": x, "y": y, "coordinate_space": target.get("coordinate_space", "screen")}
    detail = f"target=({x},{y}) space={target.get('coordinate_space', 'screen')} source={target.get('source_kind', '')}"
    ctx.logs.append(f"[TARGET_DEBUG] {ctx.current} {detail}")
    return _StepResult(detail=detail)


def minimap_reset(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    compiled_minimap = node.params.get("compiled_minimap_grid_profile") or {}
    scope = str(compiled_minimap.get("scope", "") or "")
    if scope:
        ctx.minimap_route_states.pop(scope, None)
    outcome = "success"
    detail = f"minimap_route_state_reset scope={scope}"
    ctx.data_outputs[ctx.current] = {"scope": scope, "reset": True}
    ctx.logs.append(f"[MINIMAP] {ctx.current} reset scope={scope}")
    return _StepResult(outcome=outcome, detail=detail)


def minimap_route(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    compiled_minimap = node.params.get("compiled_minimap_grid_profile") or {}
    scope = str(compiled_minimap.get("scope", "") or "")
    profile = compiled_minimap.get("profile")
    if not scope or not isinstance(profile, dict):
        return _Stop(False, f"MINIMAP_GRID_PROFILE_MISSING at {ctx.current}",
        )

    if ctx.probe_executor is None:
        return _Stop(False, f"REAL_PROBE_REQUIRED at {ctx.current}: {node.op}",
        )

    try:
        probe_result = ctx.probe_executor(node, ctx.plan)
    except Exception as exc:
        return _Stop(False, f"real probe exception at {ctx.current}: {exc}",
        )

    rec_payload = dict(probe_result.recognition_result or {})
    observed_grid = rec_payload.get("minimap_observed")
    if not probe_result.ok or not isinstance(observed_grid, Mapping):
        outcome = "failure"
        detail = probe_result.detail or "MINIMAP_GRID_OBSERVATION_FAILED"
        ctx.data_outputs[ctx.current] = {
            "minimap_result": {
                "ok": False,
                "status": "capture_failed",
                "detail": detail,
            },
            "next_direction": "none",
            "current_cell_id": "",
            "layout_id": "",
            "room_changed": False,
            "at_target": False,
            "remaining_hops": -1,
            "door_target": None,
        }
        ctx.logs.append(f"[MINIMAP] {ctx.current} capture_failed detail={detail}")
    else:
        state_entry = ctx.minimap_route_states.get(scope) or {
            "previous_cell": None,
            "visited_cells": set(),
        }
        routed = plan_minimap_route(
            observed_grid,
            profile,
            previous_cell=state_entry.get("previous_cell"),
            visited_cells=state_entry.get("visited_cells"),
            previous_layout_id=state_entry.get("layout_id", ""),
        )
        routed["scope"] = scope
        routed["frame_id"] = str(rec_payload.get("frame_id", "") or "")
        routed["captured_at_monotonic"] = float(
            rec_payload.get("captured_at_monotonic", 0.0) or 0.0
        )
        routed["coordinate_space"] = str(
            rec_payload.get("coordinate_space", "window_client") or "window_client"
        )
        door_target: dict[str, Any] | None = None
        if routed.get("ok"):
            cur_cell = routed.get("current_cell")
            if isinstance(cur_cell, list) and len(cur_cell) == 2:
                state_entry.update({
                    "previous_cell": (int(cur_cell[0]), int(cur_cell[1])),
                    "layout_id": routed["layout_id"],
                    "visited_cells": {
                        (int(c[0]), int(c[1])) for c in (routed.get("visited_cells") or [])
                    },
                })
                ctx.minimap_route_states[scope] = state_entry
            if routed.get("status") == "arrived":
                outcome = "arrived"
            else:
                outcome = "route_ready"
                next_dir = str(routed.get("next_direction", "") or "")
                door_spec = (profile.get("door_targets_by_direction") or {}).get(next_dir)
                if isinstance(door_spec, Mapping):
                    frame_manifest = (
                        dict((rec_payload.get("metadata") or {}).get("frame_manifest") or {})
                        if isinstance(rec_payload.get("metadata"), Mapping)
                        else {}
                    )
                    door_target = build_minimap_door_action_target(
                        scope=scope,
                        current_cell_id=str(routed.get("current_cell_id", "") or ""),
                        next_direction=next_dir,
                        door_spec=door_spec,
                        frame_manifest=frame_manifest,
                        captured_at_monotonic=float(routed["captured_at_monotonic"]),
                        max_age_ms=int(profile.get("door_target_max_age_ms", 2500) or 2500),
                    )
        else:
            outcome = "failure"
        routed["door_target"] = deepcopy(door_target) if door_target is not None else None
        detail = str(routed.get("detail", "") or outcome)
        rec_payload["minimap_route"] = deepcopy(routed)
        if routed.get("ok"):
            rec_payload["facts"] = {"minimap_current_cell": deepcopy(routed["current_cell"])}
            if routed["layout_id"]:
                rec_payload["facts"].update(
                    layout_id=routed["layout_id"],
                    room_cell=routed["current_cell_id"],
                    next_direction=routed["next_direction"],
                )
        ctx.recognition_results[ctx.current] = rec_payload
        if door_target is not None:
            ctx.action_targets[ctx.current] = deepcopy(door_target)
        ctx.data_outputs[ctx.current] = {
            "minimap_result": deepcopy(routed),
            "next_direction": str(routed.get("next_direction", "none") or "none"),
            "current_cell_id": str(routed.get("current_cell_id", "") or ""),
            "layout_id": routed["layout_id"],
            "room_changed": bool(routed.get("room_changed", False)),
            "at_target": bool(routed.get("at_target", False)),
            "remaining_hops": int(routed.get("remaining_hops", -1)),
            "door_target": deepcopy(door_target) if door_target is not None else None,
        }
        ctx.logs.append(
            f"[MINIMAP] {ctx.current} scope={scope} outcome={outcome} "
            f"cell={routed.get('current_cell_id')} next={routed.get('next_direction')} "
            f"hops={routed.get('remaining_hops')} changed={routed.get('room_changed')}"
        )
    return _StepResult(outcome=outcome, detail=detail)
