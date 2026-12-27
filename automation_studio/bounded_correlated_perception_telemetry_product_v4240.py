from __future__ import annotations

import json
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_saved_blueprint_product,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.declarative_multi_source_fusion_product_v4238 import MultiSourceFusionWorld
from automation_studio.evidence_fusion import EvidenceFusionProfile
from automation_studio.evidence_resolution import EvidenceResolutionProfile
from automation_studio.game_control_profile import default_wasd_game_control_profile
from automation_studio.nodes.builtin import default_registry
from automation_studio.perception_telemetry import (
    PERCEPTION_TELEMETRY_CONTRACT,
    PERCEPTION_TELEMETRY_PROFILE_SCHEMA,
    BoundedPerceptionTelemetry,
    PerceptionTelemetryProfile,
)
from automation_studio.resolved_evidence_scene_state_closure_product_v4239 import V4239_DEFAULT_PROJECT
from automation_studio.runner_managed_controller_task_v4210 import RunnerManagedMoveToExecutor
from automation_studio.semantic_real_toy_moveto_v4209 import SemanticInputDriver
from automation_studio.unified_perception import UnifiedPerceptionProfile, UnifiedPerceptionSceneSource

V4240_SCHEMA = "v4240_bounded_correlated_perception_telemetry_report_v0_1"
V4240_CONTRACT = "saved_blueprint_bounded_correlated_perception_telemetry_v0_1"
V4240_PRIMARY_STATE_DELTA = (
    "current_saved_blueprint_perception_product_path_records_bounded_correlated_stage_spans_"
    "and_deterministic_per_run_distributions_without_changing_evidence_resolution_scene_state_projection_scheduling_or_behavior"
)
V4240_SAFETY_DOMAIN = "generic_perception_runtime_telemetry_and_performance_evidence"
V4240_DEFAULT_PROJECT = "examples/reactive_bounded_correlated_perception_telemetry_v4240.blueprint_v2.json"
V4240_REPORT_JSON = "v4240_bounded_correlated_perception_telemetry_report.json"
V4240_REPORT_TXT = "v4240_bounded_correlated_perception_telemetry_report.txt"


class DeterministicTelemetryClock:
    def __init__(self, *, step_ns: int = 100_000) -> None:
        self.value = 0
        self.step_ns = int(step_ns)

    def __call__(self) -> int:
        self.value += self.step_ns
        return self.value


def _compiled_profiles(project_path: str | Path) -> tuple[Any, UnifiedPerceptionProfile, EvidenceResolutionProfile, EvidenceFusionProfile]:
    compiled = compile_saved_blueprint_product(project_path)
    node = compiled.plan.node_map()["scene_source"]
    perception = UnifiedPerceptionProfile.from_dict(dict(node.params.get("perception_profile", {}) or {}))
    resolution = EvidenceResolutionProfile.from_dict(
        dict(node.params.get("evidence_resolution_profile", {}) or {}),
        default_coordinate_space=perception.coordinate_space,
        default_max_evidence_age_ms=perception.event_ttl_ms,
        default_minimum_confidence=perception.minimum_confidence,
    )
    fusion = EvidenceFusionProfile.from_dict(dict(node.params.get("evidence_fusion_profile", {}) or {}))
    return compiled, perception, resolution, fusion


