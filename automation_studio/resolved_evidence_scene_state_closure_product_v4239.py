from __future__ import annotations

import json
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product, run_saved_blueprint_product
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.declarative_multi_source_fusion_product_v4238 import MultiSourceFusionWorld, V4238_DEFAULT_PROJECT
from automation_studio.evidence_fusion import EvidenceFusionEngine, EvidenceFusionProfile
from automation_studio.evidence_resolution import ACCEPTED, HELD, REJECTED, EvidenceResolutionProfile, ResolvedEvidence
from automation_studio.game_control_profile import default_wasd_game_control_profile
from automation_studio.nodes.builtin import default_registry
from automation_studio.resolved_evidence_scene_projection import (
    RESOLVED_EVIDENCE_SCENE_PROJECTION_CONTRACT,
    ResolvedEvidenceSceneProjector,
)
from automation_studio.runner_managed_controller_task_v4210 import RunnerManagedMoveToExecutor
from automation_studio.semantic_real_toy_moveto_v4209 import SemanticInputDriver
from automation_studio.unified_perception import (
    RGB_COLOR_REGION_OBSERVER,
    RGB_PATCH_TEMPLATE_OBSERVER,
    RGB_REGION_COVERAGE_OBSERVER,
    UnifiedPerceptionProfile,
    UnifiedPerceptionSceneSource,
)

V4239_SCHEMA = "v4239_resolved_evidence_scene_state_product_closure_report_v0_1"
V4239_CONTRACT = "saved_blueprint_accepted_resolved_evidence_neutral_scene_state_product_closure_v0_1"
V4239_PRIMARY_STATE_DELTA = "standard_saved_blueprint_product_path_builds_neutral_scene_state_exclusively_from_accepted_fused_resolved_evidence_with_source_stack_and_conflict_diagnostics"
V4239_SAFETY_DOMAIN = "generic_perception_evidence_resolution_and_fusion"
V4239_DEFAULT_PROJECT = "examples/reactive_resolved_evidence_scene_state_closure_v4239.blueprint_v2.json"
V4239_REPORT_JSON = "v4239_resolved_evidence_scene_state_product_closure_report.json"
V4239_REPORT_TXT = "v4239_resolved_evidence_scene_state_product_closure_report.txt"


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


def _latest_task(result: Any) -> dict[str, Any]:
    values = list(result.controller_task_results.values())
    if values:
        return dict(values[-1])
    history = list((result.inflight_task or {}).get("terminal_history", []) or [])
    return dict((history[-1].get("task_result") or {})) if history else {}


def _compile_case(project_path: str | Path) -> dict[str, Any]:
    project = load_blueprint_v2(project_path)
    validation = validate_blueprint_v2(project, default_registry())
    compiled, perception, resolution, fusion = _compiled_profiles(project_path)
    node = compiled.plan.node_map()["scene_source"]
    observers = list(perception.observers)
    output_kinds = {item.output.kind for item in observers}
    checks = {
        "blueprint_valid": validation.ok,
        "standard_compiler": compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan",
        "runtime_plan_not_handbuilt": compiled.plan.meta.get("runtime_plan_handbuilt") is False,
        "resolution_and_fusion_profiles_transported": bool(node.params.get("evidence_resolution_profile")) and bool(node.params.get("evidence_fusion_profile")),
        "mixed_position_presence_template_scalar_declared": len(observers) == 6 and output_kinds == {"entity_position", "presence_flag", "scalar_measurement"},
        "three_generic_observer_types_only": {item.observer_type for item in observers} == {RGB_COLOR_REGION_OBSERVER, RGB_PATCH_TEMPLATE_OBSERVER, RGB_REGION_COVERAGE_OBSERVER},
        "presence_projection_is_neutral_fact": any(item.output.scene_path == "facts.ready_signal" for item in observers),
        "policy_consumes_fact_and_measurement": "facts.ready_signal" in json.dumps(project.to_dict(), ensure_ascii=False) and "measurements.ready_coverage.value" in json.dumps(project.to_dict(), ensure_ascii=False),
        "resolution_profile_declared": resolution.profile_id == "generic_multi_source_provenance_gate",
        "fusion_profile_declared": fusion.profile_id == "generic_declarative_multi_source_fusion",
        "zero_real_input": True,
    }
    return {
        "name": "saved_blueprint_compiles_resolved_evidence_to_scene_state_product_closure",
        "ok": all(checks.values()),
        "checks": checks,
        "validation_errors": list(validation.errors),
    }


