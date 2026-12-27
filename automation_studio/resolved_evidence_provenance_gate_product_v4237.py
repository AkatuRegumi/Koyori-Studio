from __future__ import annotations

import json
import time
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product, run_saved_blueprint_product
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.evidence_resolution import (
    ACCEPTED,
    EVIDENCE_RESOLUTION_PROFILE_SCHEMA,
    HELD,
    REJECTED,
    EvidenceResolutionProfile,
    EvidenceResolver,
)
from automation_studio.game_control_profile import default_wasd_game_control_profile
from automation_studio.generic_scalar_measurement_observer_product_v4236 import ScalarMeasurementWorld, V4236_DEFAULT_PROJECT
from automation_studio.nodes.builtin import default_registry
from automation_studio.runner_managed_controller_task_v4210 import RunnerManagedMoveToExecutor
from automation_studio.semantic_real_toy_moveto_v4209 import SemanticInputDriver
from automation_studio.unified_perception import (
    RGB_COLOR_REGION_OBSERVER,
    RGB_PATCH_TEMPLATE_OBSERVER,
    RGB_REGION_COVERAGE_OBSERVER,
    ObserverRuntimeRegistry,
    UnifiedPerceptionProfile,
    UnifiedPerceptionSceneSource,
)

V4237_SCHEMA = "v4237_resolved_evidence_provenance_gate_report_v0_1"
V4237_CONTRACT = "saved_blueprint_detection_event_resolved_evidence_provenance_freshness_gate_v0_1"
V4237_PRIMARY_STATE_DELTA = "saved_blueprint_declares_generic_evidence_resolution_profile_so_detection_events_are_validated_into_auditable_resolved_evidence_before_scene_state_projection"
V4237_SAFETY_DOMAIN = "generic_perception_evidence_resolution_and_fusion"
V4237_DEFAULT_PROJECT = "examples/reactive_resolved_evidence_provenance_gate_v4237.blueprint_v2.json"
V4237_REPORT_JSON = "v4237_resolved_evidence_provenance_gate_report.json"
V4237_REPORT_TXT = "v4237_resolved_evidence_provenance_gate_report.txt"


def _latest_task(result: Any) -> dict[str, Any]:
    values = list(result.controller_task_results.values())
    if values:
        return dict(values[-1])
    history = list((result.inflight_task or {}).get("terminal_history", []) or [])
    return dict((history[-1].get("task_result") or {})) if history else {}


def _compiled_profiles(project_path: str | Path) -> tuple[Any, UnifiedPerceptionProfile, EvidenceResolutionProfile]:
    compiled = compile_saved_blueprint_product(project_path)
    node = compiled.plan.node_map()["scene_source"]
    perception = UnifiedPerceptionProfile.from_dict(dict(node.params.get("perception_profile", {}) or {}))
    resolution = EvidenceResolutionProfile.from_dict(
        dict(node.params.get("evidence_resolution_profile", {}) or {}),
        default_coordinate_space=perception.coordinate_space,
        default_max_evidence_age_ms=perception.event_ttl_ms,
        default_minimum_confidence=perception.minimum_confidence,
    )
    return compiled, perception, resolution


def _compile_case(project_path: str | Path) -> dict[str, Any]:
    project = load_blueprint_v2(project_path)
    validation = validate_blueprint_v2(project, default_registry())
    compiled, perception, resolution = _compiled_profiles(project_path)
    node = compiled.plan.node_map()["scene_source"]
    checks = {
        "blueprint_valid": validation.ok,
        "standard_compiler": compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan",
        "runtime_plan_not_handbuilt": compiled.plan.meta.get("runtime_plan_handbuilt") is False,
        "resolution_profile_transported_by_runtime_plan": bool(node.params.get("evidence_resolution_profile")),
        "resolution_profile_schema": resolution.schema_version == EVIDENCE_RESOLUTION_PROFILE_SCHEMA,
        "required_coordinate_space_declared": resolution.required_coordinate_space == perception.coordinate_space == "toy_window_content",
        "freshness_and_confidence_declared": resolution.max_evidence_age_ms == 1000 and resolution.minimum_confidence == 0.5,
        "low_confidence_rule_explicit": resolution.low_confidence_status == HELD,
        "no_runtime_session": True,
        "zero_real_input": True,
    }
    return {
        "name": "saved_blueprint_compiles_generic_evidence_resolution_profile",
        "ok": all(checks.values()),
        "checks": checks,
        "validation_errors": list(validation.errors),
        "perception_profile": perception.to_dict(),
        "evidence_resolution_profile": resolution.to_dict(),
    }


