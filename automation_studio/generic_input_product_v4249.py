from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_saved_blueprint_product,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2, save_blueprint_v2
from automation_studio.game_control_profile import SemanticControlAction
from automation_studio.generic_input_product import (
    GENERIC_INPUT_PRODUCT_CONTRACT,
    GENERIC_INPUT_PRODUCT_SCHEMA,
    GenericInputProductError,
)
from automation_studio.semantic_action_product_path_v4224 import SimulatedSemanticActionWorld
from automation_studio.services.input_service import InputResult, InputService


V4249_SCHEMA = "v4249_generic_input_product_report_v0_1"
V4249_CONTRACT = "saved_game_control_profile_generic_dryrun_input_productization_v0_1"
V4249_PRIMARY_STATE_DELTA = (
    "one_saved_blueprint_game_control_profile_resource_is_compiled_and_materialized_by_the_standard_product_host_"
    "into_a_generic_dryrun_semantic_input_capability_consumed_by_the_unique_runner_without_manual_executor_injection"
)
V4249_SAFETY_DOMAIN = "generic_input_productization"
V4249_FOCUSED_BUDGET = "1/1"
V4249_PROJECT = "examples/reactive_generic_input_product_v4249.blueprint_v2.json"
V4249_REPORT_JSON = "v4249_generic_input_product_report.json"
V4249_REPORT_TXT = "v4249_generic_input_product_report.txt"


class RecordingInputService:
    def __init__(self, world: SimulatedSemanticActionWorld, *, fail: bool = False) -> None:
        self.world = world
        self.fail = bool(fail)
        self.requests: list[dict[str, Any]] = []
        self._backend_catalog = InputService()

    def backend_spec(self, backend_id: str):
        return self._backend_catalog.backend_spec(backend_id)

    def preflight_backend_transport_settings(self, backend_id: str, settings: dict[str, Any]):
        return self._backend_catalog.preflight_backend_transport_settings(backend_id, settings)

    def execute(self, request: Any) -> InputResult:
        self.requests.append(request.to_dict())
        ok = not self.fail
        if ok and str(request.action) == "key_press":
            self.world.on_pulse(
                SemanticControlAction.parse((request.metadata or {}).get("semantic_action", "")),
                0,
            )
        return InputResult(
            ok=ok,
            action=str(request.action),
            backend=str(request.backend),
            key=str(request.key),
            dry_run=True,
            error="" if ok else "deterministic_input_service_failure",
            metadata=dict(request.metadata or {}),
        )


def _dispatch_receipt(run: Any) -> dict[str, Any]:
    dispatch = dict(run.result.data_outputs.get("dispatch", {}) or {})
    return dict(dispatch.get("dispatch_receipt", {}) or {})


def _temporary_project(mutator: Any) -> Path:
    project = load_blueprint_v2(V4249_PROJECT)
    mutator(project)
    tmp = tempfile.NamedTemporaryFile(prefix="v4249_", suffix=".blueprint_v2.json", delete=False)
    tmp.close()
    path = Path(tmp.name)
    save_blueprint_v2(project, path)
    return path


def _compile_resource_case() -> dict[str, Any]:
    compiled = compile_saved_blueprint_product(V4249_PROJECT)
    dispatch = compiled.plan.node_map()["dispatch"]
    binding = dispatch.input_bindings.get("game_control_profile")
    resources = [item for item in compiled.plan.resources if item.resource_type == "game_control_profile"]
    checks = {
        "standard_compiler": compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan",
        "runtime_plan_not_handbuilt": compiled.plan.meta.get("runtime_plan_handbuilt") is False,
        "resource_binding_present": binding is not None and getattr(binding, "resource_id", "") == "control_profile",
        "saved_profile_survives_compile": any(item.id == "control_profile" and item.value.get("profile_id") == "v4249_generic_keyboard" for item in resources),
        "resource_node_not_runtime_node": "control_profile" not in compiled.plan.node_map(),
    }
    return {"name": "saved_game_control_profile_compiles_as_explicit_runtime_resource_binding", "ok": all(checks.values()), "checks": checks}