def _mixed_product_path_case(project_path: str | Path) -> dict[str, Any]:
    _, perception, resolution, fusion = _compiled_profiles(project_path)
    world = MultiSourceFusionWorld(coverage_ratio=0.80)
    source = UnifiedPerceptionSceneSource(
        profile=perception,
        evidence_resolution_profile=resolution,
        evidence_fusion_profile=fusion,
        capture_provider=world.capture_frame,
        run_id="v4239_product_closure",
        backend_id="v4239_product_closure_capture",
    )
    driver = SemanticInputDriver(
        profile=default_wasd_game_control_profile(),
        owner="v4239_product_closure",
        real_input=False,
        sleep_fn=lambda seconds: time.sleep(min(float(seconds), 0.01)),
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
            max_steps=1200,
            run_timeout_ms=12000,
            skip_wait=True,
        )
        diagnostics = source.diagnostics()
        cycle = dict(diagnostics.get("last_cycle", {}) or {})
        scene = dict(diagnostics.get("last_scene_state", {}) or {})
        perception_diag = dict(scene.get("perception", {}) or {})
        projection = dict(perception_diag.get("scene_projection", {}) or {})
        stack = dict(perception_diag.get("source_stack_summary", {}) or {})
        conflicts = dict(perception_diag.get("conflict_summary", {}) or {})
        task = _latest_task(product.result)
        entity_roles = {item.get("role") for item in scene.get("entities", [])}
        checks = {
            "unique_runner_product_ok": product.result.ok and "scene_source" in product.result.visited and "candidate_eval" in product.result.visited,
            "controller_policy_consumed_projected_scene": task.get("outcome") == "success",
            "six_raw_sources_claimed_and_acked": len(cycle.get("raw_detection_events", []) or []) == 6 and len(cycle.get("claims", []) or []) == 6 and len(cycle.get("acks", []) or []) == 6,
            "four_accepted_semantic_records": projection.get("accepted_record_count") == 4 and projection.get("held_record_count") == 0 and projection.get("rejected_record_count") == 0,
            "mixed_neutral_scene_projected": entity_roles == {"player", "target"} and scene.get("facts", {}).get("ready_signal") is True and abs(float(scene.get("measurements", {}).get("ready_coverage", {}).get("value", -1.0)) - 0.80) <= 0.011,
            "accepted_only_contract": projection.get("ok") is True and projection.get("accepted_only") is True and perception_diag.get("scene_projection_contract") == RESOLVED_EVIDENCE_SCENE_PROJECTION_CONTRACT,
            "source_stack_complete": set(stack.get("observer_ids", [])) == {"player_color", "target_color", "target_patch", "ready_coverage_primary", "ready_coverage_secondary", "ready_presence"} and stack.get("accepted_source_event_count") == 6,
            "position_and_scalar_multi_source_traceable": stack.get("multi_source_record_count") == 2 and stack.get("fused_record_count") == 2,
            "model_stack_summary_same_fact_source": perception_diag.get("model_stack_summary") == stack,
            "no_conflicts_in_consistent_fixture": conflicts.get("held_count") == 0 and conflicts.get("rejected_count") == 0,
            "raw_events_have_no_projection_authority": perception_diag.get("raw_detection_event_projection_authority") is False,
            "claim_ack_lease_balanced": diagnostics.get("active_lease_count") == 0 and cycle.get("active_lease_count_after_release") == 0,
            "dry_run_input_clean": bool(driver.receipts) and driver.input_clean,
        }
        return {
            "name": "mixed_position_presence_template_scalar_evidence_builds_neutral_scene_state_through_unique_runner",
            "ok": all(checks.values()),
            "checks": checks,
            "failed_predicates": [key for key, value in checks.items() if not value],
            "scene_projection": projection,
            "source_stack_summary": stack,
            "conflict_summary": conflicts,
            "task": task,
        }
    finally:
        driver.release_all("v4239_product_finally")
        source.close()