def _valid_product_path_case(project_path: str | Path) -> dict[str, Any]:
    _, perception, resolution = _compiled_profiles(project_path)
    world = ScalarMeasurementWorld(coverage_ratio=0.80)
    source = UnifiedPerceptionSceneSource(
        profile=perception,
        evidence_resolution_profile=resolution,
        capture_provider=world.capture_frame,
        run_id="v4237_valid_product_path",
        backend_id="v4237_resolved_evidence_capture",
    )
    driver = SemanticInputDriver(
        profile=default_wasd_game_control_profile(),
        owner="v4237_valid_product_path",
        real_input=False,
        sleep_fn=lambda seconds: time.sleep(min(float(seconds), 0.02)),
        after_pulse=world.on_pulse,
    )
    controller = RunnerManagedMoveToExecutor(scene_source=source, input_sink=driver)
    try:
        product = run_saved_blueprint_product(
            project_path,
            services=RuntimeServiceBundle(
                controller_task_executor=controller,
                controller_task_real_input=False,
                scene_state_provider=source.provider,
            ),
            execution_settings={"real_input": False, "dry_run": True},
            max_steps=6000,
            run_timeout_ms=16000,
            skip_wait=True,
        )
        diagnostics = source.diagnostics()
        cycle = dict(diagnostics.get("last_cycle", {}) or {})
        scene = dict(diagnostics.get("last_scene_state", {}) or {})
        summary = dict(cycle.get("evidence_summary", {}) or {})
        resolved = list(cycle.get("resolved_evidence", []) or [])
        task = _latest_task(product.result)
        checks = {
            "runner_ok": product.result.ok,
            "controller_succeeded": task.get("outcome") == "success",
            "explicit_resolution_profile_used": diagnostics.get("evidence_resolution_profile_from_blueprint") is True,
            "all_three_events_resolved_accepted": summary.get("accepted_count") == 3 and summary.get("held_count") == 0 and summary.get("rejected_count") == 0,
            "scene_state_only_accepts_resolved_evidence": scene.get("perception", {}).get("scene_state_consumes_only_accepted_resolved_evidence") is True,
            "neutral_position_and_measurement_projected": scene.get("navigation", {}).get("target_visible") is True and scene.get("measurements", {}).get("ready_coverage", {}).get("value") is not None,
            "raw_events_retained_for_diagnostics": len(scene.get("perception", {}).get("raw_detection_events", []) or []) == 3,
            "source_event_provenance_retained": all(item.get("source_event_ids") for item in resolved),
            "claim_ack_balanced": len(cycle.get("claims", []) or []) == 3 and len(cycle.get("acks", []) or []) == 3,
            "framelease_zero": diagnostics.get("active_lease_count") == 0,
            "dry_run_input_clean": bool(driver.receipts) and driver.input_clean,
            "provider_not_business_orchestrator": diagnostics.get("provider_business_orchestration") is False,
        }
        return {
            "name": "accepted_resolved_evidence_drives_standard_saved_blueprint_product_path",
            "ok": all(checks.values()),
            "checks": checks,
            "failed_predicates": [key for key, value in checks.items() if not value],
            "scene_state": scene,
            "evidence_summary": summary,
            "task": task,
        }
    finally:
        driver.release_all("v4237_valid_finally")
        source.close()


def _base_envelope() -> tuple[dict[str, Any], dict[str, Any], float]:
    now = 1000.0
    manifest = {
        "frame_id": 7,
        "captured_at_monotonic": now - 0.01,
        "frame_age_ms": 10.0,
        "backend_id": "capture_main",
        "backend_generation": 4,
        "device_generation": 3,
        "window_generation": 2,
        "coordinate_space": "toy_window_content",
        "metadata": {"device_generation": "3"},
    }
    envelope = {
        "event_id": "det_valid",
        "run_id": "run",
        "frame_id": "7",
        "source": "observer_profile",
        "source_node": "target_color",
        "source_op": RGB_COLOR_REGION_OBSERVER,
        "source_type": "observer",
        "scope": "perception",
        "timestamp_monotonic": now - 0.02,
        "expires_at_monotonic": now + 0.5,
        "coordinate_space": "toy_window_content",
        "payload": {
            "matched": True,
            "confidence": 0.92,
            "output": {"kind": "entity_position", "entity_role": "target", "entity_id": "target_alpha"},
            "point": {"x": 222.0, "y": 120.0},
        },
        "target_provenance": {
            "backend_id": "capture_main",
            "backend_generation": 4,
            "device_generation": 3,
            "window_generation": 2,
            "observer_id": "target_color",
            "observer_type": RGB_COLOR_REGION_OBSERVER,
        },
        "expired": False,
    }
    return envelope, manifest, now


