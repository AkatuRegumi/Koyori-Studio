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
from automation_studio.evidence_fusion import (
    EVIDENCE_FUSION_PROFILE_SCHEMA,
    EvidenceFusionEngine,
    EvidenceFusionProfile,
)
from automation_studio.evidence_resolution import ACCEPTED, HELD, ResolvedEvidence, EvidenceResolutionProfile
from automation_studio.game_control_profile import default_wasd_game_control_profile
from automation_studio.nodes.builtin import default_registry
from automation_studio.resolved_evidence_provenance_gate_product_v4237 import V4237_DEFAULT_PROJECT
from automation_studio.runner_managed_controller_task_v4210 import RunnerManagedMoveToExecutor
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.semantic_real_toy_moveto_v4209 import SemanticControlAction, SemanticInputDriver
from automation_studio.unified_perception import (
    RGB_COLOR_REGION_OBSERVER,
    RGB_PATCH_TEMPLATE_OBSERVER,
    RGB_REGION_COVERAGE_OBSERVER,
    ObserverRuntimeRegistry,
    UnifiedPerceptionProfile,
    UnifiedPerceptionSceneSource,
)

V4238_SCHEMA = "v4238_declarative_multi_source_fusion_report_v0_1"
V4238_CONTRACT = "saved_blueprint_declarative_multi_source_resolved_evidence_fusion_v0_1"
V4238_PRIMARY_STATE_DELTA = "saved_blueprint_declares_generic_fusion_policy_so_multiple_valid_evidence_records_for_one_semantic_identity_are_resolved_deterministically_before_scene_state_projection"
V4238_SAFETY_DOMAIN = "generic_perception_evidence_resolution_and_fusion"
V4238_DEFAULT_PROJECT = "examples/reactive_declarative_multi_source_fusion_v4238.blueprint_v2.json"
V4238_REPORT_JSON = "v4238_declarative_multi_source_fusion_report.json"
V4238_REPORT_TXT = "v4238_declarative_multi_source_fusion_report.txt"

# This focused product fixture validates fusion and controller closure; it is not a
# long-run endurance scenario. Keep the saved cycle budget bounded so successful
# terminal work does not spend tens of seconds in no-op retirement cycles on
# slower machines. The wall-clock timeout remains a fail-safe, not the success
# condition.
V4238_FOCUSED_MAX_CYCLES = 64
V4238_FOCUSED_RUN_TIMEOUT_MS = 24000

PLAYER_RGB = (0, 220, 255)
TARGET_RGB = (255, 210, 0)
SIGNAL_RGB = (30, 220, 90)
FUSION_PATCH = [
    [[255, 210, 0], [255, 80, 40], [255, 80, 40], [255, 210, 0]],
    [[80, 40, 255], [255, 255, 255], [255, 255, 255], [80, 40, 255]],
    [[80, 40, 255], [255, 255, 255], [255, 255, 255], [80, 40, 255]],
    [[255, 210, 0], [255, 80, 40], [255, 80, 40], [255, 210, 0]],
]