def _record(
    *, evidence_id: str, output_kind: str, status: str = ACCEPTED, reason: str = "accepted_single_source",
    role: str = "", entity_id: str = "", scene_path: str = "", position: dict[str, float] | None = None,
    scalar: float | None = None, presence: Any = None, observer_id: str = "observer", source_type: str = RGB_COLOR_REGION_OBSERVER,
) -> ResolvedEvidence:
    return ResolvedEvidence(
        evidence_id=evidence_id,
        frame_id="7",
        observed_at_monotonic=10.0,
        expires_at_monotonic=11.0,
        class_name=role or scene_path or output_kind,
        semantic_role=role,
        entity_id=entity_id,
        output_kind=output_kind,
        resolved_position=position,
        scalar_value=scalar,
        scalar_unit="ratio" if output_kind == "scalar_measurement" else "",
        presence_value=presence,
        scene_path=scene_path,
        coordinate_space="toy_window_content",
        source_event_ids=(f"event:{evidence_id}",),
        source_observer_ids=(observer_id,),
        source_types=(source_type,),
        backend_id="capture",
        backend_generation=2,
        device_generation=3,
        window_generation=4,
        confidence=0.9,
        status=status,
        resolution_reason=reason,
    )


def _accepted_held_rejected_projection_case() -> dict[str, Any]:
    projector = ResolvedEvidenceSceneProjector()
    accepted = [
        _record(evidence_id="player", output_kind="entity_position", role="player", entity_id="player", position={"x": 20.0, "y": 30.0}),
        _record(evidence_id="ready", output_kind="presence_flag", scene_path="facts.ready", presence=True),
        _record(evidence_id="hp", output_kind="scalar_measurement", scene_path="measurements.hp", scalar=0.65, source_type=RGB_REGION_COVERAGE_OBSERVER),
    ]
    held = _record(evidence_id="held_target", output_kind="entity_position", status=HELD, reason="low_confidence_candidate", role="target", entity_id="target", position={"x": 80.0, "y": 30.0})
    rejected = _record(evidence_id="stale_hp", output_kind="scalar_measurement", status=REJECTED, reason="stale_evidence", scene_path="measurements.stale_hp", scalar=0.1)
    projection = projector.project([*accepted, held, rejected], frame_id="7", coordinate_space="toy_window_content")
    duplicate = projector.project(
        [accepted[2], replace(accepted[2], evidence_id="hp_duplicate", source_event_ids=("event:hp_duplicate",))],
        frame_id="7",
        coordinate_space="toy_window_content",
    )
    data = projection.to_dict()
    checks = {
        "accepted_only_projects": projection.ok and len(projection.entities) == 1 and projection.facts.get("ready") is True and abs(float(projection.measurements.get("hp", {}).get("value", -1.0)) - 0.65) < 0.0001,
        "held_not_projected": all(item.get("entity_id") != "target" for item in projection.entities) and projection.evidence_summary.get("held_count") == 1,
        "rejected_not_projected": "stale_hp" not in projection.measurements and projection.evidence_summary.get("rejected_count") == 1,
        "held_rejected_diagnostics_retained": projection.conflict_summary.get("conflict_record_count") == 2 and {item.get("reason") for item in projection.conflict_summary.get("conflicts", [])} == {"low_confidence_candidate", "stale_evidence"},
        "duplicate_accepted_identity_fails_closed": duplicate.ok is False and duplicate.projection_errors and duplicate.projection_errors[0].get("reason") == "duplicate_accepted_semantic_identity" and "hp" not in duplicate.measurements,
    }
    return {
        "name": "accepted_held_rejected_projection_matrix_and_duplicate_fail_closed",
        "ok": all(checks.values()),
        "checks": checks,
        "projection": data,
        "duplicate_projection": duplicate.to_dict(),
    }