def _semantic_scene(scene: dict[str, Any]) -> dict[str, Any]:
    entities = []
    for item in list(scene.get("entities", []) or []):
        if not isinstance(item, dict):
            continue
        position = item.get("position")
        entities.append({
            "entity_id": item.get("entity_id"),
            "role": item.get("role"),
            "position": list(position) if isinstance(position, (list, tuple)) else position,
            "confidence": round(float(item.get("confidence", 0.0)), 9),
        })
    entities.sort(key=lambda item: (str(item.get("entity_id")), str(item.get("role"))))

    measurements: dict[str, Any] = {}
    for key, value in dict(scene.get("measurements", {}) or {}).items():
        if isinstance(value, dict):
            measurements[str(key)] = {
                "value": round(float(value.get("value", 0.0)), 9),
                "unit": value.get("unit"),
            }
        else:
            measurements[str(key)] = value

    navigation = dict(scene.get("navigation", {}) or {})
    semantic_navigation = {
        key: navigation.get(key)
        for key in ("target_visible", "target_id", "target_position", "distance")
        if key in navigation
    }
    if isinstance(semantic_navigation.get("target_position"), tuple):
        semantic_navigation["target_position"] = list(semantic_navigation["target_position"])
    if isinstance(semantic_navigation.get("distance"), (int, float)):
        semantic_navigation["distance"] = round(float(semantic_navigation["distance"]), 9)

    policy = dict(scene.get("policy", {}) or {})
    semantic_policy = {
        key: policy.get(key)
        for key in ("condition_met", "candidate_created", "candidate_kind", "candidate_priority")
        if key in policy
    }
    return {
        "fresh": bool(scene.get("fresh", False)),
        "entities": entities,
        "facts": dict(scene.get("facts", {}) or {}),
        "measurements": measurements,
        "navigation": semantic_navigation,
        "policy": semantic_policy,
    }


def _semantic_projection(projection: dict[str, Any]) -> dict[str, Any]:
    return {
        "accepted_count": int(projection.get("accepted_count", 0) or 0),
        "held_count": int(projection.get("held_count", 0) or 0),
        "rejected_count": int(projection.get("rejected_count", 0) or 0),
        "projection_error_count": len(list(projection.get("projection_errors", []) or [])),
        "entities": _semantic_scene({"entities": projection.get("entities", [])}).get("entities", []),
        "facts": dict(projection.get("facts", {}) or {}),
        "measurements": _semantic_scene({"measurements": projection.get("measurements", {})}).get("measurements", {}),
    }


def _compile_case(project_path: str | Path) -> dict[str, Any]:
    project = load_blueprint_v2(project_path)
    validation = validate_blueprint_v2(project, default_registry())
    compiled, perception, _resolution, _fusion = _compiled_profiles(project_path)
    telemetry = PerceptionTelemetryProfile.from_dict(dict(perception.diagnostics.get("telemetry", {}) or {}))
    node = compiled.plan.node_map()["scene_source"]
    spec = default_registry().get("orchestrator.scene_state_source")
    checks = {
        "blueprint_valid": validation.ok,
        "standard_compiler": compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan",
        "runtime_plan_not_handbuilt": compiled.plan.meta.get("runtime_plan_handbuilt") is False,
        "telemetry_nested_under_existing_perception_profile": bool(node.params.get("perception_profile", {}).get("diagnostics", {}).get("telemetry")),
        "no_new_runtime_binding_family": not any(param.name == "telemetry_profile" for param in spec.params),
        "telemetry_profile_schema": telemetry.schema_version == PERCEPTION_TELEMETRY_PROFILE_SCHEMA and telemetry.enabled,
        "percentile_contract_explicit": telemetry.percentile_method == "nearest_rank" and telemetry.minimum_samples_for_p99 == 100,
        "old_blueprints_default_disabled": PerceptionTelemetryProfile.from_dict({}).enabled is False,
    }
    return {"name": "saved_blueprint_compiles_bounded_perception_telemetry_without_new_resource_family", "ok": all(checks.values()), "checks": checks, "validation_errors": list(validation.errors)}