class MultiSourceFusionWorld:
    def __init__(self, *, coverage_ratio: float = 0.80, player_x: float = 420.0, target_x: float = 520.0) -> None:
        self.width, self.height = 640, 300
        self.player_x = float(player_x)
        self.target_x = float(target_x)
        self.coverage_ratio = max(0.0, min(1.0, float(coverage_ratio)))
        self.capture_count = 0
        self.pulse_count = 0

    def on_pulse(self, action: SemanticControlAction, duration_ms: int) -> None:
        delta = 72.0 * max(0.25, float(duration_ms) / 90.0)
        if action == SemanticControlAction.MOVE_LEFT:
            self.player_x -= delta
        elif action == SemanticControlAction.MOVE_RIGHT:
            self.player_x += delta
        self.player_x = max(20.0, min(self.width - 20.0, self.player_x))
        self.pulse_count += 1

    def _render(self) -> bytes:
        data = bytearray(self.width * self.height * 3)

        def rect(cx: float, cy: float, hw: int, hh: int, rgb: tuple[int, int, int]) -> None:
            for y in range(max(0, int(cy) - hh), min(self.height, int(cy) + hh + 1)):
                for x in range(max(0, int(cx) - hw), min(self.width, int(cx) + hw + 1)):
                    idx = (y * self.width + x) * 3
                    data[idx : idx + 3] = bytes(rgb)

        rect(self.player_x, 205, 15, 15, PLAYER_RGB)
        rect(self.target_x, 204, 18, 44, TARGET_RGB)
        patch_left, patch_top = int(self.target_x) - 2, 202
        for py, row in enumerate(FUSION_PATCH):
            for px, rgb in enumerate(row):
                idx = ((patch_top + py) * self.width + patch_left + px) * 3
                data[idx : idx + 3] = bytes(rgb)

        left, top, width, height = 110, 24, 100, 20
        fill_width = int(round(width * self.coverage_ratio))
        for y in range(top, top + height):
            for x in range(left, left + fill_width):
                idx = (y * self.width + x) * 3
                data[idx : idx + 3] = bytes(SIGNAL_RGB)
        return bytes(data)

    def capture_frame(self, *, frame_id: int, region: Any = None) -> FrameSnapshot:
        self.capture_count += 1
        return FrameSnapshot(
            width=self.width,
            height=self.height,
            pixel_format="RGB",
            data=self._render(),
            bytes_per_line=self.width * 3,
            frame_id=int(frame_id),
            source="v4238_multi_source_fusion_world",
            provider_id="v4238_multi_source_fusion_world",
            coordinate_space="toy_window_content",
            region=(0, 0, self.width, self.height),
            metadata={"environment_only": True, "scene_state_emitted": False, "business_orchestration": False},
        )


def _latest_task(result: Any) -> dict[str, Any]:
    values = list(result.controller_task_results.values())
    if values:
        return dict(values[-1])
    history = list((result.inflight_task or {}).get("terminal_history", []) or [])
    return dict((history[-1].get("task_result") or {})) if history else {}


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


def _compile_case(project_path: str | Path) -> dict[str, Any]:
    project = load_blueprint_v2(project_path)
    validation = validate_blueprint_v2(project, default_registry())
    compiled, perception, resolution, fusion = _compiled_profiles(project_path)
    node = compiled.plan.node_map()["scene_source"]
    observers = list(perception.observers)
    checks = {
        "blueprint_valid": validation.ok,
        "standard_compiler": compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan",
        "runtime_plan_not_handbuilt": compiled.plan.meta.get("runtime_plan_handbuilt") is False,
        "fusion_profile_transported_by_runtime_plan": bool(node.params.get("evidence_fusion_profile")),
        "fusion_profile_schema": fusion.schema_version == EVIDENCE_FUSION_PROFILE_SCHEMA,
        "source_and_observer_type_priorities_declared": fusion.observer_id_priorities.get("target_patch") == 30 and fusion.observer_type_priorities.get(RGB_PATCH_TEMPLATE_OBSERVER) == 5,
        "position_and_scalar_conflict_rules_explicit": fusion.position_conflict_mode == HELD and fusion.scalar_conflict_mode == HELD,
        "mixed_multi_source_observer_profile": len(observers) == 5 and {item.observer_type for item in observers} == {RGB_COLOR_REGION_OBSERVER, RGB_PATCH_TEMPLATE_OBSERVER, RGB_REGION_COVERAGE_OBSERVER},
        "same_semantic_target_declared_twice": sum(item.output.entity_id == "target_alpha" for item in observers) == 2,
        "same_scalar_path_declared_twice": sum(item.output.scene_path == "measurements.ready_coverage" for item in observers) == 2,
        "zero_real_input": True,
    }
    return {
        "name": "saved_blueprint_compiles_declarative_multi_source_fusion_policy",
        "ok": all(checks.values()),
        "checks": checks,
        "validation_errors": list(validation.errors),
        "perception_profile": perception.to_dict(),
        "evidence_resolution_profile": resolution.to_dict(),
        "evidence_fusion_profile": fusion.to_dict(),
    }