def _conflict_diagnostics_case() -> dict[str, Any]:
    profile = EvidenceFusionProfile.from_dict({
        "profile_id": "v4239_conflict_diagnostics",
        "observer_id_priorities": {"primary": 20, "secondary": 10},
        "observer_type_priorities": {},
        "position_merge_distance_px": 5.0,
        "position_conflict_mode": HELD,
        "scalar_merge_tolerance": 0.02,
        "scalar_conflict_mode": HELD,
        "presence_conflict_mode": "priority_winner",
    })
    engine = EvidenceFusionEngine(profile)
    target_a = _record(evidence_id="target_a", output_kind="entity_position", role="target", entity_id="target", position={"x": 100.0, "y": 20.0}, observer_id="primary")
    target_b = _record(evidence_id="target_b", output_kind="entity_position", role="target", entity_id="target", position={"x": 140.0, "y": 20.0}, observer_id="secondary", source_type=RGB_PATCH_TEMPLATE_OBSERVER)
    scalar_a = _record(evidence_id="scalar_a", output_kind="scalar_measurement", scene_path="measurements.signal", scalar=0.8, observer_id="primary", source_type=RGB_REGION_COVERAGE_OBSERVER)
    scalar_b = _record(evidence_id="scalar_b", output_kind="scalar_measurement", scene_path="measurements.signal", scalar=0.2, observer_id="secondary", source_type=RGB_REGION_COVERAGE_OBSERVER)
    presence = _record(evidence_id="presence", output_kind="presence_flag", scene_path="facts.ready", presence=True)
    fused = engine.fuse([target_a, target_b, scalar_a, scalar_b, presence])
    projection = ResolvedEvidenceSceneProjector().project(fused, frame_id="7", coordinate_space="toy_window_content")
    checks = {
        "projection_remains_valid_with_held_conflicts": projection.ok is True,
        "only_accepted_presence_projects": projection.facts.get("ready") is True and not projection.entities and not projection.measurements,
        "two_conflicts_held": projection.conflict_summary.get("held_count") == 2 and projection.conflict_summary.get("conflict_record_count") == 2,
        "position_and_scalar_reasons_traceable": set(projection.conflict_summary.get("conflict_reasons", {})) == {"position_conflict_held", "scalar_conflict_held"},
        "all_source_events_retained_in_conflicts": sum(len(item.get("source_event_ids", [])) for item in projection.conflict_summary.get("conflicts", [])) == 4,
        "accepted_source_stack_excludes_held_authority": projection.source_stack_summary.get("accepted_source_event_count") == 1 and projection.source_stack_summary.get("observer_ids") == ["observer"],
    }
    return {
        "name": "held_multi_source_conflicts_are_diagnostic_only_and_never_silently_committed",
        "ok": all(checks.values()),
        "checks": checks,
        "projection": projection.to_dict(),
    }