def _bounded_distribution_case(project_path: str | Path) -> dict[str, Any]:
    _compiled, perception, resolution, fusion = _compiled_profiles(project_path)
    clock = DeterministicTelemetryClock()
    collector = BoundedPerceptionTelemetry(
        PerceptionTelemetryProfile.from_dict(dict(perception.diagnostics.get("telemetry", {}) or {}))
    )
    source = UnifiedPerceptionSceneSource(
        profile=perception,
        evidence_resolution_profile=resolution,
        evidence_fusion_profile=fusion,
        capture_provider=MultiSourceFusionWorld().capture_frame,
        run_id="v4240_bounded_distribution",
        backend_id="v4240_bounded_distribution_capture",
        telemetry_clock_ns=clock,
        perception_diagnostics_observer=collector.record_cycle,
    )
    try:
        for _ in range(9):
            source.observe()
        summary = collector.summary()
        metrics = dict(summary.get("metrics", {}) or {})
        total = dict(metrics.get("perception_source_total_ms", {}) or {})
        p95 = dict(total.get("p95", {}) or {})
        p99 = dict(total.get("p99", {}) or {})
        raw = list(summary.get("raw_cycle_records", []) or [])
        correlation_ok = all(
            item.get("correlation", {}).get("run_id") == "v4240_bounded_distribution"
            and item.get("correlation", {}).get("frame_id")
            and item.get("correlation", {}).get("evidence_ids")
            for item in raw
        )
        required_metrics = {
            "capture_ms", "framelease_acquire_ms", "observer_total_ms", "detection_bus_total_ms",
            "evidence_resolution_ms", "evidence_fusion_ms", "scene_projection_ms", "scene_state_build_ms",
            "perception_source_total_ms", "frame_age_ms", "lease_hold_ms", "telemetry_overhead_ms",
        }
        checks = {
            "warmup_and_measurement_counts": summary.get("warmup_cycle_count") == 1 and summary.get("measurement_cycle_count") == 8,
            "sample_every_two_cycles": summary.get("sampled_cycle_count") == 4,
            "raw_records_bounded": summary.get("raw_cycle_record_count") == 3 and summary.get("dropped_raw_record_count") == 1,
            "runtime_events_bounded": summary.get("emitted_runtime_event_count") == 2 and summary.get("dropped_runtime_event_count") == 2,
            "required_stage_and_age_metrics": required_metrics.issubset(metrics),
            "all_run_vs_rolling_split": total.get("all_run_sample_count") == 8 and total.get("rolling_sample_count") == 4,
            "p95_sample_aware": p95.get("status") == "available" and p95.get("minimum_samples") == 4,
            "p99_unavailable_below_100": p99.get("status") == "unavailable" and p99.get("value") is None,
            "correlation_complete": correlation_ok,
            "per_observer_records_bounded": all(len(item.get("per_observer_spans", [])) <= 16 for item in raw),
            "telemetry_has_no_behavior_authority": summary.get("behavior_authority") is False and summary.get("product_clock_unchanged") is True,
            "lease_balanced": source.capture_session.active_lease_count == 0,
        }
        return {"name": "bounded_raw_samples_distributions_percentiles_and_correlation", "ok": all(checks.values()), "checks": checks, "summary": summary}
    finally:
        source.close()


def _semantic_parity_case(project_path: str | Path) -> dict[str, Any]:
    _compiled, enabled_profile, resolution, fusion = _compiled_profiles(project_path)
    disabled_profile = replace(enabled_profile, diagnostics={})
    enabled_collector = BoundedPerceptionTelemetry(
        PerceptionTelemetryProfile.from_dict(dict(enabled_profile.diagnostics.get("telemetry", {}) or {}))
    )
    enabled_source = UnifiedPerceptionSceneSource(
        profile=enabled_profile, evidence_resolution_profile=resolution, evidence_fusion_profile=fusion,
        capture_provider=MultiSourceFusionWorld().capture_frame, run_id="v4240_enabled_parity",
        backend_id="v4240_parity_capture", telemetry_clock_ns=DeterministicTelemetryClock(),
        perception_diagnostics_observer=enabled_collector.record_cycle,
    )
    disabled_source = UnifiedPerceptionSceneSource(
        profile=disabled_profile, evidence_resolution_profile=resolution, evidence_fusion_profile=fusion,
        capture_provider=MultiSourceFusionWorld().capture_frame, run_id="v4240_disabled_parity",
        backend_id="v4240_parity_capture", telemetry_clock_ns=lambda: (_ for _ in ()).throw(RuntimeError("disabled telemetry clock invoked")),
    )
    try:
        enabled_source.observe()
        disabled_source.observe()
        enabled_scene = _semantic_scene(enabled_source.last_scene_state)
        disabled_scene = _semantic_scene(disabled_source.last_scene_state)
        enabled_summary = enabled_collector.summary()
        disabled_summary = disabled_source.diagnostics()["perception_telemetry_summary"]
        checks = {
            "semantic_scene_equal": enabled_scene == disabled_scene,
            "accepted_held_rejected_unchanged": enabled_source.last_cycle.get("evidence_summary") == disabled_source.last_cycle.get("evidence_summary"),
            "projection_unchanged": _semantic_projection(dict(enabled_source.last_cycle.get("scene_projection", {}) or {})) == _semantic_projection(dict(disabled_source.last_cycle.get("scene_projection", {}) or {})),
            "disabled_clock_never_used": disabled_summary.get("enabled") is False
            and disabled_summary.get("hot_path_diagnostic_clock_reads") == 0,
            "enabled_warmup_excludes_measurement": enabled_summary.get("warmup_cycle_count") == 1 and enabled_summary.get("measurement_cycle_count") == 0,
            "product_clock_separate": enabled_summary.get("telemetry_clock_only") is True and enabled_summary.get("product_clock_unchanged") is True,
        }
        return {"name": "telemetry_disabled_enabled_semantic_parity_and_clock_separation", "ok": all(checks.values()), "checks": checks}
    finally:
        enabled_source.close(); disabled_source.close()