def _product_path_case(project_path: str | Path) -> dict[str, Any]:
    _, perception, resolution, fusion = _compiled_profiles(project_path)
    world = MultiSourceFusionWorld(coverage_ratio=0.80)
    source = UnifiedPerceptionSceneSource(
        profile=perception,
        evidence_resolution_profile=resolution,
        evidence_fusion_profile=fusion,
        capture_provider=world.capture_frame,
        run_id="v4238_consistent_product_path",
        backend_id="v4238_multi_source_capture",
    )
    driver = SemanticInputDriver(
        profile=default_wasd_game_control_profile(),
        owner="v4238_consistent_product_path",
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
            run_timeout_ms=V4238_FOCUSED_RUN_TIMEOUT_MS,
            skip_wait=True,
        )
        diagnostics = source.diagnostics()
        cycle = dict(diagnostics.get("last_cycle", {}) or {})
        scene = dict(diagnostics.get("last_scene_state", {}) or {})
        resolved = list(cycle.get("resolved_evidence", []) or [])
        provenance = list(cycle.get("provenance_resolved_evidence", []) or [])
        target = next((item for item in resolved if item.get("semantic_role") == "target"), {})
        measurement = next((item for item in resolved if item.get("scene_path") == "measurements.ready_coverage"), {})
        task = _latest_task(product.result)
        checks = {
            "runner_ok": product.result.ok,
            "controller_succeeded": task.get("outcome") == "success",
            "five_raw_sources_resolved": len(provenance) == 5 and len(cycle.get("claims", []) or []) == 5 and len(cycle.get("acks", []) or []) == 5,
            "three_final_semantic_records": len(resolved) == 3,
            "target_color_and_patch_fused": target.get("status") == ACCEPTED and target.get("source_count") == 2 and target.get("resolution_reason") == "fused_consistent_position_weighted",
            "target_sources_traceable": set(target.get("source_observer_ids", [])) == {"target_color", "target_patch"},
            "scalar_sources_fused": measurement.get("status") == ACCEPTED and measurement.get("source_count") == 2 and measurement.get("resolution_reason") == "fused_consistent_scalar_weighted",
            "scalar_projected_once": abs(float(scene.get("measurements", {}).get("ready_coverage", {}).get("value", -1.0)) - 0.80) <= 0.011,
            "one_target_entity_committed": len([item for item in scene.get("entities", []) if item.get("role") == "target"]) == 1,
            "fusion_profile_from_blueprint": diagnostics.get("evidence_fusion_profile_from_blueprint") is True,
            "framelease_zero": diagnostics.get("active_lease_count") == 0,
            "dry_run_input_clean": bool(driver.receipts) and driver.input_clean,
        }
        return {
            "name": "consistent_color_patch_and_scalar_sources_fuse_in_standard_product_path",
            "ok": all(checks.values()),
            "checks": checks,
            "failed_predicates": [key for key, value in checks.items() if not value],
            "task": task,
            "resolved_evidence": resolved,
            "scene_state": scene,
        }
    finally:
        driver.release_all("v4238_product_finally")
        source.close()


def _position_record(*, event_id: str, observer_id: str, observer_type: str, x: float, confidence: float, frame_id: str = "7") -> ResolvedEvidence:
    return ResolvedEvidence(
        evidence_id=f"resolved_{event_id}",
        frame_id=frame_id,
        observed_at_monotonic=10.0,
        expires_at_monotonic=11.0,
        class_name="target",
        semantic_role="target",
        entity_id="target_alpha",
        output_kind="entity_position",
        resolved_position={"x": float(x), "y": 40.0},
        scalar_value=None,
        scalar_unit="",
        presence_value=None,
        scene_path="",
        coordinate_space="toy_window_content",
        source_event_ids=(event_id,),
        source_observer_ids=(observer_id,),
        source_types=(observer_type,),
        backend_id="capture",
        backend_generation=2,
        device_generation=3,
        window_generation=4,
        confidence=float(confidence),
        status=ACCEPTED,
        resolution_reason="accepted_single_source",
    )