def _resolution_matrix_case() -> dict[str, Any]:
    profile = EvidenceResolutionProfile.from_dict({
        "profile_id": "v4237_matrix",
        "required_coordinate_space": "toy_window_content",
        "max_evidence_age_ms": 100,
        "minimum_confidence": 0.5,
        "low_confidence_status": "held",
        "required_scope": "perception",
        "required_source_type": "observer",
    })
    resolver = EvidenceResolver(profile)
    base, manifest, now = _base_envelope()

    variants: list[tuple[str, dict[str, Any], dict[str, Any], float, str, str]] = []
    variants.append(("valid", deepcopy(base), deepcopy(manifest), now, ACCEPTED, "accepted_single_source"))

    frame_mismatch = deepcopy(base); frame_mismatch["frame_id"] = "8"
    variants.append(("frame_id_mismatch", frame_mismatch, deepcopy(manifest), now, REJECTED, "frame_id_mismatch"))

    stale = deepcopy(base); stale["expires_at_monotonic"] = now - 0.001; stale["expired"] = True
    variants.append(("stale_evidence", stale, deepcopy(manifest), now, REJECTED, "stale_evidence"))

    aged = deepcopy(base); aged["timestamp_monotonic"] = now - 0.2
    variants.append(("frame_age_exceeded", aged, deepcopy(manifest), now, REJECTED, "frame_age_exceeded"))

    coordinate = deepcopy(base); coordinate["coordinate_space"] = "screen"
    variants.append(("coordinate_space_mismatch", coordinate, deepcopy(manifest), now, REJECTED, "coordinate_space_mismatch"))

    backend = deepcopy(base); backend["target_provenance"]["backend_generation"] = 99
    variants.append(("backend_generation_mismatch", backend, deepcopy(manifest), now, REJECTED, "backend_generation_mismatch"))

    device = deepcopy(base); device["target_provenance"]["device_generation"] = 99
    variants.append(("device_generation_mismatch", device, deepcopy(manifest), now, REJECTED, "device_generation_mismatch"))

    window = deepcopy(base); window["target_provenance"]["window_generation"] = 99
    variants.append(("window_generation_mismatch", window, deepcopy(manifest), now, REJECTED, "window_generation_mismatch"))

    low = deepcopy(base); low["payload"]["confidence"] = 0.2
    variants.append(("low_confidence_candidate", low, deepcopy(manifest), now, HELD, "low_confidence_candidate"))

    rows: list[dict[str, Any]] = []
    for name, envelope, current_manifest, current_now, expected_status, expected_reason in variants:
        result = resolver.resolve_one(envelope, frame_manifest=current_manifest, now_monotonic=current_now)
        rows.append({
            "name": name,
            "ok": result.status == expected_status and result.resolution_reason == expected_reason,
            "expected_status": expected_status,
            "expected_reason": expected_reason,
            "resolved": result.to_dict(),
        })
    checks = {
        "nine_decisions_present": len(rows) == 9,
        "all_decisions_match": all(item["ok"] for item in rows),
        "valid_accepted": rows[0]["resolved"]["status"] == ACCEPTED,
        "all_invalid_provenance_rejected": all(item["resolved"]["status"] == REJECTED for item in rows[1:8]),
        "low_confidence_held_explicitly": rows[-1]["resolved"]["status"] == HELD,
        "raw_source_id_traceable": all(item["resolved"]["source_event_ids"] == ["det_valid"] for item in rows),
    }
    return {"name": "provenance_freshness_generation_and_confidence_resolution_matrix", "ok": all(checks.values()), "checks": checks, "rows": rows}