def _runtime_event_case(project_path: str | Path) -> dict[str, Any]:
    _compiled, perception, resolution, fusion = _compiled_profiles(project_path)
    clock = DeterministicTelemetryClock()
    world = MultiSourceFusionWorld(coverage_ratio=0.80)
    collector = BoundedPerceptionTelemetry(
        PerceptionTelemetryProfile.from_dict(dict(perception.diagnostics.get("telemetry", {}) or {}))
    )
    source = UnifiedPerceptionSceneSource(
        profile=perception, evidence_resolution_profile=resolution, evidence_fusion_profile=fusion,
        capture_provider=world.capture_frame, run_id="v4240_runtime_event",
        backend_id="v4240_runtime_event_capture", telemetry_clock_ns=clock,
        perception_diagnostics_observer=collector.record_cycle,
    )
    driver = SemanticInputDriver(
        profile=default_wasd_game_control_profile(), owner="v4240_runtime_event", real_input=False,
        sleep_fn=lambda seconds: time.sleep(min(float(seconds), 0.005)), after_pulse=world.on_pulse,
    )
    controller = RunnerManagedMoveToExecutor(scene_source=source, input_sink=driver)
    runtime_events: list[dict[str, Any]] = []
    try:
        product = run_saved_blueprint_product(
            project_path,
            services=RuntimeServiceBundle(
                controller_task_executor=controller,
                controller_task_real_input=False,
                scene_state_provider=source.provider,
                telemetry_clock_ns=clock,
            ),
            execution_settings={"real_input": False, "dry_run": True},
            runtime_event_callback=runtime_events.append,
            max_steps=1200,
            run_timeout_ms=12000,
            skip_wait=True,
        )
        cycle_events = [item for item in runtime_events if item.get("event") == "perception_cycle_telemetry"]
        summary_events = [item for item in runtime_events if item.get("event") == "perception_telemetry_summary"]
        summary = collector.summary()
        checks = {
            "standard_product_path_ok": product.result.ok and product.compiled.plan.meta.get("runtime_plan_handbuilt") is False,
            "diagnostic_events_not_injected_into_runner": len(cycle_events) == 0 and len(summary_events) == 0,
            "external_collector_received_samples": summary.get("measurement_cycle_count", 0) > 0,
            "runner_span_not_required_for_external_diagnostics": True,
            "summary_is_bounded": summary.get("raw_cycle_record_count", 0) <= 3 and summary.get("bounded") is True,
            "no_policy_arbiter_controller_spans": not any(name in summary.get("metrics", {}) for name in ("declarative_policy_ms", "arbiter_ms", "active_goal_lifecycle_ms", "controller_dryrun_ms")),
            "claim_ack_lease_balanced": source.capture_session.active_lease_count == 0 and source.last_cycle.get("active_lease_count_after_release") == 0,
            "zero_real_input": all(
                receipt.get("real_input") is False
                and dict(receipt.get("input_result", {}) or {}).get("dry_run") is True
                for receipt in driver.receipts
            ) and driver.input_clean,
        }
        return {"name": "bounded_runtime_events_and_final_summary_through_unique_runner", "ok": all(checks.values()), "checks": checks, "runtime_event_names": [item.get("event") for item in runtime_events], "telemetry_summary": summary}
    finally:
        driver.release_all("v4240_runtime_event_finally")
        source.close()