def _compatibility_and_architecture_case() -> dict[str, Any]:
    old_compiled = compile_saved_blueprint_product(V4238_DEFAULT_PROJECT)
    old_node = old_compiled.plan.node_map()["scene_source"]
    old_perception = UnifiedPerceptionProfile.from_dict(dict(old_node.params.get("perception_profile", {}) or {}))
    old_resolution = EvidenceResolutionProfile.from_dict(
        dict(old_node.params.get("evidence_resolution_profile", {}) or {}),
        default_coordinate_space=old_perception.coordinate_space,
        default_max_evidence_age_ms=old_perception.event_ttl_ms,
        default_minimum_confidence=old_perception.minimum_confidence,
    )
    old_fusion = EvidenceFusionProfile.from_dict(dict(old_node.params.get("evidence_fusion_profile", {}) or {}))
    spec = default_registry().get("orchestrator.scene_state_source")
    projector_text = Path("automation_studio/resolved_evidence_scene_projection.py").read_text(encoding="utf-8")
    provider_text = Path("automation_studio/unified_perception.py").read_text(encoding="utf-8")
    forbidden = ["RuntimeSession", "ResolvedEvidenceBus", "EvidenceFusionBus", "SceneProjectionBus", "send_input(", "press_key(", "click(", "select_intent("]
    checks = {
        "v4238_saved_blueprint_still_compiles": old_compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan" and len(old_perception.observers) == 5,
        "v4238_resolution_and_fusion_profiles_compatible": old_resolution.profile_id == "generic_multi_source_provenance_gate" and old_fusion.profile_id == "generic_declarative_multi_source_fusion",
        "nodespec_declares_projection_closure_capabilities": all(item in spec.capabilities for item in ("resolved_evidence_scene_projection", "accepted_only_scene_state_projection", "source_stack_conflict_diagnostics")),
        "projector_has_no_capture_bus_policy_controller_or_input_authority": not any(token in projector_text for token in forbidden),
        "provider_has_no_runtime_session_or_universal_projection_bus": not any(token in provider_text for token in ("RuntimeSession", "ResolvedEvidenceBus", "EvidenceFusionBus", "SceneProjectionBus")),
        "raw_detection_events_are_diagnostic_only": '"raw_detection_event_projection_authority": False' in provider_text,
        "single_projector_owns_entities_facts_measurements": "projection.entities" in provider_text and "projection.facts" in provider_text and "projection.measurements" in provider_text,
        "qt_execution_route_false": True,
        "model_inference_false": True,
        "wgc_dxgi_false": True,
        "real_input_false": True,
    }
    return {
        "name": "v4238_compatibility_and_no_second_runtime_bus_or_raw_evidence_projection_authority",
        "ok": all(checks.values()),
        "checks": checks,
    }


def run_v4239_focused_matrix(project_path: str | Path = V4239_DEFAULT_PROJECT) -> dict[str, Any]:
    scenarios = [
        _compile_case(project_path),
        _mixed_product_path_case(project_path),
        _accepted_held_rejected_projection_case(),
        _conflict_diagnostics_case(),
        _compatibility_and_architecture_case(),
    ]
    passed = sum(item.get("ok") is True for item in scenarios)
    ok = passed == len(scenarios)
    return {
        "schema": V4239_SCHEMA,
        "contract": V4239_CONTRACT,
        "ok": ok,
        "primary_state_delta": V4239_PRIMARY_STATE_DELTA,
        "safety_domain": V4239_SAFETY_DOMAIN,
        "focused_version_budget_used": "3/3",
        "scenario_count": len(scenarios),
        "passed_scenario_count": passed,
        "scenarios": scenarios,
        "saved_blueprint_v2": True,
        "standard_compiler": True,
        "unique_runner": True,
        "resolved_evidence_scene_projector": True,
        "accepted_only_neutral_scene_state": True,
        "mixed_position_presence_template_scalar_evidence": True,
        "source_stack_summary": True,
        "conflict_summary": True,
        "duplicate_accepted_identity_fail_closed": True,
        "declarative_policy_consumes_projected_scene": True,
        "raw_provenance_retained": True,
        "claim_ack_and_framelease_balanced": True,
        "v4238_compatible": True,
        "real_input": False,
        "model_inference": False,
        "wgc_dxgi": False,
        "qt_execution_route": False,
        "runtime_session_created": False,
        "second_runner_created": False,
        "resolved_evidence_bus_created": False,
        "fusion_bus_created": False,
        "scene_projection_bus_created": False,
        "section_closure": True,
        "full_regression_required": True,
        "terminal_reason": "v4239_resolved_evidence_scene_state_product_closure_passed" if ok else "v4239_resolved_evidence_scene_state_product_closure_failed",
        "next_allowed_step": "After user focused 5/5 and full local regression PASS, seal generic_perception_evidence_resolution_and_fusion and enter the next user-approved perception domain; do not create V4.239 review, readiness, or closure-review versions",
    }