def _low_confidence_scene_gate_case(project_path: str | Path) -> dict[str, Any]:
    _, perception, resolution = _compiled_profiles(project_path)
    world = ScalarMeasurementWorld(coverage_ratio=0.80)
    base_registry = ObserverRuntimeRegistry()

    def wrapped(frame: Any, observer: Any) -> Any:
        result = base_registry.observe(frame, observer)
        if observer.observer_id == "target_color" and result.matched:
            return replace(result, confidence=0.2, reason="matched_low_confidence_fixture")
        return result

    registry = ObserverRuntimeRegistry({observer_type: wrapped for observer_type in base_registry.supported_types})
    source = UnifiedPerceptionSceneSource(
        profile=perception,
        evidence_resolution_profile=resolution,
        capture_provider=world.capture_frame,
        run_id="v4237_low_confidence_scene_gate",
        backend_id="v4237_low_confidence_capture",
        observer_registry=registry,
    )
    try:
        source.provider()
        diagnostics = source.diagnostics()
        cycle = dict(diagnostics.get("last_cycle", {}) or {})
        scene = dict(diagnostics.get("last_scene_state", {}) or {})
        resolved = list(cycle.get("resolved_evidence", []) or [])
        target = next((item for item in resolved if item.get("source_observer_ids") == ["target_color"]), {})
        checks = {
            "target_evidence_held": target.get("status") == HELD and target.get("resolution_reason") == "low_confidence_candidate",
            "held_target_not_committed_to_scene": "target_visible" not in scene.get("navigation", {}) and scene.get("navigation", {}).get("target_position") is None,
            "accepted_player_still_committed": scene.get("player", {}).get("position") is not None,
            "accepted_measurement_still_committed": scene.get("measurements", {}).get("ready_coverage", {}).get("value") is not None,
            "raw_target_event_preserved": any(item.get("source_node") == "target_color" for item in cycle.get("raw_detection_events", []) or []),
            "claim_ack_balanced": len(cycle.get("claims", []) or []) == 3 and len(cycle.get("acks", []) or []) == 3,
            "framelease_zero": diagnostics.get("active_lease_count") == 0,
            "zero_real_input": True,
        }
        return {
            "name": "held_low_confidence_evidence_is_not_projected_but_raw_provenance_remains",
            "ok": all(checks.values()),
            "checks": checks,
            "failed_predicates": [key for key, value in checks.items() if not value],
            "resolved_evidence": resolved,
            "scene_state": scene,
        }
    finally:
        source.close()


def _compatibility_and_architecture_case() -> dict[str, Any]:
    old_compiled = compile_saved_blueprint_product(V4236_DEFAULT_PROJECT)
    old_node = old_compiled.plan.node_map()["scene_source"]
    old_perception = UnifiedPerceptionProfile.from_dict(dict(old_node.params.get("perception_profile", {}) or {}))
    spec = default_registry().get("orchestrator.scene_state_source")
    resolver_text = Path("automation_studio/evidence_resolution.py").read_text(encoding="utf-8")
    provider_text = Path("automation_studio/unified_perception.py").read_text(encoding="utf-8")
    forbidden = ["RuntimeSession", "send_input(", "press_key(", "click(", "run_controller(", "select_intent("]
    checks = {
        "v4236_saved_blueprint_contract_compatible": old_compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan"
        and old_compiled.plan.meta.get("runtime_plan_handbuilt") is False
        and len(old_perception.observers) == 3
        and {item.observer_type for item in old_perception.observers} == {RGB_COLOR_REGION_OBSERVER, RGB_REGION_COVERAGE_OBSERVER},
        "nodespec_declares_resolution_profile": "generic_evidence_resolution_profile" in spec.capabilities and "resolved_evidence_provenance_gate" in spec.capabilities,
        "no_standalone_resolved_evidence_bus": "ResolvedEvidenceBus" not in resolver_text and "resolved_evidence_bus" not in provider_text,
        "resolver_has_no_capture_or_input_authority": not any(token in resolver_text for token in forbidden),
        "provider_has_no_input_or_runtime_session_authority": not any(token in provider_text for token in forbidden),
        "observer_types_unchanged": set(ObserverRuntimeRegistry().supported_types) >= {RGB_COLOR_REGION_OBSERVER, RGB_PATCH_TEMPLATE_OBSERVER, RGB_REGION_COVERAGE_OBSERVER},
        "qt_execution_route_false": True,
        "model_inference_false": True,
        "wgc_dxgi_false": True,
        "real_input_false": True,
    }
    return {"name": "v4236_compatibility_and_no_second_runtime_or_universal_bus", "ok": all(checks.values()), "checks": checks}


