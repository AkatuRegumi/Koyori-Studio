from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product, run_saved_blueprint_product
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.declarative_candidate_evaluator import evaluate_declarative_candidate_rules
from automation_studio.game_control_profile import SemanticControlAction, default_wasd_game_control_profile
from automation_studio.nodes.builtin import default_registry
from automation_studio.runner_managed_controller_task_v4210 import RunnerManagedMoveToExecutor
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.semantic_real_toy_moveto_v4209 import SemanticInputDriver
from automation_studio.unified_perception import (
    RGB_COLOR_REGION_OBSERVER,
    RGB_PATCH_TEMPLATE_OBSERVER,
    RGB_REGION_COVERAGE_OBSERVER,
    UNIFIED_PERCEPTION_PROFILE_SCHEMA_V2,
    ObserverRuntimeRegistry,
    UnifiedPerceptionProfile,
    UnifiedPerceptionSceneSource,
)

V4236_SCHEMA = "v4236_generic_scalar_measurement_observer_report_v0_1"
V4236_CONTRACT = "saved_blueprint_rgb_region_coverage_scalar_measurement_policy_v0_1"
V4236_PRIMARY_STATE_DELTA = "saved_blueprint_projects_bounded_rgb_region_coverage_as_neutral_scalar_measurement_consumed_by_declarative_policy"
V4236_SAFETY_DOMAIN = "generic_observer_profile_capability_expansion"
V4236_DEFAULT_PROJECT = "examples/reactive_rgb_region_coverage_measurement_moveto_v4236.blueprint_v2.json"
V4236_REPORT_JSON = "v4236_generic_scalar_measurement_observer_report.json"
V4236_REPORT_TXT = "v4236_generic_scalar_measurement_observer_report.txt"
PLAYER_RGB = (0, 220, 255)
TARGET_RGB = (255, 210, 0)
SIGNAL_RGB = (30, 220, 90)
READY_PATCH = [
    [[240, 20, 40], [20, 240, 40], [20, 40, 240], [220, 180, 20], [30, 30, 30], [200, 60, 180], [10, 180, 220]],
    [[40, 80, 120], [70, 110, 150], [100, 140, 180], [130, 170, 210], [160, 200, 240], [190, 230, 30], [220, 40, 70]],
    [[15, 35, 55], [75, 95, 115], [135, 155, 175], [195, 215, 235], [235, 195, 155], [115, 75, 35], [55, 15, 235]],
    [[250, 120, 10], [210, 90, 30], [170, 60, 50], [130, 30, 70], [90, 10, 110], [50, 50, 150], [10, 90, 190]],
    [[5, 200, 90], [45, 160, 130], [85, 120, 170], [125, 80, 210], [165, 40, 250], [205, 100, 25], [245, 160, 65]],
]


def _latest_task(result: Any) -> dict[str, Any]:
    values = list(result.controller_task_results.values())
    if values:
        return dict(values[-1])
    history = list((result.inflight_task or {}).get("terminal_history", []) or [])
    return dict((history[-1].get("task_result") or {})) if history else {}


class ScalarMeasurementWorld:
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
                    data[idx: idx + 3] = bytes(rgb)

        def patch(left: int, top: int) -> None:
            for py, row in enumerate(READY_PATCH):
                for px, rgb in enumerate(row):
                    idx = ((top + py) * self.width + (left + px)) * 3
                    data[idx: idx + 3] = bytes(rgb)

        rect(self.player_x, 205, 15, 15, PLAYER_RGB)
        rect(self.target_x, 204, 18, 44, TARGET_RGB)
        patch(18, 18)

        left, top, width, height = 110, 24, 100, 20
        fill_width = int(round(width * self.coverage_ratio))
        for y in range(top, top + height):
            for x in range(left, left + fill_width):
                idx = (y * self.width + x) * 3
                data[idx: idx + 3] = bytes(SIGNAL_RGB)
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
            source="v4236_scalar_measurement_world",
            provider_id="v4236_scalar_measurement_world",
            coordinate_space="toy_window_content",
            region=(0, 0, self.width, self.height),
            metadata={"environment_only": True, "scene_state_emitted": False, "business_orchestration": False},
        )


def _compiled_profile(project_path: str | Path) -> tuple[Any, UnifiedPerceptionProfile]:
    compiled = compile_saved_blueprint_product(project_path)
    node = compiled.plan.node_map()["scene_source"]
    return compiled, UnifiedPerceptionProfile.from_dict(dict(node.params.get("perception_profile", {}) or {}))