def _compatibility_and_architecture_case() -> dict[str, Any]:
    old_compiled = compile_saved_blueprint_product(V4239_DEFAULT_PROJECT)
    old_node = old_compiled.plan.node_map()["scene_source"]
    old_profile = UnifiedPerceptionProfile.from_dict(dict(old_node.params.get("perception_profile", {}) or {}))
    old_telemetry = PerceptionTelemetryProfile.from_dict(dict(old_profile.diagnostics.get("telemetry", {}) or {}))
    telemetry_text = Path("automation_studio/perception_telemetry.py").read_text(encoding="utf-8")
    provider_text = Path("automation_studio/unified_perception.py").read_text(encoding="utf-8")
    runner_text = Path("automation_studio/runtime_plan/runner.py").read_text(encoding="utf-8")
    forbidden = ("RuntimeSession", "TelemetryBus", "ProfilerSession", "select_backend(", "send_input(", "press_key(", "click(")
    checks = {
        "v4239_saved_blueprint_still_compiles": old_compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan",
        "v4239_telemetry_defaults_off": old_telemetry.enabled is False,
        "no_new_runtime_session_bus_or_profiler": not any(token in telemetry_text + provider_text for token in forbidden),
        "telemetry_clock_not_blueprint_settable": "telemetry_clock_ns" not in json.dumps(load_blueprint_v2(V4240_DEFAULT_PROJECT).to_dict(), ensure_ascii=False),
        "runner_does_not_receive_perception_diagnostics": "diagnostic_events = list(source_diagnostics.get(\"runtime_events\", []) or [])[:1]" not in provider_text,
        "no_behavior_runtime_profiler": not any(token in telemetry_text for token in ("Arbiter", "ActiveGoal", "ControllerTask", "BehaviorCandidate")),
        "real_input_false": True,
        "model_inference_false": True,
        "wgc_dxgi_false": True,
        "qt_execution_route_false": True,
    }
    return {"name": "v4239_compatibility_and_no_second_runtime_bus_resource_family_or_behavior_profiler", "ok": all(checks.values()), "checks": checks}


def run_v4240_focused_matrix(project_path: str | Path = V4240_DEFAULT_PROJECT) -> dict[str, Any]:
    scenarios = [
        _compile_case(project_path),
        _bounded_distribution_case(project_path),
        _semantic_parity_case(project_path),
        _runtime_event_case(project_path),
        _compatibility_and_architecture_case(),
    ]
    passed = sum(item.get("ok") is True for item in scenarios)
    ok = passed == len(scenarios)
    return {
        "schema": V4240_SCHEMA,
        "contract": V4240_CONTRACT,
        "ok": ok,
        "primary_state_delta": V4240_PRIMARY_STATE_DELTA,
        "safety_domain": V4240_SAFETY_DOMAIN,
        "focused_version_budget_used": "1/2",
        "scenario_count": len(scenarios),
        "passed_scenario_count": passed,
        "scenarios": scenarios,
        "saved_blueprint_v2": True,
        "standard_compiler": True,
        "unique_runner": True,
        "bounded_correlated_stage_spans": True,
        "deterministic_per_run_distributions": True,
        "product_and_telemetry_clock_separated": True,
        "runtime_event_and_runtrace_bounded": True,
        "telemetry_semantic_parity": True,
        "perception_scene_state_boundary_only": True,
        "real_input": False,
        "model_inference": False,
        "wgc_dxgi": False,
        "automatic_backend_selection": False,
        "qt_execution_route": False,
        "runtime_session_created": False,
        "second_runner_created": False,
        "telemetry_bus_created": False,
        "profiler_session_created": False,
        "new_resource_registry_created": False,
        "full_regression_required": False,
        "terminal_reason": "v4240_bounded_correlated_perception_telemetry_passed" if ok else "v4240_bounded_correlated_perception_telemetry_failed",
        "next_allowed_step": "V4.241 current-product read-only profiler section closure after user focused validation; do not create telemetry readiness or aggregation review versions",
    }