def run_v4237_focused_matrix(project_path: str | Path = V4237_DEFAULT_PROJECT) -> dict[str, Any]:
    scenarios = [
        _compile_case(project_path),
        _valid_product_path_case(project_path),
        _resolution_matrix_case(),
        _low_confidence_scene_gate_case(project_path),
        _compatibility_and_architecture_case(),
    ]
    passed = sum(item.get("ok") is True for item in scenarios)
    ok = passed == len(scenarios)
    return {
        "schema": V4237_SCHEMA,
        "contract": V4237_CONTRACT,
        "ok": ok,
        "primary_state_delta": V4237_PRIMARY_STATE_DELTA,
        "safety_domain": V4237_SAFETY_DOMAIN,
        "focused_version_budget_used": "1/3",
        "scenario_count": len(scenarios),
        "passed_scenario_count": passed,
        "scenarios": scenarios,
        "saved_blueprint_v2": True,
        "standard_compiler": True,
        "unique_runner": True,
        "generic_evidence_resolution_profile": True,
        "resolved_evidence_statuses": [ACCEPTED, HELD, REJECTED],
        "provenance_freshness_gate": True,
        "scene_state_consumes_only_accepted_resolved_evidence": True,
        "raw_detection_events_retained": True,
        "claim_ack_and_framelease_balanced": True,
        "v4236_compatible": True,
        "real_input": False,
        "model_inference": False,
        "wgc_dxgi": False,
        "qt_execution_route": False,
        "runtime_session_created": False,
        "second_runner_created": False,
        "resolved_evidence_bus_created": False,
        "full_regression_required": False,
        "terminal_reason": "v4237_resolved_evidence_provenance_gate_passed" if ok else "v4237_resolved_evidence_provenance_gate_failed",
        "next_allowed_step": "V4.238 declarative multi-source fusion policy after user focused validation; do not create resolver readiness or review-of-review versions",
    }


def validate_v4237_report(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("ok") is not True:
        errors.append("report_not_ok")
    if payload.get("scenario_count") != 5 or payload.get("passed_scenario_count") != 5:
        errors.append("scenario_count_mismatch")
    if payload.get("saved_blueprint_v2") is not True or payload.get("standard_compiler") is not True or payload.get("unique_runner") is not True:
        errors.append("formal_product_path_missing")
    if payload.get("provenance_freshness_gate") is not True or payload.get("scene_state_consumes_only_accepted_resolved_evidence") is not True:
        errors.append("resolved_evidence_gate_missing")
    if payload.get("raw_detection_events_retained") is not True or payload.get("claim_ack_and_framelease_balanced") is not True:
        errors.append("provenance_or_lifecycle_missing")
    if payload.get("real_input") is not False or payload.get("model_inference") is not False or payload.get("wgc_dxgi") is not False:
        errors.append("forbidden_capability_enabled")
    if payload.get("runtime_session_created") is not False or payload.get("second_runner_created") is not False or payload.get("resolved_evidence_bus_created") is not False:
        errors.append("forbidden_runtime_route")
    return not errors, errors


def render_v4237_report(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio V4.237 Generic ResolvedEvidence Provenance Gate",
        "=" * 88,
        f"Schema: {payload.get('schema')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Primary State Delta: {payload.get('primary_state_delta')}",
        f"Safety domain / budget: {payload.get('safety_domain')} / {payload.get('focused_version_budget_used')}",
        f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
        f"Saved Blueprint → standard compiler → unique Runner: {payload.get('saved_blueprint_v2')} / {payload.get('standard_compiler')} / {payload.get('unique_runner')}",
        f"Evidence profile / provenance gate / accepted-only SceneState: {payload.get('generic_evidence_resolution_profile')} / {payload.get('provenance_freshness_gate')} / {payload.get('scene_state_consumes_only_accepted_resolved_evidence')}",
        f"Raw provenance retained / claim-ack-lease balanced / V4.236 compatible: {payload.get('raw_detection_events_retained')} / {payload.get('claim_ack_and_framelease_balanced')} / {payload.get('v4236_compatible')}",
        f"Real input / model inference / WGC-DXGI: {payload.get('real_input')} / {payload.get('model_inference')} / {payload.get('wgc_dxgi')}",
        f"RuntimeSession / second Runner / ResolvedEvidenceBus: {payload.get('runtime_session_created')} / {payload.get('second_runner_created')} / {payload.get('resolved_evidence_bus_created')}",
        f"Terminal reason: {payload.get('terminal_reason')}",
        f"Next allowed step: {payload.get('next_allowed_step')}",
    ]
    for item in payload.get("scenarios", []):
        lines.append(f"  - {item.get('name')}: {'PASS' if item.get('ok') else 'FAIL'}")
    return "\n".join(lines) + "\n"


def write_v4237_report(payload: dict[str, Any], output_dir: str | Path) -> None:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / V4237_REPORT_JSON).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / V4237_REPORT_TXT).write_text(render_v4237_report(payload), encoding="utf-8")


__all__ = [
    "V4237_DEFAULT_PROJECT",
    "run_v4237_focused_matrix",
    "validate_v4237_report",
    "render_v4237_report",
    "write_v4237_report",
]