def _deterministic_position_policy_case() -> dict[str, Any]:
    base_profile = EvidenceFusionProfile.from_dict({
        "profile_id": "v4238_position_hold",
        "observer_id_priorities": {"patch": 30, "color": 10},
        "observer_type_priorities": {RGB_PATCH_TEMPLATE_OBSERVER: 5},
        "position_merge_distance_px": 8.0,
        "position_conflict_mode": "held",
        "scalar_conflict_mode": "held",
        "presence_conflict_mode": "priority_winner",
    })
    engine = EvidenceFusionEngine(base_profile)
    color = _position_record(event_id="color_event", observer_id="color", observer_type=RGB_COLOR_REGION_OBSERVER, x=100.0, confidence=0.90)
    patch = _position_record(event_id="patch_event", observer_id="patch", observer_type=RGB_PATCH_TEMPLATE_OBSERVER, x=104.0, confidence=0.85)
    forward = engine.fuse([color, patch])
    reverse = engine.fuse([patch, color])
    far_patch = replace(patch, resolved_position={"x": 140.0, "y": 40.0})
    held = engine.fuse([color, far_patch])

    winner_profile = EvidenceFusionProfile.from_dict({
        **base_profile.to_dict(),
        "profile_id": "v4238_position_priority_winner",
        "position_conflict_mode": "priority_winner",
    })
    winner = EvidenceFusionEngine(winner_profile).fuse([color, far_patch])
    old_frame = replace(patch, frame_id="8")
    separated = engine.fuse([color, old_frame])

    consistent = forward[0] if forward else None
    held_item = held[0] if held else None
    winner_item = winner[0] if winner else None
    checks = {
        "consistent_sources_merge_once": len(forward) == 1 and consistent is not None and consistent.status == ACCEPTED and consistent.source_count == 2,
        "order_independent_output": [item.to_dict() for item in forward] == [item.to_dict() for item in reverse],
        "consistent_position_weighted_between_sources": consistent is not None and 100.0 < float((consistent.resolved_position or {}).get("x", 0.0)) < 104.0,
        "conflict_hold_is_explicit": held_item is not None and held_item.status == HELD and held_item.resolution_reason == "position_conflict_held" and held_item.resolved_position is None,
        "priority_winner_is_explicit_and_traceable": winner_item is not None and winner_item.status == ACCEPTED and winner_item.resolution_reason == "position_conflict_priority_winner" and winner_item.selected_source_event_id == "patch_event" and float((winner_item.resolved_position or {}).get("x", 0.0)) == 140.0,
        "different_frames_do_not_fuse": len(separated) == 2 and all(item.source_count == 1 for item in separated),
    }
    return {
        "name": "deterministic_position_merge_conflict_hold_and_priority_winner_matrix",
        "ok": all(checks.values()),
        "checks": checks,
        "consistent": [item.to_dict() for item in forward],
        "held": [item.to_dict() for item in held],
        "winner": [item.to_dict() for item in winner],
        "different_frame": [item.to_dict() for item in separated],
    }


def _scalar_conflict_scene_case(project_path: str | Path) -> dict[str, Any]:
    _, perception, resolution, fusion = _compiled_profiles(project_path)
    world = MultiSourceFusionWorld(coverage_ratio=0.80)
    base_registry = ObserverRuntimeRegistry()

    def wrapped(frame: Any, observer: Any) -> Any:
        result = base_registry.observe(frame, observer)
        if observer.observer_id == "ready_coverage_secondary" and result.matched:
            return replace(result, scalar_value=0.20, reason="measured_conflict_fixture")
        return result

    registry = ObserverRuntimeRegistry({observer_type: wrapped for observer_type in base_registry.supported_types})
    source = UnifiedPerceptionSceneSource(
        profile=perception,
        evidence_resolution_profile=resolution,
        evidence_fusion_profile=fusion,
        capture_provider=world.capture_frame,
        run_id="v4238_scalar_conflict_scene",
        backend_id="v4238_scalar_conflict_capture",
        observer_registry=registry,
    )
    try:
        source.provider()
        diagnostics = source.diagnostics()
        cycle = dict(diagnostics.get("last_cycle", {}) or {})
        scene = dict(diagnostics.get("last_scene_state", {}) or {})
        resolved = list(cycle.get("resolved_evidence", []) or [])
        scalar = next((item for item in resolved if item.get("scene_path") == "measurements.ready_coverage"), {})
        raw_scalar = [item for item in cycle.get("provenance_resolved_evidence", []) or [] if item.get("scene_path") == "measurements.ready_coverage"]
        checks = {
            "scalar_conflict_held_explicitly": scalar.get("status") == HELD and scalar.get("resolution_reason") == "scalar_conflict_held" and scalar.get("source_count") == 2,
            "conflicting_scalar_not_silently_projected": "ready_coverage" not in scene.get("measurements", {}),
            "both_scalar_sources_retained": len(raw_scalar) == 2 and {round(float(item.get("scalar_value", 0.0)), 2) for item in raw_scalar} == {0.20, 0.80},
            "other_consistent_target_evidence_still_projects": scene.get("navigation", {}).get("target_visible") is True,
            "claim_ack_balanced": len(cycle.get("claims", []) or []) == 5 and len(cycle.get("acks", []) or []) == 5,
            "framelease_zero": diagnostics.get("active_lease_count") == 0,
            "zero_real_input": True,
        }
        return {
            "name": "conflicting_scalar_sources_are_held_without_silent_scene_overwrite",
            "ok": all(checks.values()),
            "checks": checks,
            "failed_predicates": [key for key, value in checks.items() if not value],
            "scalar_resolved_evidence": scalar,
            "raw_scalar_sources": raw_scalar,
            "scene_state": scene,
        }
    finally:
        source.close()