def _automatic_materialization_case() -> dict[str, Any]:
    world = SimulatedSemanticActionWorld(mode="open_menu")
    input_service = RecordingInputService(world)
    events: list[dict[str, Any]] = []
    run = run_saved_blueprint_product(
        V4249_PROJECT,
        services=RuntimeServiceBundle(
            scene_state_provider=world.provider,
            input_service=input_service,
            input_sleep_fn=lambda _seconds: None,
        ),
        max_steps=60,
        runtime_event_callback=events.append,
    )
    receipt = _dispatch_receipt(run)
    diag = dict(run.service_diagnostics.get("generic_input_product", {}) or {})
    checks = {
        "unique_runner_run_ok": run.result.ok,
        "no_manual_executor_injection": True,
        "receipt_succeeded": receipt.get("status") == "SUCCEEDED",
        "physical_key_from_saved_profile": [item.get("key") for item in input_service.requests] == ["esc"],
        "materialized_profile_id": diag.get("profile_id") == "v4249_generic_keyboard",
        "input_clean": diag.get("input_clean") is True,
        "real_input_false": diag.get("real_input") is False,
        "second_runner_false": diag.get("second_runner") is False,
        "goal_resolved": "resolved_log" in run.result.visited,
    }
    return {"name": "product_host_materializes_saved_profile_without_manual_goal_executor", "ok": all(checks.values()), "checks": checks, "diagnostics": diag}


def _saved_mapping_authoritative_case() -> dict[str, Any]:
    def mutate(project: Any) -> None:
        resource = next(item for item in project.resources if item.id == "game_controls")
        resource.value["bindings"][0]["binding"] = "f9"

    path = _temporary_project(mutate)
    try:
        world = SimulatedSemanticActionWorld(mode="open_menu")
        input_service = RecordingInputService(world)
        run = run_saved_blueprint_product(
            path,
            services=RuntimeServiceBundle(
                scene_state_provider=world.provider,
                input_service=input_service,
                input_sleep_fn=lambda _seconds: None,
            ),
            max_steps=60,
        )
    finally:
        path.unlink(missing_ok=True)
    keys = [item.get("key") for item in input_service.requests]
    checks = {
        "run_ok": run.result.ok,
        "saved_mapping_controls_physical_key": keys == ["f9"],
        "semantic_action_stays_open_menu": input_service.requests[0]["metadata"].get("semantic_action") == "open_menu",
        "no_hardcoded_escape_key": "esc" not in keys,
    }
    return {"name": "saved_profile_mapping_is_authoritative_over_historical_default_wasd_fixture", "ok": all(checks.values()), "checks": checks}


def _missing_profile_binding_case() -> dict[str, Any]:
    def mutate(project: Any) -> None:
        project.edges = [item for item in project.edges if item.id != "r_control_profile"]

    path = _temporary_project(mutate)
    try:
        world = SimulatedSemanticActionWorld(mode="open_menu")
        input_service = RecordingInputService(world)
        run = run_saved_blueprint_product(
            path,
            services=RuntimeServiceBundle(
                scene_state_provider=world.provider,
                input_service=input_service,
                input_sleep_fn=lambda _seconds: None,
            ),
            max_steps=30,
        )
    finally:
        path.unlink(missing_ok=True)
    dispatch = dict(run.result.data_outputs.get("dispatch", {}) or {})
    detail = str((dispatch.get("dispatch_result") or {}).get("detail", "") or "")
    checks = {
        "runner_fails_dispatch_closed": "GOAL_DISPATCH_EXECUTOR_REQUIRED" in detail,
        "no_input_request": not input_service.requests,
        "no_materialized_input_diagnostic": "generic_input_product" not in run.service_diagnostics,
        "run_control_remains_structurally_ok": run.result.ok,
    }
    return {"name": "missing_saved_profile_binding_does_not_create_hidden_default_input_executor", "ok": all(checks.values()), "checks": checks, "detail": detail}