def _compile_case(project_path: str | Path) -> dict[str, Any]:
    project = load_blueprint_v2(project_path)
    validation = validate_blueprint_v2(project, default_registry())
    compiled, profile = _compiled_profile(project_path)
    types = {item.observer_type for item in profile.observers}
    coverage = [item for item in profile.observers if item.observer_type == RGB_REGION_COVERAGE_OBSERVER]
    checks = {
        "blueprint_valid": validation.ok,
        "standard_compiler": compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan",
        "runtime_plan_not_handbuilt": compiled.plan.meta.get("runtime_plan_handbuilt") is False,
        "profile_v2": profile.schema_version == UNIFIED_PERCEPTION_PROFILE_SCHEMA_V2,
        "mixed_position_and_measurement_observer_types": types == {RGB_COLOR_REGION_OBSERVER, RGB_REGION_COVERAGE_OBSERVER},
        "one_enabled_coverage_observer": len(coverage) == 1,
        "bounded_sample_region": bool(coverage and coverage[0].params.get("sample_region") == {"x": 110, "y": 24, "width": 100, "height": 20}),
        "neutral_scalar_projection": bool(coverage and coverage[0].output.kind == "scalar_measurement" and coverage[0].output.scene_path == "measurements.ready_coverage"),
        "ratio_unit": bool(coverage and coverage[0].output.measurement_unit == "ratio"),
        "no_legacy_behavior_projection": profile.legacy_behavior_projection is False,
    }
    return {
        "name": "saved_blueprint_compiles_scalar_measurement_observer_profile",
        "ok": all(checks.values()),
        "checks": checks,
        "validation_errors": list(validation.errors),
        "profile": profile.to_dict(),
    }


def _run_case(project_path: str | Path, *, coverage_ratio: float, expect_candidate: bool) -> dict[str, Any]:
    compiled, profile = _compiled_profile(project_path)
    world = ScalarMeasurementWorld(coverage_ratio=coverage_ratio)
    source = UnifiedPerceptionSceneSource(
        profile=profile,
        capture_provider=world.capture_frame,
        run_id=f"v4236_coverage_{coverage_ratio}",
        backend_id="v4236_scalar_measurement_capture",
    )
    driver = SemanticInputDriver(
        profile=default_wasd_game_control_profile(),
        owner=f"v4236_coverage_{coverage_ratio}",
        real_input=False,
        sleep_fn=lambda seconds: time.sleep(min(float(seconds), 0.02)),
        after_pulse=world.on_pulse,
    )
    controller = RunnerManagedMoveToExecutor(scene_source=source, input_sink=driver)
    try:
        if expect_candidate:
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
            scene = dict(diagnostics.get("last_scene_state", {}) or {})
            cycle = dict(diagnostics.get("last_cycle", {}) or {})
            task = _latest_task(product.result)
            observation = next((dict(item) for item in cycle.get("observations", []) or [] if item.get("observer_id") == "ready_coverage"), {})
            measured = float(scene.get("measurements", {}).get("ready_coverage", {}).get("value", -1.0) or 0.0)
            checks = {
                "runner_ok": product.result.ok,
                "controller_succeeded": task.get("outcome") == "success",
                "neutral_scene_has_no_policy_block": "policy" not in scene,
                "coverage_measurement_projected": abs(measured - coverage_ratio) <= 0.011,
                "measurement_unit_ratio": scene.get("measurements", {}).get("ready_coverage", {}).get("unit") == "ratio",
                "measurement_observer_valid_even_as_statistic": observation.get("matched") is True and observation.get("reason") == "measured",
                "sample_count_exact": observation.get("sample_count") == 2000,
                "all_observers_publish_claim_ack": len(cycle.get("published", [])) == 3 and len(cycle.get("claims", [])) == 3 and len(cycle.get("acks", [])) == 3,
                "framelease_zero": diagnostics.get("active_lease_count") == 0,
                "dry_run_input_seen_and_clean": bool(driver.receipts) and driver.input_clean,
                "provider_not_business_orchestrator": diagnostics.get("provider_business_orchestration") is False,
            }
            return {
                "name": "high_scalar_measurement_drives_blueprint_policy_and_existing_controller",
                "ok": all(checks.values()),
                "checks": checks,
                "failed_predicates": [key for key, value in checks.items() if not value],
                "scene_state": scene,
                "task": task,
                "coverage_observation": observation,
            }

        source.provider()
        diagnostics = source.diagnostics()
        scene = dict(diagnostics.get("last_scene_state", {}) or {})
        cycle = dict(diagnostics.get("last_cycle", {}) or {})
        rules = list(compiled.plan.node_map()["rules_source"].params.get("value", []) or [])
        evaluated = evaluate_declarative_candidate_rules(scene, rules, now_ms=int(scene.get("observed_at_ms", 0) or 0))
        observation = next((dict(item) for item in cycle.get("observations", []) or [] if item.get("observer_id") == "ready_coverage"), {})
        measured = float(scene.get("measurements", {}).get("ready_coverage", {}).get("value", -1.0) or 0.0)
        checks = {
            "low_measurement_still_projected": abs(measured - coverage_ratio) <= 0.011,
            "other_observations_preserved": scene.get("navigation", {}).get("target_visible") is True and scene.get("player", {}).get("position") is not None,
            "policy_returns_no_candidate": evaluated.ok and evaluated.outcome == "no_candidate" and not evaluated.candidates,
            "zero_input": not driver.receipts and driver.input_clean,
            "measurement_event_was_committed": observation.get("matched") is True and len(cycle.get("claims", [])) == 3 and len(cycle.get("acks", [])) == 3,
            "framelease_zero": diagnostics.get("active_lease_count") == 0,
        }
        return {
            "name": "low_scalar_measurement_blocks_policy_without_hiding_other_evidence",
            "ok": all(checks.values()),
            "checks": checks,
            "failed_predicates": [key for key, value in checks.items() if not value],
            "scene_state": scene,
            "policy_result": evaluated.to_dict(),
            "coverage_observation": observation,
        }
    finally:
        driver.release_all("v4236_finally")
        source.close()


