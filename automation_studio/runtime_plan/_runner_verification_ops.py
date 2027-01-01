"""Fresh observation barriers and causal action verification."""
from __future__ import annotations

import time
from typing import Any

from automation_studio.action_effect_verification import (
    ACTION_EFFECT_VERIFICATION_CONTRACT,
    causal_effect_verdict,
    causal_scene_boundary,
    evaluate_action_effect,
)
from automation_studio.observation_barrier import (
    OBSERVATION_BARRIER_CONTRACT,
    ObservationBarrierRequest,
    action_receipt_anchor,
    frame_identity_from_action_receipt,
    frame_identity_from_scene_state,
    identity_is_complete,
)

from ._runner_state import _NodeOutcome, _RunnerContext, _StepResult
from ._runner_values import _resolve_bound_value
from .models import RuntimeNode


def await_fresh_observation(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    timeout_ms = max(0, int(node.params.get("timeout_ms", 1000) or 0))
    minimum_delta_ms = max(0.0, float(node.params.get("minimum_delta_ms", 0.0) or 0.0))
    require_same_generation = bool(node.params.get("require_same_generation", True))
    prefetch_for_next_scene_source = bool(node.params.get("prefetch_for_next_scene_source", True))
    if ctx.self_check:
        mock_scene = {
            "schema_version": "scene_state_v0_1",
            "frame_id": f"self_check:fresh:{ctx.current}",
            "fresh": True,
            "perception": {
                "frame_manifest": {
                    "frame_id": 2,
                    "captured_at_monotonic": time.monotonic() + 0.001,
                    "materialization_id": "self_check",
                    "source_generation": 1,
                    "backend_generation": 1,
                    "device_generation": 1,
                    "window_generation": 0,
                }
            },
        }
        barrier_result = {
            "schema": "observation_barrier_result_v0_1",
            "contract": OBSERVATION_BARRIER_CONTRACT,
            "ok": True,
            "status": "fresh",
            "reason": "SELF_CHECK_FRESH_OBSERVATION",
            "waited_ms": 0.0,
            "attempts": 1,
            "scene_state": mock_scene,
            "frame_manifest": dict(mock_scene["perception"]["frame_manifest"]),
            "prefetched_for_next_scene_source": prefetch_for_next_scene_source,
        }
        outcome = "success"
        detail = "self_check fresh observation barrier"
    else:
        action_receipt = _resolve_bound_value(
            node, "action_receipt", ctx.data_outputs, ctx.recognition_results, ctx.input_results
        )
        reference_scene_state = _resolve_bound_value(
            node, "reference_scene_state", ctx.data_outputs, ctx.recognition_results, ctx.input_results
        )
        if not isinstance(action_receipt, dict):
            outcome = "failure"
            barrier_result = {
                "schema": "observation_barrier_result_v0_1",
                "contract": OBSERVATION_BARRIER_CONTRACT,
                "ok": False,
                "status": "failure",
                "reason": "OBSERVATION_BARRIER_ACTION_RECEIPT_REQUIRED",
            }
            detail = barrier_result["reason"]
        elif action_receipt.get("ok") is False:
            outcome = "failure"
            barrier_result = {
                "schema": "observation_barrier_result_v0_1",
                "contract": OBSERVATION_BARRIER_CONTRACT,
                "ok": False,
                "status": "failure",
                "reason": "OBSERVATION_BARRIER_ACTION_RECEIPT_NOT_SUCCESSFUL",
            }
            detail = barrier_result["reason"]
        elif ctx.observation_barrier_awaiter is None:
            outcome = "failure"
            barrier_result = {
                "schema": "observation_barrier_result_v0_1",
                "contract": OBSERVATION_BARRIER_CONTRACT,
                "ok": False,
                "status": "failure",
                "reason": "OBSERVATION_BARRIER_SERVICE_UNAVAILABLE",
            }
            detail = barrier_result["reason"]
        else:
            anchor_monotonic, anchor_kind = action_receipt_anchor(action_receipt)
            receipt_identity = frame_identity_from_action_receipt(action_receipt)
            reference_identity = (
                frame_identity_from_scene_state(reference_scene_state)
                if isinstance(reference_scene_state, dict)
                else {}
            )
            expected_identity = (
                reference_identity
                if identity_is_complete(reference_identity)
                else receipt_identity
            )
            if anchor_monotonic is None:
                outcome = "failure"
                barrier_result = {
                    "schema": "observation_barrier_result_v0_1",
                    "contract": OBSERVATION_BARRIER_CONTRACT,
                    "ok": False,
                    "status": "failure",
                    "reason": "OBSERVATION_BARRIER_MONOTONIC_ACTION_ANCHOR_REQUIRED",
                }
                detail = barrier_result["reason"]
            else:
                request = ObservationBarrierRequest(
                    anchor_monotonic=anchor_monotonic,
                    anchor_kind=anchor_kind,
                    timeout_ms=timeout_ms,
                    minimum_delta_ms=minimum_delta_ms,
                    require_same_generation=require_same_generation,
                    prefetch_for_next_scene_source=prefetch_for_next_scene_source,
                    expected_identity=expected_identity,
                    run_id=str(ctx.control.run_id or ""),
                    node_id=ctx.current,
                )
                ctx.emit_runtime_event(
                    "observation_barrier_wait_started",
                    node_id=ctx.current,
                    detail=f"timeout_ms={timeout_ms} anchor_kind={anchor_kind}",
                    state=str(ctx.control.state),
                    contract=OBSERVATION_BARRIER_CONTRACT,
                )
                try:
                    raw_barrier_result = ctx.observation_barrier_awaiter(
                        request=request,
                        cancel_requested=lambda: bool(
                            ctx.control.snapshot().get("cancel_requested", False)
                            or ctx.control.snapshot().get("stop_requested", False)
                        ),
                    )
                    barrier_result = (
                        dict(raw_barrier_result)
                        if isinstance(raw_barrier_result, dict)
                        else {
                            "schema": "observation_barrier_result_v0_1",
                            "contract": OBSERVATION_BARRIER_CONTRACT,
                            "ok": False,
                            "status": "failure",
                            "reason": "OBSERVATION_BARRIER_RESULT_INVALID",
                        }
                    )
                except Exception as exc:
                    barrier_result = {
                        "schema": "observation_barrier_result_v0_1",
                        "contract": OBSERVATION_BARRIER_CONTRACT,
                        "ok": False,
                        "status": "failure",
                        "reason": f"OBSERVATION_BARRIER_SERVICE_ERROR:{type(exc).__name__}:{exc}",
                    }
                status = str(barrier_result.get("status", "failure") or "failure")
                if bool(barrier_result.get("ok", False)) and status == "fresh":
                    outcome = "success"
                elif status == "timeout":
                    outcome = "timeout"
                else:
                    outcome = "failure"
                detail = (
                    f"status={status} reason={barrier_result.get('reason', '')} "
                    f"waited_ms={float(barrier_result.get('waited_ms', 0.0) or 0.0):.3f} "
                    f"attempts={int(barrier_result.get('attempts', 0) or 0)}"
                )
                ctx.emit_runtime_event(
                    f"observation_barrier_{status}",
                    node_id=ctx.current,
                    detail=detail,
                    state=str(ctx.control.state),
                    outcome=outcome,
                    contract=OBSERVATION_BARRIER_CONTRACT,
                )
    scene_state = (
        dict(barrier_result.get("scene_state", {}) or {})
        if isinstance(barrier_result, dict)
        else {}
    )
    frame_manifest = (
        dict(barrier_result.get("frame_manifest", {}) or {})
        if isinstance(barrier_result, dict)
        else {}
    )
    ctx.data_outputs[ctx.current] = {
        "result": dict(barrier_result),
        "barrier_result": dict(barrier_result),
        "scene_state": scene_state,
        "frame_manifest": frame_manifest,
        "fresh": bool(outcome == "success"),
        "timed_out": bool(outcome == "timeout"),
    }
    ctx.logs.append(f"[OBSERVATION_BARRIER] {ctx.current} {detail} outcome={outcome}")
    return _StepResult(outcome=outcome, detail=detail)


def action_effect_verification(ctx: _RunnerContext, node: RuntimeNode) -> _NodeOutcome:
    effect_kind = str(node.params.get("effect_kind", "target_absent") or "target_absent")
    scene_path = str(node.params.get("scene_path", "") or "")
    expected_value = node.params.get("expected_value")
    # Bind the proof at its producing boundary, never during Library
    # review. Otherwise a valid observed transition could be relabelled
    # as a different effect by a later candidate author.
    effect_contract = None
    if effect_kind in {"scene_path_equals", "scene_path_not_equals"}:
        from automation_studio.scene_state_postcondition_verification import normalize_scene_state_postcondition_contract
        try:
            effect_contract = normalize_scene_state_postcondition_contract({
                "scene_path": scene_path,
                "operator": "eq" if effect_kind == "scene_path_equals" else "ne",
                "expected": expected_value, "require_fresh": True,
                "settle_seconds": 0.0,
            })
        except ValueError:
            # Preserve wider legacy runtime predicates. An unbound
            # proof remains ineligible for exact semantic admission.
            pass
    timeout_ms = max(0, int(node.params.get("timeout_ms", 1200) or 0))
    require_same_generation = bool(node.params.get("require_same_generation", True))
    prefetch_for_next_scene_source = bool(node.params.get("prefetch_for_next_scene_source", True))
    action_receipt = _resolve_bound_value(
        node, "action_receipt", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    action_target = _resolve_bound_value(
        node, "action_target", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    admission_result = _resolve_bound_value(
        node, "admission_result", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if action_target is None and isinstance(admission_result, dict):
        action_target = admission_result.get("action_target")
    scene_state = _resolve_bound_value(
        node, "scene_state", ctx.data_outputs, ctx.recognition_results, ctx.input_results
    )
    if isinstance(action_target, dict) and "action_target" in action_target:
        action_target = action_target.get("action_target")
    if isinstance(scene_state, dict) and "scene_state" in scene_state:
        scene_state = scene_state.get("scene_state")

    verification_attempts = 0
    barrier_attempts = 0
    latest_scene = dict(scene_state) if isinstance(scene_state, dict) else {}
    last_barrier_result: dict[str, Any] = {}
    change = None
    calibration = node.params.get("calibration_only", False)
    visibility_path = node.params.get("visibility_path", "")
    clock = ctx.observation_monotonic
    started_verify = clock()
    causal_verification: dict[str, Any] = {}
    receipt_binding = node.input_bindings.get("action_receipt")
    owned_receipt = ctx.input_results.get(receipt_binding.source_node, {}) if receipt_binding else {}
    canonical_action = owned_receipt.get("canonical_action", {})
    scene_binding = node.input_bindings.get("scene_state")
    owned_baseline = canonical_action.get("before_scene_state", {})
    baseline_index = canonical_action.get("before_trace_index", -1)
    action_index = canonical_action.get("trace_index", -1)
    intervening_action = any(value is not owned_receipt
        and value.get("canonical_action", {}).get("trace_index", -1) > baseline_index
        for value in ctx.input_results.values())
    bound_barrier = ctx.nodes.get(scene_binding.source_node) if scene_binding else None
    barrier_receipt_binding = bound_barrier.input_bindings.get("action_receipt") if bound_barrier else None
    owned_post = ctx.data_outputs.get(scene_binding.source_node, {}) if scene_binding else {}
    supplied_post = bool(bound_barrier and bound_barrier.op == "await_fresh_observation"
        and barrier_receipt_binding and receipt_binding
        and barrier_receipt_binding.source_node == receipt_binding.source_node
        and scene_state == owned_post.get("scene_state")
        and owned_post.get("barrier_result", {}).get("status") == "fresh"
        and ctx.observation_trace_positions.get(scene_binding.source_node, -1) > action_index)
    baseline_verification = evaluate_action_effect(owned_baseline, action_target,
        effect_kind=effect_kind, scene_path=scene_path, expected_value=expected_value)
    baseline_binding_valid = scene_state == owned_baseline or supplied_post
    scene_state = owned_baseline
    if ctx.self_check:
        self_check_scene = {
            "frame_id": "self_check:effect",
            "observed_at_ms": 1,
            "entities": [],
            "perception": {
                "entity_observation_coverage": {
                    "contract": "observer_evaluated_entity_absence_coverage_v0_1",
                    "record_count": 1,
                    "records": [{
                        "observer_id": "self_check_observer",
                        "observer_type": "self_check",
                        "entity_role": "target",
                        "entity_id": "self_check_target",
                        "matched": False,
                        "authoritative_absence": True,
                        "component_extraction_complete": True,
                        "reason": "self_check_authoritative_absence",
                    }],
                }
            },
        }
        verification = evaluate_action_effect(
            self_check_scene,
            {
                "schema_version": "action_target_v1",
                "metadata": {
                    "target_identity": "self_check_target",
                    "target_entity_id": "self_check_target",
                    "target_source_observer_ids": ["self_check_observer"],
                },
            },
            effect_kind="target_absent",
        )
        outcome = "success" if verification.verified else "failure"
        latest_scene = dict(self_check_scene)
        detail = "self_check action effect verification"
    elif (not isinstance(action_receipt, dict) or action_receipt.get("ok") is False
          or not owned_receipt or action_receipt != owned_receipt
          or canonical_action.get("run_id") != ctx.control.run_id):
        verification = evaluate_action_effect({}, {}, effect_kind=effect_kind)
        outcome = "failure"
        detail = "ACTION_EFFECT_VERIFICATION_ACTION_RECEIPT_REQUIRED"
    elif effect_kind in {"target_absent", "target_present"} and not isinstance(action_target, dict):
        verification = evaluate_action_effect({}, {}, effect_kind=effect_kind)
        outcome = "failure"
        detail = "ACTION_EFFECT_VERIFICATION_ACTION_TARGET_REQUIRED"
    elif not isinstance(scene_state, dict):
        verification = evaluate_action_effect({}, action_target, effect_kind=effect_kind)
        outcome = "failure"
        detail = "ACTION_EFFECT_VERIFICATION_SCENE_STATE_REQUIRED"
    elif not owned_baseline or not baseline_binding_valid or baseline_index < 0 or intervening_action:
        verification = evaluate_action_effect({}, action_target, effect_kind=effect_kind)
        outcome = "failure"
        detail = "CAUSAL_EXACT_OBSERVED_BASELINE_REQUIRED"
    elif ctx.observation_barrier_awaiter is None:
        verification = evaluate_action_effect(
            scene_state, action_target, effect_kind=effect_kind,
            scene_path=scene_path, expected_value=expected_value,
        )
        outcome = "failure"
        detail = "ACTION_EFFECT_VERIFICATION_BARRIER_SERVICE_UNAVAILABLE"
    else:
        verification = evaluate_action_effect(
            scene_state,
            action_target,
            effect_kind=effect_kind,
            scene_path=scene_path,
            expected_value=expected_value,
        )
        verification_attempts = 1
        anchor_monotonic, anchor_kind = action_receipt_anchor(action_receipt)
        receipt_identity = frame_identity_from_action_receipt(action_receipt)
        reference_identity = frame_identity_from_scene_state(latest_scene)
        expected_identity = reference_identity if identity_is_complete(reference_identity) else receipt_identity
        if visibility_path and not evaluate_action_effect(owned_baseline, {}, effect_kind="scene_path_equals",
                                                          scene_path=visibility_path, expected_value=True).verified:
            outcome, detail = "failure", "CAUSAL_BASELINE_NOT_VISIBLE"
        elif not verification.ok:
            outcome = "failure"
            detail = verification.reason
        elif verification.verified:
            outcome = "failure"
            detail = "CAUSAL_EFFECT_ALREADY_TRUE_BEFORE_ACTION"
        elif anchor_monotonic is None:
            outcome = "failure"
            detail = "ACTION_EFFECT_VERIFICATION_MONOTONIC_ACTION_ANCHOR_REQUIRED"
        else:
            deadline = started_verify + float(timeout_ms) / 1000.0
            outcome = "timeout"
            detail = "ACTION_EFFECT_VERIFICATION_TIMEOUT"
            wall_end = time.monotonic() + timeout_ms / 1000
            while clock() <= deadline and time.monotonic() <= wall_end:
                snapshot = ctx.control.snapshot()
                if snapshot.get("cancel_requested") or snapshot.get("stop_requested"):
                    outcome = "failure"
                    detail = "ACTION_EFFECT_VERIFICATION_CANCELLED"
                    break
                perception = latest_scene.get("perception") if isinstance(latest_scene.get("perception"), dict) else {}
                manifest = perception.get("frame_manifest") if isinstance(perception, dict) else {}
                previous_captured = 0.0
                if isinstance(manifest, dict):
                    try:
                        previous_captured = float(manifest.get("captured_at_monotonic", 0.0) or 0.0)
                    except (TypeError, ValueError):
                        previous_captured = 0.0
                minimum_delta_ms = max(
                    0.0,
                    (previous_captured - float(anchor_monotonic)) * 1000.0 + 0.001
                    if previous_captured > float(anchor_monotonic)
                    else 0.0,
                )
                remaining_ms = max(1, int((deadline - clock()) * 1000.0))
                request = ObservationBarrierRequest(
                    anchor_monotonic=float(anchor_monotonic),
                    anchor_kind=str(anchor_kind or ""),
                    timeout_ms=remaining_ms,
                    minimum_delta_ms=minimum_delta_ms,
                    require_same_generation=require_same_generation,
                    prefetch_for_next_scene_source=prefetch_for_next_scene_source,
                    expected_identity=expected_identity,
                    run_id=str(ctx.control.run_id or ""),
                    node_id=ctx.current,
                )
                ctx.emit_runtime_event(
                    "action_effect_verification_wait_started",
                    node_id=ctx.current,
                    detail=f"effect={effect_kind} remaining_ms={remaining_ms} minimum_delta_ms={minimum_delta_ms:.3f}",
                    state=str(ctx.control.state),
                    contract=ACTION_EFFECT_VERIFICATION_CONTRACT,
                )
                try:
                    if supplied_post:
                        raw_barrier = owned_post["barrier_result"]
                        supplied_post = False
                    else:
                        raw_barrier = ctx.observation_barrier_awaiter(
                            request=request,
                            cancel_requested=lambda: bool(
                                ctx.control.snapshot().get("cancel_requested", False)
                                or ctx.control.snapshot().get("stop_requested", False)
                            ),
                        )
                except Exception as exc:
                    raw_barrier = {
                        "contract": OBSERVATION_BARRIER_CONTRACT,
                        "ok": False,
                        "status": "failure",
                        "reason": f"ACTION_EFFECT_VERIFICATION_OBSERVATION_EXCEPTION:{type(exc).__name__}:{exc}",
                    }
                last_barrier_result = dict(raw_barrier or {}) if isinstance(raw_barrier, dict) else {}
                barrier_attempts += 1
                barrier_status = str(last_barrier_result.get("status", "failure") or "failure")
                if not bool(last_barrier_result.get("ok", False)) or barrier_status != "fresh":
                    outcome = "timeout" if barrier_status == "timeout" else "failure"
                    detail = str(last_barrier_result.get("reason", "ACTION_EFFECT_VERIFICATION_OBSERVATION_FAILED") or "ACTION_EFFECT_VERIFICATION_OBSERVATION_FAILED")
                    causal_verification = {}
                    break
                if last_barrier_result.get("observed_at_monotonic", 0) > deadline:
                    break  # A late frame cannot change the last in-window verdict.
                latest_scene = dict(last_barrier_result.get("scene_state", {}) or {})
                if visibility_path and not evaluate_action_effect(
                        latest_scene, {}, effect_kind="scene_path_equals", scene_path=visibility_path,
                        expected_value=True).verified:
                    causal_verification = {}
                    outcome, detail = "failure", "CAUSAL_EFFECT_NOT_VISIBLE"
                    break
                verification = evaluate_action_effect(
                    latest_scene,
                    action_target,
                    effect_kind=effect_kind,
                    scene_path=scene_path,
                    expected_value=expected_value,
                )
                change = next((o["source_metadata"] for o in latest_scene.get("observations", {}).values()
                               if o.get("observer_type") == "rgb_discovery" and o["matched"]
                               and "first_change" in o["source_metadata"]
                               and o["output"]["scene_path"] == scene_path), None)
                if change and change["first_change"] <= anchor_monotonic:
                    outcome, detail, causal_verification = "failure", "CHANGE_PREDATES_ACTION", {}
                    break
                source = node.params.get("calibration_source")
                reference = ctx.data_outputs.get(source, {}).get("verification_result", {})
                # A deliberate calibration pulse is not a no-action control.
                if change and any(rect == change["region"] and stamp != reference.get("sample_time") and
                                  0 < anchor_monotonic - stamp <= change["first_change"] - anchor_monotonic
                                  for rect, stamp in change["change_history"]):
                    outcome, detail, causal_verification = "failure", "spurious_ambient", {}
                    break
                verification_attempts += 1
                boundary = causal_scene_boundary(scene_state, latest_scene,
                    run_id=str(ctx.control.run_id), action_id=str(canonical_action.get("action_id", "")),
                    action_started_monotonic=float(anchor_monotonic), now_monotonic=clock(),
                    interrupted=bool(ctx.control.snapshot().get("cancel_requested") or ctx.control.snapshot().get("stop_requested")))
                causal_verification = causal_effect_verdict(boundary,
                    effect_contract=effect_contract,
                    before_satisfied=baseline_verification.verified,
                    after_satisfied=verification.verified,
                    values_observed=bool(baseline_verification.ok and verification.ok
                        and (effect_kind in {"scene_path_equals", "scene_path_not_equals"}
                             and baseline_verification.diagnostics.get("value_observed")
                             and verification.diagnostics.get("value_observed")
                             or effect_kind in {"target_absent", "target_present"}
                             and (baseline_verification.diagnostics.get("target_present") or baseline_verification.diagnostics.get("target_absence_authoritatively_observed"))
                             and (verification.diagnostics.get("target_present") or verification.diagnostics.get("target_absence_authoritatively_observed")))))
                if not verification.ok:
                    outcome = "failure"
                    detail = verification.reason
                    break
                if causal_verification["outcome"] == "CONFIRMED":
                    if change and not calibration:
                        from automation_studio.action_effect_verification import attribute_pixel_change
                        reason = attribute_pixel_change(
                            change, signature=None if source else node.params.get("change_signature"),
                            reference=reference,
                        )
                        if reason:
                            outcome, detail, causal_verification = "failure", reason, {}
                            break
                    outcome = "success"
                    detail = verification.reason
                    break

    if ctx.control.snapshot().get("cancel_requested") or ctx.control.snapshot().get("stop_requested"):
        outcome, detail = "failure", "ACTION_EFFECT_VERIFICATION_CANCELLED"
        if causal_verification:
            causal_verification = causal_effect_verdict(
                {**causal_verification, "admissible": False, "reason": "CAUSAL_RUN_INTERRUPTED"},
                effect_contract=effect_contract,
                before_satisfied=False, after_satisfied=verification.verified, values_observed=False)
    payload = verification.to_dict()
    if change and detail == "UNATTRIBUTED_SCREEN_CHANGE":
        payload.update(effect_region=change["region"], effect_signature=change["signature"])
    if (outcome == "success" and causal_verification.get("outcome") == "CONFIRMED"
            and anchor_kind == "input_dispatch_issued_at_monotonic"):
        captured = latest_scene.get("perception", {}).get("frame_manifest", {}).get("captured_at_monotonic")
        if change:
            captured = change["first_change"]
            payload["effect_region"] = change["region"]
            payload["effect_signature"] = change["signature"]
        if captured and captured > anchor_monotonic:
            payload["observed_effect_latency_ms"] = round((captured - anchor_monotonic) * 1000, 3)
    payload.update({
        "status": "verified" if outcome == "success" else "timeout" if outcome == "timeout" else "failure",
        "verified": bool(outcome == "success" and verification.verified),
        "reason": str(detail),
        "verification_attempts": int(verification_attempts),
        "barrier_attempts": int(barrier_attempts),
        "waited_ms": max(0.0, (clock() - started_verify) * 1000.0),
        "last_barrier_result": dict(last_barrier_result),
        "causal_verification": dict(causal_verification),
    })
    if calibration:
        payload.update(verified=False, causal_verification={}, sample_time=change["first_change"] if change else None,
                       status="observed" if change and outcome == "success" else "unknown")
    ctx.data_outputs[ctx.current] = {
        "result": dict(payload),
        "verification_result": dict(payload),
        "scene_state": dict(latest_scene),
        "verified": bool(payload.get("verified", False)),
        "timed_out": bool(outcome == "timeout"),
    }
    if not calibration:
        ctx.task_progress.record_verifier(ctx.current, payload, run_id=ctx.control.run_id,
                                 action_id=canonical_action.get("action_id", ""))
    ctx.logs.append(
        f"[ACTION_EFFECT_VERIFICATION] {ctx.current} effect={effect_kind} outcome={outcome} "
        f"attempts={verification_attempts} barrier_attempts={barrier_attempts} {detail}"
    )
    ctx.emit_runtime_event(
        "calibration_sample" if calibration else "action_effect_verified" if outcome == "success" else "action_effect_verification_timeout" if outcome == "timeout" else "action_effect_verification_failed",
        node_id=ctx.current,
        detail=str(detail),
        state=str(ctx.control.state),
        outcome=outcome,
        effect_kind=effect_kind,
        verification_result=dict(payload),
        real_input=False,
    )
    return _StepResult(outcome=outcome, detail=detail)