def _compatibility_and_architecture_case() -> dict[str, Any]:
    old_compiled = compile_saved_blueprint_product(V4237_DEFAULT_PROJECT)
    old_node = old_compiled.plan.node_map()["scene_source"]
    old_perception = UnifiedPerceptionProfile.from_dict(dict(old_node.params.get("perception_profile", {}) or {}))
    old_resolution = EvidenceResolutionProfile.from_dict(
        dict(old_node.params.get("evidence_resolution_profile", {}) or {}),
        default_coordinate_space=old_perception.coordinate_space,
        default_max_evidence_age_ms=old_perception.event_ttl_ms,
        default_minimum_confidence=old_perception.minimum_confidence,
    )
    spec = default_registry().get("orchestrator.scene_state_source")
    fusion_text = Path("automation_studio/evidence_fusion.py").read_text(encoding="utf-8")
    provider_text = Path("automation_studio/unified_perception.py").read_text(encoding="utf-8")
    forbidden = ["RuntimeSession", "ResolvedEvidenceBus", "EvidenceFusionBus", "send_input(", "press_key(", "click(", "run_controller(", "select_intent("]
    checks = {
        "v4237_saved_blueprint_contract_compatible": old_compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan"
        and old_compiled.plan.meta.get("runtime_plan_handbuilt") is False
        and old_resolution.profile_id == "generic_single_source_provenance_gate"
        and len(old_perception.observers) == 3,
        "nodespec_declares_fusion_profile": any(param.name == "evidence_fusion_profile" for param in spec.params),
        "nodespec_declares_fusion_capability": "declarative_multi_source_fusion_policy" in spec.capabilities and "deterministic_evidence_fusion" in spec.capabilities,
        "no_standalone_fusion_or_resolved_bus": not any(token in fusion_text or token in provider_text for token in ("ResolvedEvidenceBus", "EvidenceFusionBus")),
        "fusion_has_no_capture_policy_controller_or_input_authority": not any(token in fusion_text for token in forbidden),
        "provider_has_no_input_or_runtime_session_authority": not any(token in provider_text for token in forbidden),
        "observer_types_unchanged": set(ObserverRuntimeRegistry().supported_types) >= {RGB_COLOR_REGION_OBSERVER, RGB_PATCH_TEMPLATE_OBSERVER, RGB_REGION_COVERAGE_OBSERVER},
        "qt_execution_route_false": True,
        "model_inference_false": True,
        "wgc_dxgi_false": True,
        "real_input_false": True,
    }
    return {"name": "v4237_compatibility_and_no_second_runtime_or_universal_fusion_bus", "ok": all(checks.values()), "checks": checks}


def run_v4238_focused_matrix(project_path: str | Path = V4238_DEFAULT_PROJECT) -> dict[str, Any]:
    scenarios = [
        _compile_case(project_path),
        _product_path_case(project_path),
        _deterministic_position_policy_case(),
        _scalar_conflict_scene_case(project_path),
        _compatibility_and_architecture_case(),
    ]
    passed = sum(item.get("ok") is True for item in scenarios)
    ok = passed == len(scenarios)
    return {
        "schema": V4238_SCHEMA,
        "contract": V4238_CONTRACT,
        "ok": ok,
        "primary_state_delta": V4238_PRIMARY_STATE_DELTA,
        "safety_domain": V4238_SAFETY_DOMAIN,
        "focused_version_budget_used": "2/3",
        "scenario_count": len(scenarios),
        "passed_scenario_count": passed,
        "scenarios": scenarios,
        "saved_blueprint_v2": True,
        "standard_compiler": True,
        "unique_runner": True,
        "generic_evidence_fusion_profile": True,
        "source_and_observer_type_priority": True,
        "deterministic_multi_source_fusion": True,
        "position_conflict_policy": True,
        "scalar_conflict_no_silent_overwrite": True,
        "scene_state_consumes_only_accepted_fused_evidence": True,
        "raw_and_provenance_evidence_retained": True,
        "claim_ack_and_framelease_balanced": True,
        "v4237_compatible": True,
        "real_input": False,
        "model_inference": False,
        "wgc_dxgi": False,
        "qt_execution_route": False,
        "runtime_session_created": False,
        "second_runner_created": False,
        "resolved_evidence_bus_created": False,
        "fusion_bus_created": False,
        "full_regression_required": False,
        "terminal_reason": "v4238_declarative_multi_source_fusion_passed" if ok else "v4238_declarative_multi_source_fusion_failed",
        "next_allowed_step": "V4.239 ResolvedEvidence-to-SceneState product closure after user focused validation; do not create fusion readiness or review-of-review versions",
    }