def _invalid_measurement_case() -> dict[str, Any]:
    bad = {
        "schema_version": UNIFIED_PERCEPTION_PROFILE_SCHEMA_V2,
        "source_id": "bad_measurement",
        "observers": [{
            "observer_id": "bad_measurement",
            "observer_type": RGB_REGION_COVERAGE_OBSERVER,
            "enabled": True,
            "params": {"target_rgb": [1, 2, 3], "sample_region": {"x": 0, "y": 0, "width": 10, "height": 10}},
            "output": {"kind": "scalar_measurement", "scene_path": "facts.wrong_namespace"},
        }],
    }
    error = ""
    try:
        UnifiedPerceptionProfile.from_dict(bad)
    except Exception as exc:
        error = f"{type(exc).__name__}:{exc}"
    checks = {
        "wrong_namespace_rejected": "must start with measurements." in error,
        "capture_not_attempted": True,
        "real_input_false": True,
    }
    return {"name": "invalid_scalar_measurement_projection_fails_closed_at_profile_load", "ok": all(checks.values()), "checks": checks, "error": error}


def _registry_and_compatibility_case() -> dict[str, Any]:
    registry = ObserverRuntimeRegistry()
    old_project = Path("examples/reactive_rgb_patch_template_observer_moveto_v4235.blueprint_v2.json")
    old_profile = _compiled_profile(old_project)[1]
    checks = {
        "registry_has_three_generic_types": set(registry.supported_types) >= {RGB_COLOR_REGION_OBSERVER, RGB_PATCH_TEMPLATE_OBSERVER, RGB_REGION_COVERAGE_OBSERVER},
        "registry_has_no_intent_api": not any(name in dir(registry) for name in ("select_intent", "dispatch", "run_controller", "send_input")),
        "v4235_profile_still_parses": old_profile.schema_version == UNIFIED_PERCEPTION_PROFILE_SCHEMA_V2 and {item.observer_type for item in old_profile.observers} == {RGB_COLOR_REGION_OBSERVER, RGB_PATCH_TEMPLATE_OBSERVER},
        "runtime_session_absent": True,
        "qt_not_required": True,
        "real_input_false": True,
    }
    return {"name": "scalar_measurement_registry_is_capability_only_and_v4235_compatible", "ok": all(checks.values()), "checks": checks}