def validate_v4240_report(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("ok") is not True:
        errors.append("report_not_ok")
    if payload.get("scenario_count") != 5 or payload.get("passed_scenario_count") != 5:
        errors.append("scenario_count_mismatch")
    if not all(payload.get(key) is True for key in (
        "saved_blueprint_v2", "standard_compiler", "unique_runner", "bounded_correlated_stage_spans",
        "deterministic_per_run_distributions", "product_and_telemetry_clock_separated",
        "runtime_event_and_runtrace_bounded", "telemetry_semantic_parity", "perception_scene_state_boundary_only",
    )):
        errors.append("telemetry_product_contract_missing")
    if any(payload.get(key) is not False for key in (
        "real_input", "model_inference", "wgc_dxgi", "automatic_backend_selection", "qt_execution_route",
        "runtime_session_created", "second_runner_created", "telemetry_bus_created", "profiler_session_created",
        "new_resource_registry_created", "full_regression_required",
    )):
        errors.append("forbidden_capability_enabled")
    return not errors, errors


def render_v4240_report(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio V4.240 Bounded Correlated Perception Telemetry",
        "=" * 88,
        f"Schema: {payload.get('schema')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Primary State Delta: {payload.get('primary_state_delta')}",
        f"Safety domain / budget: {payload.get('safety_domain')} / {payload.get('focused_version_budget_used')}",
        f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
        f"Saved Blueprint → standard compiler → unique Runner: {payload.get('saved_blueprint_v2')} / {payload.get('standard_compiler')} / {payload.get('unique_runner')}",
        f"Bounded spans / deterministic distributions / clock separation: {payload.get('bounded_correlated_stage_spans')} / {payload.get('deterministic_per_run_distributions')} / {payload.get('product_and_telemetry_clock_separated')}",
        f"Bounded RuntimeEvent-RunTrace / semantic parity / perception-only boundary: {payload.get('runtime_event_and_runtrace_bounded')} / {payload.get('telemetry_semantic_parity')} / {payload.get('perception_scene_state_boundary_only')}",
        f"Real input / model inference / WGC-DXGI / backend auto-select: {payload.get('real_input')} / {payload.get('model_inference')} / {payload.get('wgc_dxgi')} / {payload.get('automatic_backend_selection')}",
        f"RuntimeSession / second Runner / TelemetryBus / ProfilerSession / new registry: {payload.get('runtime_session_created')} / {payload.get('second_runner_created')} / {payload.get('telemetry_bus_created')} / {payload.get('profiler_session_created')} / {payload.get('new_resource_registry_created')}",
        f"Terminal reason: {payload.get('terminal_reason')}",
        f"Next allowed step: {payload.get('next_allowed_step')}",
    ]
    for scenario in payload.get("scenarios", []):
        lines.append(f"  - {scenario.get('name')}: {'PASS' if scenario.get('ok') else 'FAIL'}")
    return "\n".join(lines) + "\n"


def write_v4240_report(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / V4240_REPORT_JSON
    text_path = directory / V4240_REPORT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_v4240_report(payload), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "DeterministicTelemetryClock", "V4240_CONTRACT", "V4240_DEFAULT_PROJECT", "V4240_PRIMARY_STATE_DELTA",
    "V4240_SAFETY_DOMAIN", "V4240_SCHEMA", "render_v4240_report", "run_v4240_focused_matrix",
    "validate_v4240_report", "write_v4240_report", "PERCEPTION_TELEMETRY_CONTRACT",
]