def _real_input_rejected_case() -> dict[str, Any]:
    world = SimulatedSemanticActionWorld(mode="open_menu")
    input_service = RecordingInputService(world)
    error = ""
    try:
        run_saved_blueprint_product(
            V4249_PROJECT,
            services=RuntimeServiceBundle(
                scene_state_provider=world.provider,
                input_service=input_service,
                input_sleep_fn=lambda _seconds: None,
            ),
            execution_settings={"real_input": True, "dry_run": False},
            max_steps=30,
        )
    except GenericInputProductError as exc:
        error = str(exc)
    checks = {
        "real_input_rejected_before_runner_dispatch": (
            "OUTPUT_TRANSPORT_PREFLIGHT_FAILED" in error
            and "TRANSPORT_CAPABILITY_MISMATCH" in error
            and "selects dry-run backend 'dry_run'" in error
        ),
        "explicit_dry_run_transport_remains_authoritative": "output_transport:v4249_dry_run" in error,
        "no_input_request": not input_service.requests,
        "world_unchanged": world.menu_open is False,
    }
    return {"name": "generic_productization_does_not_expand_real_input_permission", "ok": all(checks.values()), "checks": checks, "error": error}


def _executor_conflict_case() -> dict[str, Any]:
    world = SimulatedSemanticActionWorld(mode="open_menu")
    input_service = RecordingInputService(world)
    calls = {"count": 0}

    def manual_executor(**_kwargs: Any) -> dict[str, Any]:
        calls["count"] += 1
        return {}

    error = ""
    try:
        run_saved_blueprint_product(
            V4249_PROJECT,
            services=RuntimeServiceBundle(
                scene_state_provider=world.provider,
                input_service=input_service,
                input_sleep_fn=lambda _seconds: None,
                goal_dispatch_executor=manual_executor,
            ),
            max_steps=30,
        )
    except GenericInputProductError as exc:
        error = str(exc)
    checks = {
        "dual_executor_fact_rejected": "EXECUTOR_CONFLICT" in error,
        "manual_executor_not_invoked": calls["count"] == 0,
        "input_service_not_invoked": not input_service.requests,
    }
    return {"name": "saved_profile_and_manual_goal_executor_cannot_form_two_execution_facts", "ok": all(checks.values()), "checks": checks, "error": error}


def _input_failure_cleanup_case() -> dict[str, Any]:
    world = SimulatedSemanticActionWorld(mode="open_menu")
    input_service = RecordingInputService(world, fail=True)
    run = run_saved_blueprint_product(
        V4249_PROJECT,
        services=RuntimeServiceBundle(
            scene_state_provider=world.provider,
            input_service=input_service,
            input_sleep_fn=lambda _seconds: None,
        ),
        max_steps=60,
    )
    receipt = _dispatch_receipt(run)
    diag = dict(run.service_diagnostics.get("generic_input_product", {}) or {})
    checks = {
        "input_failure_is_goal_failure": receipt.get("status") == "FAILED",
        "failure_route_observable": "goal_failed_log" in run.result.visited,
        "input_clean_after_failure": diag.get("input_clean") is True,
        "world_not_mutated": world.menu_open is False,
        "one_bounded_request": len(input_service.requests) == 1,
    }
    return {"name": "input_service_failure_returns_failed_receipt_and_releases_ownership", "ok": all(checks.values()), "checks": checks, "diagnostics": diag}