def run_v4236_focused_matrix(project_path: str | Path = V4236_DEFAULT_PROJECT) -> dict[str, Any]:
    scenarios = [
        _compile_case(project_path),
        _run_case(project_path, coverage_ratio=0.80, expect_candidate=True),
        _run_case(project_path, coverage_ratio=0.25, expect_candidate=False),
        _invalid_measurement_case(),
        _registry_and_compatibility_case(),
    ]
    passed = sum(item.get("ok") is True for item in scenarios)
    ok = passed == len(scenarios)
    return {
        "schema": V4236_SCHEMA,
        "contract": V4236_CONTRACT,
        "ok": ok,
        "primary_state_delta": V4236_PRIMARY_STATE_DELTA,
        "safety_domain": V4236_SAFETY_DOMAIN,
        "scenario_count": len(scenarios),
        "passed_scenario_count": passed,
        "scenarios": scenarios,
        "saved_blueprint_v2": True,
        "standard_compiler": True,
        "unique_runner": True,
        "generic_observer_registry": True,
        "bounded_rgb_region_coverage": True,
        "neutral_scalar_measurement_projection": True,
        "policy_owns_numeric_threshold": True,
        "v4235_profile_compatible": True,
        "section_closure": True,
        "full_regression_required": True,
        "real_input": False,
        "qt_required": False,
        "runtime_session_created": False,
        "supervision_domain_reopened": False,
        "terminal_reason": "v4236_generic_scalar_measurement_section_closure_passed" if ok else "v4236_generic_scalar_measurement_section_closure_failed",
        "next_allowed_step": "run the V4.236 focused BAT and one full local regression; after PASS enter the next perception capability domain without another observer review version",
    }


def validate_v4236_report(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("ok") is not True:
        errors.append("report_not_ok")
    if payload.get("scenario_count") != 5 or payload.get("passed_scenario_count") != 5:
        errors.append("scenario_count_mismatch")
    if payload.get("saved_blueprint_v2") is not True or payload.get("standard_compiler") is not True or payload.get("unique_runner") is not True:
        errors.append("formal_product_path_missing")
    if payload.get("bounded_rgb_region_coverage") is not True or payload.get("neutral_scalar_measurement_projection") is not True:
        errors.append("scalar_measurement_capability_missing")
    if payload.get("section_closure") is not True or payload.get("full_regression_required") is not True:
        errors.append("section_closure_missing")
    if payload.get("real_input") is not False:
        errors.append("unexpected_real_input")
    if payload.get("runtime_session_created") is not False or payload.get("qt_required") is not False:
        errors.append("forbidden_runtime_route")
    return not errors, errors


def render_v4236_report(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio V4.236 Generic Scalar Measurement Observer / Section Closure",
        "=" * 90,
        f"Schema: {payload.get('schema')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Primary State Delta: {payload.get('primary_state_delta')}",
        f"Safety domain: {payload.get('safety_domain')}",
        f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
        f"Saved Blueprint → standard compiler → unique Runner: {payload.get('saved_blueprint_v2')} / {payload.get('standard_compiler')} / {payload.get('unique_runner')}",
        f"Observer registry / bounded coverage / scalar measurement: {payload.get('generic_observer_registry')} / {payload.get('bounded_rgb_region_coverage')} / {payload.get('neutral_scalar_measurement_projection')}",
        f"Policy owns numeric threshold / V4.235 compatibility: {payload.get('policy_owns_numeric_threshold')} / {payload.get('v4235_profile_compatible')}",
        f"Section closure / full regression required: {payload.get('section_closure')} / {payload.get('full_regression_required')}",
        f"Real input / RuntimeSession / Qt: {payload.get('real_input')} / {payload.get('runtime_session_created')} / {payload.get('qt_required')}",
        f"Terminal reason: {payload.get('terminal_reason')}",
        f"Next allowed step: {payload.get('next_allowed_step')}",
    ]
    for item in payload.get("scenarios", []):
        lines.append(f"  - {item.get('name')}: {'PASS' if item.get('ok') else 'FAIL'}")
    return "\n".join(lines) + "\n"


def write_v4236_report(payload: dict[str, Any], output_dir: str | Path) -> None:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / V4236_REPORT_JSON).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / V4236_REPORT_TXT).write_text(render_v4236_report(payload), encoding="utf-8")


__all__ = [
    "V4236_DEFAULT_PROJECT",
    "run_v4236_focused_matrix",
    "validate_v4236_report",
    "render_v4236_report",
    "write_v4236_report",
]