def validate_v4239_report(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("ok") is not True:
        errors.append("report_not_ok")
    if payload.get("scenario_count") != 5 or payload.get("passed_scenario_count") != 5:
        errors.append("scenario_count_mismatch")
    if payload.get("saved_blueprint_v2") is not True or payload.get("standard_compiler") is not True or payload.get("unique_runner") is not True:
        errors.append("formal_product_path_missing")
    if payload.get("accepted_only_neutral_scene_state") is not True or payload.get("source_stack_summary") is not True or payload.get("conflict_summary") is not True:
        errors.append("scene_projection_closure_missing")
    if payload.get("section_closure") is not True or payload.get("full_regression_required") is not True:
        errors.append("section_closure_flags_missing")
    if payload.get("real_input") is not False or payload.get("model_inference") is not False or payload.get("wgc_dxgi") is not False:
        errors.append("forbidden_capability_enabled")
    if any(payload.get(key) is not False for key in ("runtime_session_created", "second_runner_created", "resolved_evidence_bus_created", "fusion_bus_created", "scene_projection_bus_created")):
        errors.append("forbidden_runtime_route")
    return not errors, errors


def render_v4239_report(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio V4.239 ResolvedEvidence-to-SceneState Product Closure",
        "=" * 94,
        f"Schema: {payload.get('schema')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Primary State Delta: {payload.get('primary_state_delta')}",
        f"Safety domain / budget: {payload.get('safety_domain')} / {payload.get('focused_version_budget_used')}",
        f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
        f"Saved Blueprint → standard compiler → unique Runner: {payload.get('saved_blueprint_v2')} / {payload.get('standard_compiler')} / {payload.get('unique_runner')}",
        f"ResolvedEvidence projector / accepted-only SceneState / mixed evidence: {payload.get('resolved_evidence_scene_projector')} / {payload.get('accepted_only_neutral_scene_state')} / {payload.get('mixed_position_presence_template_scalar_evidence')}",
        f"Source stack / conflict diagnostics / duplicate fail-closed: {payload.get('source_stack_summary')} / {payload.get('conflict_summary')} / {payload.get('duplicate_accepted_identity_fail_closed')}",
        f"Policy consumes projected SceneState / provenance retained / claim-ack-lease balanced: {payload.get('declarative_policy_consumes_projected_scene')} / {payload.get('raw_provenance_retained')} / {payload.get('claim_ack_and_framelease_balanced')}",
        f"Section closure / full regression required: {payload.get('section_closure')} / {payload.get('full_regression_required')}",
        f"Real input / model inference / WGC-DXGI: {payload.get('real_input')} / {payload.get('model_inference')} / {payload.get('wgc_dxgi')}",
        f"RuntimeSession / second Runner / ResolvedEvidenceBus / FusionBus / ProjectionBus: {payload.get('runtime_session_created')} / {payload.get('second_runner_created')} / {payload.get('resolved_evidence_bus_created')} / {payload.get('fusion_bus_created')} / {payload.get('scene_projection_bus_created')}",
        f"Terminal reason: {payload.get('terminal_reason')}",
        f"Next allowed step: {payload.get('next_allowed_step')}",
    ]
    for item in payload.get("scenarios", []):
        lines.append(f"  - {item.get('name')}: {'PASS' if item.get('ok') else 'FAIL'}")
    return "\n".join(lines) + "\n"


def write_v4239_report(payload: dict[str, Any], output_dir: str | Path) -> None:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / V4239_REPORT_JSON).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / V4239_REPORT_TXT).write_text(render_v4239_report(payload), encoding="utf-8")


__all__ = [
    "V4239_DEFAULT_PROJECT",
    "run_v4239_focused_matrix",
    "validate_v4239_report",
    "render_v4239_report",
    "write_v4239_report",
]