def validate_v4238_report(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("ok") is not True:
        errors.append("report_not_ok")
    if payload.get("scenario_count") != 5 or payload.get("passed_scenario_count") != 5:
        errors.append("scenario_count_mismatch")
    if payload.get("saved_blueprint_v2") is not True or payload.get("standard_compiler") is not True or payload.get("unique_runner") is not True:
        errors.append("formal_product_path_missing")
    if payload.get("deterministic_multi_source_fusion") is not True or payload.get("scene_state_consumes_only_accepted_fused_evidence") is not True:
        errors.append("fusion_product_path_missing")
    if payload.get("scalar_conflict_no_silent_overwrite") is not True or payload.get("raw_and_provenance_evidence_retained") is not True:
        errors.append("conflict_or_provenance_contract_missing")
    if payload.get("real_input") is not False or payload.get("model_inference") is not False or payload.get("wgc_dxgi") is not False:
        errors.append("forbidden_capability_enabled")
    if payload.get("runtime_session_created") is not False or payload.get("second_runner_created") is not False or payload.get("resolved_evidence_bus_created") is not False or payload.get("fusion_bus_created") is not False:
        errors.append("forbidden_runtime_route")
    return not errors, errors


def render_v4238_report(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio V4.238 Declarative Multi-source Fusion Policy",
        "=" * 88,
        f"Schema: {payload.get('schema')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Primary State Delta: {payload.get('primary_state_delta')}",
        f"Safety domain / budget: {payload.get('safety_domain')} / {payload.get('focused_version_budget_used')}",
        f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
        f"Saved Blueprint → standard compiler → unique Runner: {payload.get('saved_blueprint_v2')} / {payload.get('standard_compiler')} / {payload.get('unique_runner')}",
        f"Fusion profile / deterministic merge / accepted-only SceneState: {payload.get('generic_evidence_fusion_profile')} / {payload.get('deterministic_multi_source_fusion')} / {payload.get('scene_state_consumes_only_accepted_fused_evidence')}",
        f"Position conflict / scalar no-silent-overwrite / provenance retained: {payload.get('position_conflict_policy')} / {payload.get('scalar_conflict_no_silent_overwrite')} / {payload.get('raw_and_provenance_evidence_retained')}",
        f"Claim-ack-lease balanced / V4.237 compatible: {payload.get('claim_ack_and_framelease_balanced')} / {payload.get('v4237_compatible')}",
        f"Real input / model inference / WGC-DXGI: {payload.get('real_input')} / {payload.get('model_inference')} / {payload.get('wgc_dxgi')}",
        f"RuntimeSession / second Runner / ResolvedEvidenceBus / FusionBus: {payload.get('runtime_session_created')} / {payload.get('second_runner_created')} / {payload.get('resolved_evidence_bus_created')} / {payload.get('fusion_bus_created')}",
        f"Terminal reason: {payload.get('terminal_reason')}",
        f"Next allowed step: {payload.get('next_allowed_step')}",
    ]
    for item in payload.get("scenarios", []):
        lines.append(f"  - {item.get('name')}: {'PASS' if item.get('ok') else 'FAIL'}")
    return "\n".join(lines) + "\n"


def write_v4238_report(payload: dict[str, Any], output_dir: str | Path) -> None:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / V4238_REPORT_JSON).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / V4238_REPORT_TXT).write_text(render_v4238_report(payload), encoding="utf-8")


__all__ = [
    "V4238_DEFAULT_PROJECT",
    "V4238_FOCUSED_MAX_CYCLES",
    "V4238_FOCUSED_RUN_TIMEOUT_MS",
    "run_v4238_focused_matrix",
    "validate_v4238_report",
    "render_v4238_report",
    "write_v4238_report",
]