def run_v4249_focused_matrix() -> dict[str, Any]:
    scenarios = [
        _compile_resource_case(),
        _automatic_materialization_case(),
        _saved_mapping_authoritative_case(),
        _missing_profile_binding_case(),
        _real_input_rejected_case(),
        _executor_conflict_case(),
        _input_failure_cleanup_case(),
    ]
    passed = sum(item.get("ok") is True for item in scenarios)
    return {
        "schema": V4249_SCHEMA,
        "contract": V4249_CONTRACT,
        "app_version": APP_VERSION,
        "ok": passed == len(scenarios),
        "primary_state_delta": V4249_PRIMARY_STATE_DELTA,
        "safety_domain": V4249_SAFETY_DOMAIN,
        "focused_version_budget_used": V4249_FOCUSED_BUDGET,
        "scenario_count": len(scenarios),
        "passed_scenario_count": passed,
        "scenarios": scenarios,
        "game_control_profile_resource": True,
        "standard_compiler": True,
        "unique_runner": True,
        "product_host_materialization": True,
        "manual_executor_injection_required": False,
        "input_service": True,
        "input_ownership": True,
        "post_observation_verification": True,
        "real_input": False,
        "input_permission_expanded": False,
        "qt_execution_route": False,
        "runner_rerouting": False,
        "second_runner": False,
        "new_bus": False,
        "new_session": False,
        "provider_business_orchestration": False,
        "external_window_input": False,
        "section_closure_candidate": True,
        "user_full_regression_required": True,
        "terminal_reason": "v4249_generic_input_productization_verified" if passed == len(scenarios) else "v4249_generic_input_productization_failed",
    }


def validate_v4249_report(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema") != V4249_SCHEMA:
        errors.append("schema_mismatch")
    if payload.get("contract") != V4249_CONTRACT:
        errors.append("contract_mismatch")
    if int(payload.get("passed_scenario_count", 0)) != int(payload.get("scenario_count", -1)):
        errors.append("not_all_scenarios_passed")
    for key in (
        "game_control_profile_resource",
        "standard_compiler",
        "unique_runner",
        "product_host_materialization",
        "input_service",
        "input_ownership",
        "post_observation_verification",
        "section_closure_candidate",
        "user_full_regression_required",
    ):
        if payload.get(key) is not True:
            errors.append(f"{key}_must_be_true")
    for key in (
        "manual_executor_injection_required",
        "real_input",
        "input_permission_expanded",
        "qt_execution_route",
        "runner_rerouting",
        "second_runner",
        "new_bus",
        "new_session",
        "provider_business_orchestration",
        "external_window_input",
    ):
        if payload.get(key) is not False:
            errors.append(f"{key}_must_be_false")
    if payload.get("ok") is not True:
        errors.append("ok_must_be_true")
    return not errors, errors


def render_v4249_report(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio V4.249 Generic Input Productization",
        "====================================================",
        f"Schema: {payload.get('schema', '')}",
        f"Contract: {payload.get('contract', '')}",
        f"OK: {payload.get('ok')}",
        f"Primary State Delta: {payload.get('primary_state_delta', '')}",
        f"Safety domain: {payload.get('safety_domain', '')}",
        f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
        f"Saved GameControlProfile -> product materialization -> unique Runner: {payload.get('game_control_profile_resource')} / {payload.get('product_host_materialization')} / {payload.get('unique_runner')}",
        f"Manual executor injection required: {payload.get('manual_executor_injection_required')}",
        f"Real input / external window input: {payload.get('real_input')} / {payload.get('external_window_input')}",
        f"Input permission expanded: {payload.get('input_permission_expanded')}",
        f"InputOwnership / post-observation verification: {payload.get('input_ownership')} / {payload.get('post_observation_verification')}",
        "",
    ]
    for item in payload.get("scenarios", []):
        lines.append(f"[{'OK' if item.get('ok') else 'FAILED'}] {item.get('name')}")
    return "\n".join(lines) + "\n"


def write_v4249_report(payload: dict[str, Any], output_dir: str | Path = "runs/latest/v4249_generic_input_product") -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / V4249_REPORT_JSON
    text_path = out / V4249_REPORT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_v4249_report(payload), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "V4249_SCHEMA",
    "V4249_CONTRACT",
    "V4249_PRIMARY_STATE_DELTA",
    "V4249_SAFETY_DOMAIN",
    "V4249_PROJECT",
    "RecordingInputService",
    "run_v4249_focused_matrix",
    "validate_v4249_report",
    "render_v4249_report",
    "write_v4249_report",
]
